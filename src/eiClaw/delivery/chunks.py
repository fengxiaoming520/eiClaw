"""
消息分片工具 - 按平台限制将消息分块。

每个平台有不同的消息长度限制：
- Telegram: 4096 字符（标题 1024）
- Discord: 2000 字符
- WhatsApp: 4096 字符
- Slack: 30000 字符（但实际建议更短）
- 默认: 4096 字符
"""

from typing import Callable, Dict, List, Optional


# 各平台的消息长度限制
CHANNEL_LIMITS: Dict[str, int] = {
    "telegram": 4096,
    "telegram_caption": 1024,
    "discord": 2000,
    "whatsapp": 4096,
    "slack": 30000,
    "default": 4096,
}


def chunk_message(
    text: str,
    channel: str = "default",
    max_chunk_size: Optional[int] = None,
) -> List[str]:
    """将消息按平台限制分片。
    
    分片策略：
    1. 首先按段落分割（保留段落间距）
    2. 如果单个段落超长，则硬切
    
    Args:
        text: 原始消息文本
        channel: 渠道名称，使用 CHANNEL_LIMITS 中的键
        max_chunk_size: 可选的覆盖最大块大小
        
    Returns:
        分片后的消息列表
        
    Example:
        >>> chunk_message("Hello\n\nWorld", "telegram")
        ['Hello', 'World']
        
        >>> long_text = "a" * 5000
        >>> chunks = chunk_message(long_text, "discord")
        >>> len(chunks)
        3  # [2000, 2000, 1000]
    """
    if not text:
        return []
    
    # 获取该渠道的限制
    limit = max_chunk_size or CHANNEL_LIMITS.get(channel, CHANNEL_LIMITS["default"])
    
    # 如果文本长度在限制内，直接返回
    if len(text) <= limit:
        return [text]
    
    chunks: List[str] = []
    
    # 首先按段落分割
    for para in text.split("\n\n"):
        # 尝试将段落追加到最后一个块
        if chunks and len(chunks[-1]) + len(para) + 2 <= limit:
            chunks[-1] += "\n\n" + para
        else:
            # 如果段落超长，需要硬切
            while len(para) > limit:
                chunks.append(para[:limit])
                para = para[limit:]
            # 剩余部分添加到块列表
            if para:
                chunks.append(para)
    
    # 如果上述处理后仍为空（例如全是换行符的情况），返回一个截断的块
    return chunks or [text[:limit]]


def create_chunk_func(channel: str) -> Callable[[str], List[str]]:
    """为指定渠道创建一个专用的分片函数。
    
    Args:
        channel: 渠道名称
        
    Returns:
        一个函数，接受文本返回分片列表
        
    Example:
        >>> telegram_chunk = create_chunk_func("telegram")
        >>> telegram_chunk("Hello World")
        ['Hello World']
    """
    limit = CHANNEL_LIMITS.get(channel, CHANNEL_LIMITS["default"])
    return lambda text: chunk_message(text, channel, limit)


# 预定义的分片函数
telegram_chunk = create_chunk_func("telegram")
discord_chunk = create_chunk_func("discord")
whatsapp_chunk = create_chunk_func("whatsapp")
