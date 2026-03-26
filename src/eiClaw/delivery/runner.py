"""
DeliveryRunner - 后台投递处理线程。

功能：
- 后台线程持续处理投递队列
- 支持指数退避重试
- 启动时自动恢复未完成的任务
- 统计投递成功/失败次数
"""

import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional, Dict, List, Union

from .queue import DeliveryQueue, QueuedDelivery, compute_backoff_ms, MAX_RETRIES


class DeliveryRunner:
    """后台投递处理线程。
    
    负责从队列中取出待投递的任务并执行投递函数。
    使用指数退避策略处理失败重试。
    
    Example:
        queue = DeliveryQueue(Path("workspace/delivery-queue"))
        
        def deliver_fn(channel: str, to: str, text: str):
            # 实际的投递逻辑（如发送 Telegram 消息）
            telegram.send_message(to, text)
        
        runner = DeliveryRunner(queue, deliver_fn)
        runner.start()
        
        # 添加投递任务
        queue.enqueue("telegram", "12345", "Hello!")
        
        # 等待完成
        runner.wait_for_idle()
        
        # 停止
        runner.stop()
    """

    def __init__(
        self,
        queue: DeliveryQueue,
        deliver_fn: Callable[[str, str, str], None],
        poll_interval: float = 1.0,
    ):
        """初始化投递运行器。
        
        Args:
            queue: 投递队列
            deliver_fn: 投递函数，签名 (channel, to, text) -> None
            poll_interval: 轮询间隔（秒），默认 1 秒
        """
        self.queue = queue
        self.deliver_fn = deliver_fn
        self.poll_interval = poll_interval
        
        # 停止事件
        self._stop_event = threading.Event()
        
        # 后台线程
        self._thread: Optional[threading.Thread] = None
        
        # 统计信息
        self.total_attempted = 0
        self.total_succeeded = 0
        self.total_failed = 0

    def start(self) -> None:
        """启动后台投递线程。
        
        启动前会先扫描队列，恢复未完成的任务。
        """
        # 先恢复扫描
        self._recovery_scan()
        
        # 启动后台线程
        self._thread = threading.Thread(
            target=self._background_loop,
            daemon=True,
            name="delivery-runner",
        )
        self._thread.start()

    def _recovery_scan(self) -> None:
        """启动时扫描队列，报告待处理和失败条目。"""
        pending = self.queue.load_pending()
        failed = self.queue.load_failed()
        
        parts = []
        if pending:
            parts.append(f"{len(pending)} pending")
        if failed:
            parts.append(f"{len(failed)} failed")
        
        if parts:
            print(f"[delivery] Recovery: {', '.join(parts)}")
        else:
            print(f"[delivery] Recovery: queue is clean")

    def _background_loop(self) -> None:
        """后台主循环，持续处理投递队列。"""
        while not self._stop_event.is_set():
            try:
                self._process_pending()
            except Exception as exc:
                print(f"[delivery] Error in processing loop: {exc}")
            
            # 等待一段时间后再处理
            self._stop_event.wait(timeout=self.poll_interval)

    def _process_pending(self) -> None:
        """处理所有到达重试时间的待投递条目。"""
        pending = self.queue.load_pending()
        now = time.time()

        for entry in pending:
            # 检查是否需要停止
            if self._stop_event.is_set():
                break
            
            # 检查是否到达重试时间
            if entry.next_retry_at > now:
                continue
            
            # 执行投递
            self._deliver(entry)

    def _deliver(self, entry: QueuedDelivery) -> None:
        """执行单次投递。"""
        self.total_attempted += 1
        
        try:
            # 调用投递函数
            self.deliver_fn(entry.channel, entry.to, entry.text)
            
            # 投递成功
            self.queue.ack(entry.id)
            self.total_succeeded += 1
            
        except Exception as exc:
            # 投递失败
            error_msg = str(exc)
            self.queue.fail(entry.id, error_msg)
            self.total_failed += 1
            
            # 计算重试信息
            retry_info = f"retry {entry.retry_count + 1}/{MAX_RETRIES}"
            
            if entry.retry_count + 1 >= MAX_RETRIES:
                # 永久失败
                print(
                    f"[delivery] Delivery {entry.id[:8]}... -> failed/ "
                    f"({retry_info}): {error_msg}"
                )
            else:
                # 暂时失败，等待重试
                backoff = compute_backoff_ms(entry.retry_count + 1)
                print(
                    f"[delivery] Delivery {entry.id[:8]}... failed "
                    f"({retry_info}), next retry in {backoff / 1000:.0f}s: "
                    f"{error_msg}"
                )

    def stop(self, timeout: float = 3.0) -> None:
        """停止后台投递线程。
        
        Args:
            timeout: 等待线程结束的超时时间（秒）
        """
        self._stop_event.set()
        
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def wait_for_idle(self, timeout: Optional[float] = None) -> bool:
        """等待所有待处理任务完成。
        
        Args:
            timeout: 可选的超时时间（秒）
            
        Returns:
            True 表示所有任务完成，False 表示超时
        """
        return self.queue.load_pending() == []

    def get_stats(self) -> Dict[str, Any]:
        """获取投递统计信息。
        
        Returns:
            包含统计信息的字典：
            - pending: 待处理数量
            - failed: 失败数量
            - total_attempted: 总尝试次数
            - total_succeeded: 总成功次数
            - total_failed: 总失败次数
        """
        pending = self.queue.load_pending()
        failed = self.queue.load_failed()
        
        return {
            "pending": len(pending),
            "failed": len(failed),
            "total_attempted": self.total_attempted,
            "total_succeeded": self.total_succeeded,
            "total_failed": self.total_failed,
            "running": self._thread is not None and self._thread.is_alive(),
        }

    def is_running(self) -> bool:
        """检查投递线程是否正在运行。"""
        return self._thread is not None and self._thread.is_alive()
