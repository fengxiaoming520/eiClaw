"""
CommandQueue - 中央调度器，管理多个命名的 LaneQueue。

核心概念：
- Lane（通道）：每个通道有独立的队列和并发控制
- 中央调度：一个 CommandQueue 管理多个 Lane
- 懒创建：通道在首次使用时创建
- 代际重置：reset_all() 让所有旧任务失效

典型用途：
- main 通道：处理用户对话
- heartbeat 通道：处理心跳任务
- cron 通道：处理定时任务
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

from .lane import LaneQueue


class CommandQueue:
    """中央调度器，将可调用对象路由到指定的 LaneQueue。
    
    这个类是整个并发系统的入口点：
    1. 管理多个命名的通道（Lane）
    2. 提供统一的入队接口
    3. 支持统一的重置和等待
    
    通道特点：
    - 懒创建：首次使用时才创建通道
    - 独立并发：每个通道可以有不同的并发数
    - 代际重置：重置时旧任务自动失效
    
    Example:
        queue = CommandQueue()
        
        # 创建/获取通道
        main_lane = queue.get_or_create_lane("main", max_concurrency=1)
        heartbeat_lane = queue.get_or_create_lane("heartbeat", max_concurrency=1)
        
        # 添加任务到 main 通道
        future = queue.enqueue("main", lambda: process_message())
        
        # 等待所有任务完成
        queue.wait_for_all(timeout=10)
        
        # 重置所有通道（取消所有待执行的任务）
        queue.reset_all()
    """

    def __init__(self) -> None:
        """初始化中央调度器。"""
        # 存储所有命名的通道
        self._lanes: dict[str, LaneQueue] = {}
        
        # 线程锁，保护通道字典的并发访问
        self._lock = threading.Lock()

    def get_or_create_lane(self, name: str, max_concurrency: int = 1) -> LaneQueue:
        """获取一个已存在的通道，或创建新的通道。
        
        这是获取通道引用的标准方法。它确保线程安全地
        创建和访问通道。
        
        Args:
            name: 通道的名称（如 "main", "heartbeat", "cron"）
            max_concurrency: 最大并发数，默认 1
            
        Returns:
            指定的 LaneQueue 对象
            
        Example:
            # 获取或创建 main 通道（串行执行）
            main = queue.get_or_create_lane("main", max_concurrency=1)
            
            # 获取或创建 heartbeat 通道
            heartbeat = queue.get_or_create_lane("heartbeat", max_concurrency=1)
        """
        with self._lock:
            if name not in self._lanes:
                # 懒创建：首次使用时才创建
                self._lanes[name] = LaneQueue(name, max_concurrency)
            return self._lanes[name]

    def enqueue(self, lane_name: str, fn: Callable[[], Any]) -> Any:
        """将任务路由到指定的通道。
        
        这是一个便捷方法，等价于：
            lane = queue.get_or_create_lane(lane_name)
            return lane.enqueue(fn)
        
        Args:
            lane_name: 目标通道的名称
            fn: 要执行的可调用对象
            
        Returns:
            Future 对象，可以用来获取执行结果
            
        Example:
            # 添加任务到 main 通道
            future = queue.enqueue("main", lambda: handle_request())
            
            # 添加任务到 heartbeat 通道
            future = queue.enqueue("heartbeat", lambda: send_heartbeat())
        """
        lane = self.get_or_create_lane(lane_name)
        return lane.enqueue(fn)

    def reset_all(self) -> dict[str, int]:
        """重置所有通道，增加代际计数器。
        
        这个方法用于完全停止所有待执行的任务：
        - 增加每个通道的 generation 计数器
        - 旧代的任务不会再被执行
        - 正在执行的任务会正常完成
        
        通常在系统重启或清理时调用。
        
        Returns:
            字典，键是通道名称，值是新的代际编号
            
        Example:
            results = queue.reset_all()
            # 结果可能：{"main": 3, "heartbeat": 5, "cron": 2}
            # 表示各通道的代际都增加了
        """
        result: dict[str, int] = {}
        with self._lock:
            for name, lane in self._lanes.items():
                # 直接访问 lane 的内部条件变量
                with lane._condition:
                    lane._generation += 1
                    result[name] = lane._generation
        return result

    def wait_for_all(self, timeout: float = 10.0) -> bool:
        """等待所有通道的任务完成。
        
        这是一个便捷方法，会等待所有通道都变为空闲状态：
        - 没有正在执行的任务
        - 没有待执行的任务
        
        Args:
            timeout: 超时时间（秒），默认 10 秒
            
        Returns:
            True 表示所有任务完成，False 表示超时
            
        Example:
            # 优雅关闭：等待所有任务完成
            if queue.wait_for_all(timeout=30):
                print("所有任务已完成，安全退出")
            else:
                print("有任务未完成，强制退出")
        """
        # 计算截止时间
        deadline = time.monotonic() + timeout
        
        with self._lock:
            # 获取所有通道的快照
            lanes = list(self._lanes.values())
        
        # 依次等待每个通道
        for lane in lanes:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False  # 已经超时
            if not lane.wait_for_idle(timeout=remaining):
                return False  # 等待失败
        return True

    def stats(self) -> dict[str, dict[str, Any]]:
        """获取所有通道的统计信息。
        
        Returns:
            字典，键是通道名称，值是每个通道的统计信息
            
        Example:
            stats = queue.stats()
            # 结果可能：
            # {
            #     "main": {"name": "main", "queue_depth": 0, "active": 1, ...},
            #     "heartbeat": {"name": "heartbeat", "queue_depth": 0, "active": 0, ...}
            # }
        """
        with self._lock:
            return {name: lane.stats() for name, lane in self._lanes.items()}

    def lane_names(self) -> list[str]:
        """获取所有通道的名称列表。
        
        Returns:
            所有已创建通道的名称列表（按创建顺序）
            
        Example:
            names = queue.lane_names()
            # 结果可能：["main", "heartbeat", "cron"]
        """
        with self._lock:
            return list(self._lanes.keys())
