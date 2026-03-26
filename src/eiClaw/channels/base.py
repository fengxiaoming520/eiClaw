from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class InboundMessage:
    """All channels normalize into this. The agent loop only sees InboundMessage."""
    text: str
    sender_id: str
    channel: str = ""
    account_id: str = ""
    peer_id: str = ""
    is_group: bool = False
    media: list = field(default_factory=list)
    raw: dict = field(default_factory=dict)


@dataclass
class ChannelAccount:
    """Per-bot configuration. One channel type can run multiple bots."""
    channel: str
    account_id: str
    token: str = ""
    config: dict = field(default_factory=dict)


class Channel(ABC):
    """Abstract base class for messaging channels."""
    
    name: str = "unknown"
    
    @abstractmethod
    def receive(self) -> InboundMessage | None:
        """Receive a message from the channel. Returns None if no message available."""
        ...
    
    @abstractmethod
    def send(self, to: str, text: str, **kwargs: Any) -> bool:
        """Send a message to a recipient. Returns True if successful."""
        ...
    
    def close(self) -> None:
        """Clean up channel resources."""
        pass

