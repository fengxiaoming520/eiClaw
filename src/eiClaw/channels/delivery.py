"""
Delivery Channel - 可靠投递包装器。

将 Channel 包装为支持可靠投递的版本：
- 所有 send() 调用先进入 DeliveryQueue
- 后台 DeliveryRunner 处理实际投递
- 失败时自动重试，使用指数退避策略

Usage:
    from eiClaw.channels.delivery import DeliveryChannel
    
    # 包装已有 channel
    delivery_telegram = DeliveryChannel(
        telegram_channel, 
        delivery_queue, 
        delivery_runner
    )
    
    # 使用方式和普通 Channel 一样
    delivery_telegram.send("user123", "Hello!")
"""

from typing import Any, Callable, Optional

from eiClaw.delivery.queue import DeliveryQueue
from eiClaw.delivery.runner import DeliveryRunner
from eiClaw.delivery.chunks import chunk_message

from .base import Channel, InboundMessage


class DeliveryChannel:
    """Channel 包装器，添加可靠投递功能。
    
    所有发送的消息都会先进入投递队列，由后台线程处理实际发送。
    如果发送失败，会自动重试（指数退避）。
    
    Attributes:
        _channel: 原始的 Channel 对象
        _queue: 投递队列
        _runner: 投递运行器
    """
    
    def __init__(
        self,
        channel: Channel,
        queue: DeliveryQueue,
        runner: DeliveryRunner,
    ):
        """初始化 DeliveryChannel。
        
        Args:
            channel: 要包装的 Channel 对象
            queue: 投递队列
            runner: 投递运行器
        """
        self._channel = channel
        self._queue = queue
        self._runner = runner
        
        # 代理 name 属性
        self.name = channel.name
    
    def send(self, to: str, text: str, **kwargs: Any) -> bool:
        """发送消息到投递队列。
        
        消息会被分片后加入投递队列，立即返回。
        实际投递由后台 DeliveryRunner 处理。
        
        Args:
            to: 接收者 ID
            text: 消息文本
            **kwargs: 额外参数（会被忽略，保留接口兼容性）
            
        Returns:
            True 表示已加入队列
        """
        # 使用 chunk_message 分片
        chunks = chunk_message(text, self._channel.name)
        
        for chunk in chunks:
            # 入队投递队列
            self._queue.enqueue(self._channel.name, to, chunk)
        
        return True
    
    def receive(self) -> InboundMessage | None:
        """接收消息，直接代理给原始 Channel。"""
        return self._channel.receive()
    
    def close(self) -> None:
        """关闭 Channel，代理给原始 Channel。"""
        self._channel.close()
    
    @property
    def queue(self) -> DeliveryQueue:
        """获取投递队列。"""
        return self._queue
    
    @property
    def runner(self) -> DeliveryRunner:
        """获取投递运行器。"""
        return self._runner


class DeliveryChannelFactory:
    """DeliveryChannel 工厂类。
    
    用于批量创建 DeliveryChannel。
    """
    
    def __init__(
        self,
        queue: DeliveryQueue,
        runner: DeliveryRunner,
    ):
        """初始化工厂。
        
        Args:
            queue: 投递队列
            runner: 投递运行器
        """
        self._queue = queue
        self._runner = runner
    
    def wrap(self, channel: Channel) -> DeliveryChannel:
        """包装 Channel 为 DeliveryChannel。
        
        Args:
            channel: 要包装的 Channel
            
        Returns:
            DeliveryChannel 对象
        """
        return DeliveryChannel(channel, self._queue, self._runner)
    
    def create_delegator(
        self,
        channel_name: str,
        send_fn: Callable[[str, str], bool],
    ) -> Channel:
        """创建一个简单的 Channel 代理。
        
        用于没有现成 Channel 的情况。
        
        Args:
            channel_name: 渠道名称
            send_fn: 发送函数 (to, text) -> bool
            
        Returns:
            Channel 对象
        """
        return _DelegatorChannel(channel_name, send_fn, self._queue)


class _DelegatorChannel(Channel):
    """简单的 Channel 代理，用于包装发送函数。
    
    这是一个内部类，用于支持没有现成 Channel 对象的场景。
    """
    
    def __init__(
        self,
        name: str,
        send_fn: Callable[[str, str], bool],
        queue: DeliveryQueue,
    ):
        """初始化代理 Channel。
        
        Args:
            name: 渠道名称
            send_fn: 发送函数
            queue: 投递队列
        """
        self.name = name
        self._send_fn = send_fn
        self._queue = queue
    
    def receive(self) -> InboundMessage | None:
        """不支持接收消息。"""
        return None
    
    def send(self, to: str, text: str, **kwargs: Any) -> bool:
        """发送消息到投递队列。"""
        chunks = chunk_message(text, self.name)
        for chunk in chunks:
            self._queue.enqueue(self.name, to, chunk)
        return True
    
    def close(self) -> None:
        """无资源需要清理。"""
        pass
