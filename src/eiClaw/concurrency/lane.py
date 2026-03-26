import threading
import time
from collections import deque
from typing import Any, Callable, Optional

import concurrent.futures


class LaneQueue:
    """命名的 FIFO 队列，支持可配置的最大并发数。
    
    每个入队的可调用对象在自己的线程中运行。结果通过
    concurrent.futures.Future 返回。
    
    Generation（代际）计数器支持重启恢复：
    - 当 generation 增加时，旧代的任务不会重新进入队列
    - 这确保了重启后旧任务不会继续执行
    
    Example:
        lane = LaneQueue("heartbeat", max_concurrency=1)
        future = lane.enqueue(lambda: print("hello"))
        result = future.result()  # 等待结果
    """

    def __init__(self, name: str, max_concurrency: int = 1) -> None:
        """初始化命名的 FIFO 队列。
        
        Args:
            name: 队列的名称，用于识别和调试
            max_concurrency: 最大并发执行的任务数，默认 1（串行执行）
        """
        self.name = name
        # 确保至少为 1
        self.max_concurrency = max(1, max_concurrency)
        
        # 任务队列：存储 (可调用函数, Future对象, generation代际)
        self._deque: deque[tuple[Callable, concurrent.futures.Future, int]] = deque()
        
        # 线程同步：使用条件变量控制队列和并发
        self._condition = threading.Condition()
        
        # 当前正在执行的任务数量
        self._active_count = 0
        
        # 代际计数器，用于重启恢复
        # 当重启时增加这个值，旧代的任务就不会继续执行
        self._generation = 0

    @property
    def generation(self) -> int:
        """获取当前的代际编号。"""
        with self._condition:
            return self._generation

    @generation.setter
    def generation(self, value: int) -> None:
        """设置代际编号，并通知等待的线程。"""
        with self._condition:
            self._generation = value
            self._condition.notify_all()

    def enqueue(self, fn: Callable[[], Any], generation: int | None = None) -> concurrent.futures.Future:
        """将一个可调用对象加入队列。
        
        Args:
            fn: 要执行的可调用对象（通常是一个 lambda 或函数）
            generation: 可选的代际编号，如果为 None 则使用当前代际
            
        Returns:
            Future 对象，可以用来获取执行结果或等待完成
            
        Example:
            future = lane.enqueue(lambda: do_something())
            result = future.result(timeout=5)  # 等待结果，最多5秒
        """
        future: concurrent.futures.Future = concurrent.futures.Future()
        with self._condition:
            # 使用指定的代际或当前代际
            gen = generation if generation is not None else self._generation
            
            # 加入队列尾部
            self._deque.append((fn, future, gen))
            
            # 尝试启动任务
            self._pump()
        return future

    def _pump(self) -> None:
        """从队列取出任务并启动执行，直到达到最大并发数。
        
        这是一个内部方法，由 enqueue 和 _task_done 调用。
        它确保：
        1. 当前运行的任务数不超过 max_concurrency
        2. 队列中有待执行的任务
        """
        # 只要还有并发名额且队列不为空，就继续启动任务
        while self._active_count < self.max_concurrency and self._deque:
            # 从队列头部取出任务
            fn, future, gen = self._deque.popleft()
            
            # 增加活跃计数
            self._active_count += 1
            
            # 在新线程中执行任务
            t = threading.Thread(
                target=self._run_task,
                args=(fn, future, gen),
                daemon=True,  # 守护线程，程序退出时自动结束
                name=f"lane-{self.name}",  # 线程名称，方便调试
            )
            t.start()

    def _run_task(
        self,
        fn: Callable[[], Any],
        future: concurrent.futures.Future,
        gen: int,
    ) -> None:
        """执行任务并设置 Future 结果。
        
        这是任务执行的包装器：
        1. 调用用户提供的函数
        2. 如果成功，设置结果到 Future
        3. 如果失败，设置异常到 Future
        4. 无论成功失败，都调用 _task_done 清理
        """
        try:
            # 执行用户提供的函数
            result = fn()
            # 设置结果到 Future，调用者可以通过 future.result() 获取
            future.set_result(result)
        except Exception as exc:
            # 设置异常到 Future
            future.set_exception(exc)
        finally:
            # 无论成功还是失败，都要通知任务完成
            self._task_done(gen)

    def _task_done(self, gen: int) -> None:
        """标记任务完成，并尝试启动队列中的下一个任务。
        
        Args:
            gen: 刚刚完成的任务的代际编号
            
        注意：
        只有当任务的代际等于当前代际时，才会继续执行队列中的任务。
        这确保了重启后旧代的任务不会继续执行。
        """
        with self._condition:
            # 减少活跃计数
            self._active_count -= 1
            
            # 只有当前任务的代际等于当前代际，才继续执行队列
            # 如果代际不匹配（比如已经重启），就不继续，避免旧任务执行
            if gen == self._generation:
                self._pump()
            
            # 通知等待的线程（有任务完成了）
            self._condition.notify_all()

    def wait_for_idle(self, timeout: float | None = None) -> bool:
        """等待所有任务完成（队列为空且没有正在执行的任务）。
        
        Args:
            timeout: 可选的超时时间（秒），None 表示无限等待
            
        Returns:
            True 表示成功等待完成，False 表示超时
            
        Example:
            # 等待最多10秒
            if lane.wait_for_idle(timeout=10):
                print("所有任务完成")
            else:
                print("等待超时，还有任务在执行")
        """
        # 计算截止时间
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        
        with self._condition:
            # 循环等待直到：没有活跃任务 且 队列为空
            while self._active_count > 0 or len(self._deque) > 0:
                remaining = None
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False  # 超时
                # 等待通知（等待时间取剩余时间）
                self._condition.wait(timeout=remaining)
            return True

    def stats(self) -> dict[str, Any]:
        """获取队列的统计信息。
        
        Returns:
            包含队列状态的字典：
            - name: 队列名称
            - queue_depth: 队列深度（等待执行的任务数）
            - active: 当前正在执行的任务数
            - max_concurrency: 最大并发数
            - generation: 当前代际编号
        """
        with self._condition:
            return {
                "name": self.name,
                "queue_depth": len(self._deque),
                "active": self._active_count,
                "max_concurrency": self.max_concurrency,
                "generation": self._generation,
            }
