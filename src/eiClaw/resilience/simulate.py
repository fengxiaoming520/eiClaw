"""
SimulatedFailure - 测试用故障注入。

用于在不需要真实故障的情况下测试系统的故障处理能力。
可以模拟各种类型的 API 失败，观察三层重试洋葱如何响应。
"""

from typing import Dict, Optional


class SimulatedFailure:
    """模拟失败注入器。
    
    在下次 API 调用时触发设定的失败，用于测试。
    
    Example:
        sim = SimulatedFailure()
        
        # 装备一个模拟失败
        sim.arm("rate_limit")
        
        # 在 API 调用前检查
        sim.check_and_fire()  # 抛出 RuntimeError(...)
    """
    
    # 模拟错误模板（适配 DeepSeek）
    TEMPLATES: Dict[str, str] = {
        "rate_limit": "Error code: 429 -- rate limit exceeded, please retry after 60 seconds",
        "auth": "Error code: 401 -- invalid api key authentication failed",
        "timeout": "Request timed out after 30 seconds",
        "billing": "Error: you have exceeded your quota, please check your account balance",
        "overflow": "Error: maximum context length exceeded, too many tokens in conversation",
        "unknown": "Error: internal server error (500)",
    }
    
    def __init__(self):
        self._pending: Optional[str] = None
    
    def arm(self, reason: str) -> str:
        """为下次 API 调用装备一个失败。"""
        if reason not in self.TEMPLATES:
            valid = ", ".join(self.TEMPLATES.keys())
            return f"Unknown reason '{reason}'. Valid: {valid}"
        
        self._pending = reason
        return f"Armed: next API call will fail with '{reason}'"
    
    def disarm(self) -> str:
        """解除当前装备的失败。"""
        self._pending = None
        return "Disarmed: no failure pending"
    
    def check_and_fire(self) -> None:
        """如果已装备失败，抛出模拟错误并解除装备。"""
        if self._pending is not None:
            reason = self._pending
            self._pending = None
            raise RuntimeError(self.TEMPLATES[reason])
    
    @property
    def is_armed(self) -> bool:
        """是否已装备失败。"""
        return self._pending is not None
    
    @property
    def pending_reason(self) -> Optional[str]:
        """待触发的失败原因。"""
        return self._pending
    
    @property
    def valid_reasons(self) -> list:
        """有效的失败原因列表。"""
        return list(self.TEMPLATES.keys())


# 全局默认实例
_default_simulated_failure: Optional[SimulatedFailure] = None


def get_simulated_failure() -> SimulatedFailure:
    """获取全局 SimulatedFailure 实例。"""
    global _default_simulated_failure
    if _default_simulated_failure is None:
        _default_simulated_failure = SimulatedFailure()
    return _default_simulated_failure


def set_simulated_failure(sim: SimulatedFailure) -> None:
    """设置全局 SimulatedFailure 实例。"""
    global _default_simulated_failure
    _default_simulated_failure = sim
