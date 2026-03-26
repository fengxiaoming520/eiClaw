"""
Failover - 异常分类和失败原因处理。

FailoverReason 枚举将每个异常分类为六个类别之一，
不同类别决定不同的重试策略。

适配 DeepSeek API 错误。
"""

from enum import Enum
from typing import Any


class FailoverReason(Enum):
    """失败原因枚举，决定重试策略。
    
    - rate_limit: 速率限制，冷却 120s
    - auth: 认证失败，冷却 300s
    - timeout: 超时，冷却 60s
    - billing: 计费问题，冷却 300s
    - overflow: 上下文溢出，不冷却，改为压缩
    - unknown: 未知错误，冷却 120s
    """
    rate_limit = "rate_limit"
    auth = "auth"
    timeout = "timeout"
    billing = "billing"
    overflow = "overflow"
    unknown = "unknown"

    def get_cooldown_seconds(self) -> float:
        """根据失败类型返回冷却时间（秒）。"""
        return {
            FailoverReason.rate_limit: 120.0,
            FailoverReason.auth: 300.0,
            FailoverReason.timeout: 60.0,
            FailoverReason.billing: 300.0,
            FailoverReason.overflow: 0.0,  # 不冷却，改为压缩
            FailoverReason.unknown: 120.0,
        }[self]


# HTTP 状态码模式
HTTP_STATUS_PATTERNS = {
    "429": FailoverReason.rate_limit,
    "401": FailoverReason.auth,
    "403": FailoverReason.auth,
    "402": FailoverReason.billing,
    "500": FailoverReason.unknown,
    "502": FailoverReason.unknown,
    "503": FailoverReason.unknown,
    "504": FailoverReason.timeout,
}

# 错误消息关键词（适配 DeepSeek）
ERROR_KEYWORDS = {
    "rate": FailoverReason.rate_limit,
    "rate_limit": FailoverReason.rate_limit,
    "too many requests": FailoverReason.rate_limit,
    "exceed limit": FailoverReason.rate_limit,
    "auth": FailoverReason.auth,
    "invalid api key": FailoverReason.auth,
    "api key": FailoverReason.auth,
    "unauthorized": FailoverReason.auth,
    "invalid authentication": FailoverReason.auth,
    "timeout": FailoverReason.timeout,
    "timed out": FailoverReason.timeout,
    "connection": FailoverReason.timeout,
    "billing": FailoverReason.billing,
    "quota": FailoverReason.billing,
    "insufficient credits": FailoverReason.billing,
    "exceed your quota": FailoverReason.billing,
    "context": FailoverReason.overflow,
    "token": FailoverReason.overflow,
    "overflow": FailoverReason.overflow,
    "max_tokens": FailoverReason.overflow,
    "input_length_exceeded": FailoverReason.overflow,
    "context_window": FailoverReason.overflow,
    "maximum context length": FailoverReason.overflow,
    "length": FailoverReason.overflow,  # DeepSeek 常用
}


def classify_failure(exc: Exception) -> FailoverReason:
    """将异常分类为 FailoverReason。
    
    检查顺序：
    1. HTTP 状态码
    2. 异常消息关键词
    
    Args:
        exc: 要分类的异常
        
    Returns:
        FailoverReason 枚举值
    """
    msg = str(exc).lower()
    
    # 1. 检查 HTTP 状态码
    for code, reason in HTTP_STATUS_PATTERNS.items():
        if code in msg:
            return reason
    
    # 2. 检查关键词
    for keyword, reason in ERROR_KEYWORDS.items():
        if keyword in msg:
            return reason
    
    # 3. 默认未知错误
    return FailoverReason.unknown


def is_overflow_error(exc: Exception) -> bool:
    """快速检查是否为上下文溢出错误。"""
    return classify_failure(exc) == FailoverReason.overflow


def is_retryable_error(exc: Exception) -> bool:
    """检查错误是否值得重试。
    
    某些错误（如 auth、billing）在同一配置下重试无意义，
    应该切换到下一个配置。
    """
    reason = classify_failure(exc)
    return reason in (
        FailoverReason.rate_limit,
        FailoverReason.timeout,
        FailoverReason.overflow,
        FailoverReason.unknown,
    )


def is_profile_exhausted_error(exc: Exception) -> bool:
    """检查错误是否表示当前配置已耗尽，需要切换配置。
    
    这类错误在当前配置下重试没有意义。
    """
    reason = classify_failure(exc)
    return reason in (
        FailoverReason.auth,
        FailoverReason.billing,
    )
