"""
Delivery - 可靠的消息投递系统。

核心组件：
- DeliveryQueue: 磁盘持久化的可靠投递队列
- DeliveryRunner: 后台投递处理线程
- chunk_message: 按平台限制分片消息

特性：
- 预写日志（WAL）：先写入磁盘再投递
- 原子写入：tmp + os.replace() 防止崩溃损坏
- 指数退避：5s -> 25s -> 2min -> 10min
- 最大重试：5 次后移入 failed 目录
- 启动恢复：扫描磁盘恢复未完成的任务
"""

from .queue import DeliveryQueue, QueuedDelivery
from .runner import DeliveryRunner
from .chunks import chunk_message, CHANNEL_LIMITS

__all__ = [
    "DeliveryQueue",
    "QueuedDelivery",
    "DeliveryRunner",
    "chunk_message",
    "CHANNEL_LIMITS",
]
