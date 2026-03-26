"""
Channel Manager - 渠道管理器。

管理多个 Channel 实例，支持可靠投递功能。
"""

from pathlib import Path
from typing import Any, Callable, Optional

from eiClaw.config import get_config
from eiClaw.delivery.queue import DeliveryQueue
from eiClaw.delivery.runner import DeliveryRunner

from .base import Channel, ChannelAccount
from .delivery import DeliveryChannel


class ChannelManager:
    """管理多个 Channel 实例的管理器。
    
    支持可选的可靠投递功能：
    - 所有发送的消息先进入投递队列
    - 后台 DeliveryRunner 处理实际投递
    - 失败时自动重试
    
    Attributes:
        channels: 已注册的渠道字典
        accounts: 渠道账户列表
        delivery_queue: 投递队列（启用投递时）
        delivery_runner: 投递运行器（启用投递时）
    """
    
    def __init__(
        self,
        enable_delivery: bool | None = None,
        delivery_queue_dir: Path | None = None,
    ) -> None:
        """初始化渠道管理器。
        
        Args:
            enable_delivery: 是否启用可靠投递，默认从配置读取
            delivery_queue_dir: 投递队列目录，默认从配置读取
        """
        self.channels: dict[str, Channel] = {}
        self.accounts: list[ChannelAccount] = []
        
        # Delivery 相关
        self._enable_delivery = enable_delivery
        self._delivery_queue_dir = delivery_queue_dir
        self.delivery_queue: Optional[DeliveryQueue] = None
        self.delivery_runner: Optional[DeliveryRunner] = None
        
        # 初始化 Delivery（如果启用）
        self._init_delivery()
    
    def _init_delivery(self) -> None:
        """初始化投递系统。"""
        # 获取配置
        if self._enable_delivery is None:
            config = get_config()
            enable = config.enable_delivery
            queue_dir = config.delivery_queue_dir
        else:
            enable = self._enable_delivery
            queue_dir = self._delivery_queue_dir
        
        if not enable:
            return
        
        # 创建投递队列和运行器
        self.delivery_queue = DeliveryQueue(queue_dir)
        
        # 创建投递函数
        def deliver_fn(channel: str, to: str, text: str) -> None:
            """实际投递函数，由 DeliveryRunner 调用。"""
            channel_obj = self.channels.get(channel)
            if channel_obj:
                channel_obj.send(to, text)
        
        self.delivery_runner = DeliveryRunner(
            self.delivery_queue,
            deliver_fn,
        )
        self.delivery_runner.start()
    
    def register(self, channel: Channel) -> None:
        """注册渠道实例。
        
        如果启用了投递功能，会将 Channel 包装为 DeliveryChannel。
        
        Args:
            channel: 要注册的 Channel 实例
        """
        if self.delivery_queue and self.delivery_runner:
            # 包装为 DeliveryChannel
            channel = DeliveryChannel(
                channel,
                self.delivery_queue,
                self.delivery_runner,
            )
        self.channels[channel.name] = channel
    
    def register_raw(self, channel: Channel) -> None:
        """注册渠道实例，不包装 DeliveryChannel。
        
        用于需要直接使用原始 Channel 的场景。
        
        Args:
            channel: 要注册的 Channel 实例
        """
        self.channels[channel.name] = channel
    
    def unregister(self, name: str) -> None:
        """注销渠道。
        
        Args:
            name: 渠道名称
        """
        if name in self.channels:
            channel = self.channels.pop(name)
            channel.close()
    
    def list_channels(self) -> list[str]:
        """列出所有已注册的渠道名称。
        
        Returns:
            渠道名称列表
        """
        return list(self.channels.keys())
    
    def get(self, name: str) -> Optional[Channel]:
        """获取渠道。
        
        Args:
            name: 渠道名称
            
        Returns:
            Channel 实例，如果不存在返回 None
        """
        return self.channels.get(name)
    
    def get_or_create(self, name: str, factory: Callable[[], Channel]) -> Channel:
        """获取现有渠道或创建新渠道。
        
        Args:
            name: 渠道名称
            factory: 创建渠道的工厂函数
            
        Returns:
            Channel 实例
        """
        if name not in self.channels:
            channel = factory()
            self.register(channel)
        return self.channels[name]
    
    def send(
        self,
        channel: str,
        to: str,
        text: str,
    ) -> bool:
        """发送消息到指定渠道。
        
        这是一个便捷方法，等价于：
            channel = manager.get(channel_name)
            channel.send(to, text)
        
        Args:
            channel: 渠道名称
            to: 接收者 ID
            text: 消息文本
            
        Returns:
            发送是否成功
        """
        channel_obj = self.channels.get(channel)
        if not channel_obj:
            return False
        return channel_obj.send(to, text)
    
    def close_all(self) -> None:
        """关闭所有渠道并清理资源。"""
        # 先停止投递运行器
        if self.delivery_runner:
            self.delivery_runner.stop()
        
        # 关闭所有渠道
        for channel in self.channels.values():
            channel.close()
        self.channels.clear()
    
    def get_delivery_stats(self) -> dict[str, Any]:
        """获取投递统计信息。
        
        Returns:
            投递统计字典，如果未启用投递返回 None
        """
        if not self.delivery_runner:
            return {"enabled": False}
        
        return {
            "enabled": True,
            **self.delivery_runner.get_stats(),
        }
    
    def get_queue_stats(self) -> dict[str, Any]:
        """获取队列统计信息。
        
        Returns:
            队列统计字典，如果未启用投递返回 None
        """
        if not self.delivery_queue:
            return {"enabled": False}
        
        return self.delivery_queue.get_stats()
    
    def retry_failed(self) -> int:
        """重试所有失败的投递。
        
        Returns:
            重试的条目数量
        """
        if not self.delivery_queue:
            return 0
        return self.delivery_queue.retry_failed()
