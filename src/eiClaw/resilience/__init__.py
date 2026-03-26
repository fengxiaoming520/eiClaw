"""
Resilience - 三层重试洋葱

提供故障转移、上下文溢出保护和 API Key 轮换功能。

核心组件：
- FailoverReason: 异常分类
- AuthProfile: API 配置数据类
- ProfileManager: 冷却感知的配置选择
- ResilienceRunner: 三层重试洋葱
- SimulatedFailure: 测试用故障注入
"""

from .failover import FailoverReason, classify_failure
from .profile import AuthProfile, ProfileManager
from .resilience_runner import ResilienceRunner
from .simulate import SimulatedFailure

__all__ = [
    "FailoverReason",
    "classify_failure",
    "AuthProfile",
    "ProfileManager",
    "ResilienceRunner",
    "SimulatedFailure",
]
