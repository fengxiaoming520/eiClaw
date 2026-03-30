"""
LaneQueue - 线程安全的命名 FIFO 队列，支持并发控制和超时机制。

改进点（相比原版）：
1. 使用 queue.Queue 确保线程安全
2. 添加任务超时机制
3. 添加任务统计信息
4. 完善 reset_all 清理旧代任务
"""

from __future__ import annotations

import queue
import threading
import time
from collections import deque
import concurrent.futures
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional


class LaneQueue:
    """命名的 FIFO 队列，支持可配置的最大并发数和超时机制。
    
    改进点：
    1. 使用 queue.Queue 确保线程安全（替代 deque）
    2. 支持任务超时机制
    3. 添加任务统计（完成数、失败数、超时数）
    4. reset_all 时正确清空旧代任务
    
    Generation（代际）计数器支持重启恢复：
    - 当 generation 增加时，旧代的任务不会重新进入队列
    - 这确保了重启后旧任务不会继续执行
    
    Example:
        lane = LaneQueue("heartbeat", max_concurrency=1, default_timeout=30.0)
        future = lane.enqueue(lambda: print("hello"), timeout=10.0)
        result = future.result()  # 等待结果
    """

    def __init__(
        self,
        name: str,
        max_concurrency: int = 1,
        default_timeout: Optional[float] = None,
    ) -> None:
        """初始化命名的 FIFO 队列。
        
        Args:
            name: 队列的名称，用于识别和调试
            max_concurrency: 最大并发执行的任务数，默认 1（串行执行）
            default_timeout: 默认任务超时（秒），None 表示不超时
        """
        self.name = name
        self.max_concurrency = max(1, max_concurrency)
        self.default_timeout = default_timeout
        
        # 使用 queue.Queue 确保线程安全
        # 存储: (可调用函数, Future对象, generation代际, timeout超时时间)
        self._queue: queue.Queue[tuple[Callable, Future, int, Optional[float]]] = queue.Queue()
        
        # 线程同步：使用条件变量控制队列和并发
        self._condition = threading.Condition()
        
        # 当前正在执行的任务数量
        self._active_count = 0
        
        # 代际计数器，用于重启恢复
        self._generation = 0
        
        # 线程池（用于超时控制）
        self._executor = ThreadPoolExecutor(
            max_workers=max_concurrency,
            thread_name_prefix=f"lane-{name}",
        )
        
        # 统计信息
        self._stats = {
            "completed": 0,
            "failed": 0,
            "timeout": 0,
        }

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

    def enqueue(
        self,
        fn: Callable[[], Any],
        generation: Optional[int] = None,
        timeout: Optional[float] = None,
    ) -> Future:
        """将一个可调用对象加入队列。
        
        Args:
            fn: 要执行的可调用对象（通常是一个 lambda 或函数）
            generation: 可选的代际编号，如果为 None 则使用当前代际
            timeout: 任务超时（秒），None 使用默认值
            
        Returns:
            Future 对象，可以用来获取执行结果或等待完成
            
        Example:
            # 普通任务
            future = lane.enqueue(lambda: do_something())
            result = future.result(timeout=5)
            
            # 带超时的任务
            future = lane.enqueue(lambda: do_something(), timeout=10.0)
            try:
                result = future.result(timeout=15)
            except Exception as e:
                if "超时" in str(e):
                    print("任务执行超时")
        """
        future: Future = Future()
        
        with self._condition:
            # 使用指定的代际或当前代际
            gen = generation if generation is not None else self._generation
            
            # 检查代际
            if gen != self._generation:
                future.set_exception(StaleGenerationError(
                    f"任务被拒绝：代际不匹配 (expected={self._generation}, got={gen})"
                ))
                return future
            
            # 任务超时
            task_timeout = timeout if timeout is not None else self.default_timeout
            
            # 加入队列
            self._queue.put((fn, future, gen, task_timeout))
            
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
        while self._active_count < self.max_concurrency:
            try:
                # 从队列取出任务（线程安全）
                fn, future, gen, task_timeout = self._queue.get_nowait()
            except queue.Empty:
                break
            
            # 检查代际（已被重置的任务会被丢弃）
            if gen != self._generation:
                future.set_exception(StaleGenerationError("任务已过期：代际不匹配"))
                self._queue.task_done()
                continue
            
            # 增加活跃计数
            self._active_count += 1
            
            # 提交到线程池执行
            self._executor.submit(self._run_task, fn, future, gen, task_timeout)

    def _run_task(
        self,
        fn: Callable[[], Any],
        future: Future,
        gen: int,
        timeout: Optional[float],
    ) -> None:
        """执行任务并设置 Future 结果。
        
        这是任务执行的包装器：
        1. 调用用户提供的函数（支持超时）
        2. 如果成功，设置结果到 Future
        3. 如果失败/超时，设置异常到 Future
        4. 无论成功失败，都调用 _task_done 清理
        """
        try:
            if timeout is not None and timeout > 0:
                # 带超时的执行
                result = self._execute_with_timeout(fn, timeout)
            else:
                # 无超时，直接执行
                result = fn()
            
            future.set_result(result)
            self._stats["completed"] += 1
            
        except TaskTimeoutError as exc:
            # 超时异常
            future.set_exception(exc)
            self._stats["timeout"] += 1
            
        except Exception as exc:
            # 其他异常
            future.set_exception(exc)
            self._stats["failed"] += 1
            
        finally:
            # 无论成功还是失败，都要通知任务完成
            self._task_done(gen)

    def _execute_with_timeout(self, fn: Callable[[], Any], timeout: float) -> Any:
        """带超时的任务执行。
        
        Args:
            fn: 要执行的函数
            timeout: 超时时间（秒）
            
        Returns:
            函数执行结果
            
        Raises:
            TaskTimeoutError: 任务执行超时
        """
        # 创建单线程池用于超时控制
        worker = ThreadPoolExecutor(max_workers=1)
        worker_future = None
        try:
            worker_future = worker.submit(fn)
            return worker_future.result(timeout=timeout)
        except (TimeoutError, concurrent.futures.TimeoutError):
            # 取消正在运行的任务
            if worker_future is not None:
                worker_future.cancel()
            raise TaskTimeoutError(f"任务执行超时 ({timeout}s)")
        finally:
            worker.shutdown(wait=False)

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
            
            # 标记队列任务完成
            self._queue.task_done()
            
            # 只有当前任务的代际等于当前代际，才继续执行队列
            if gen == self._generation:
                self._pump()
            
            # 通知等待的线程（有任务完成了）
            self._condition.notify_all()

    def wait_for_idle(self, timeout: Optional[float] = None) -> bool:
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
            while self._active_count > 0 or not self._queue.empty():
                remaining = None
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False  # 超时
                # 等待通知（等待时间取剩余时间）
                self._condition.wait(timeout=remaining)
            return True

    def reset_all(self) -> dict[str, int]:
        """重置队列，增加代际并清空旧代任务。
        
        Returns:
            包含重置信息的字典：
            - cleared_tasks: 被清空的任务数
            - generation: 新的代际编号
        """
        with self._condition:
            old_gen = self._generation
            self._generation += 1
            
            # 清空队列中的旧代任务
            cleared = 0
            temp_items: list[tuple[Callable, Future, int, Optional[float]]] = []
            
            while True:
                try:
                    item = self._queue.get_nowait()
                    fn, future, gen, timeout = item
                    
                    if gen != self._generation:
                        # 旧代任务，标记为过期并丢弃
                        future.set_exception(StaleGenerationError("队列已重置"))
                        cleared += 1
                    else:
                        # 保留当前代际的任务
                        temp_items.append(item)
                except queue.Empty:
                    break
            
            # 重新放入有效任务
            for item in temp_items:
                self._queue.put(item)
            
            # 通知等待的线程
            self._condition.notify_all()
            
            return {
                "name": self.name,
                "old_generation": old_gen,
                "new_generation": self._generation,
                "cleared_tasks": cleared,
            }

    def stats(self) -> dict[str, Any]:
        """获取队列的统计信息。
        
        Returns:
            包含队列状态的字典：
            - name: 队列名称
            - queue_depth: 队列深度（等待执行的任务数）
            - active: 当前正在执行的任务数
            - max_concurrency: 最大并发数
            - generation: 当前代际编号
            - completed: 历史完成任务数
            - failed: 历史失败任务数
            - timeout: 历史超时任务数
            - default_timeout: 默认超时时间
        """
        with self._condition:
            return {
                "name": self.name,
                "queue_depth": self._queue.qsize(),
                "active": self._active_count,
                "max_concurrency": self.max_concurrency,
                "generation": self._generation,
                **self._stats,
                "default_timeout": self.default_timeout,
            }

    def shutdown(self, wait: bool = True) -> None:
        """关闭队列及其线程池。
        
        Args:
            wait: 是否等待正在执行的任务完成
        """
        self._executor.shutdown(wait=wait)


# === 自定义异常 ===

class LaneQueueError(Exception):
    """LaneQueue 基础异常"""
    pass


class StaleGenerationError(LaneQueueError):
    """代际过期异常 - 任务被拒绝或已过期"""
    pass


class TaskTimeoutError(LaneQueueError):
    """任务超时异常"""
    pass
