"""
Profile - API 配置管理。

AuthProfile: 单个 API 配置的数据类
ProfileManager: 冷却感知的配置选择器
"""

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional


# 冷却时间映射（避免循环导入）
COOLDOWN_SECONDS = {
    "rate_limit": 120.0,
    "auth": 300.0,
    "timeout": 60.0,
    "billing": 300.0,
    "overflow": 0.0,
    "unknown": 120.0,
}


@dataclass
class AuthProfile:
    """单个 API 配置。
    
    Attributes:
        name: 配置名称（如 "main", "backup"）
        provider: LLM 提供商（如 "deepseek"）
        api_key: API Key 字符串
        base_url: API 基础 URL
        cooldown_until: 冷却截止时间戳，0 表示可用
        failure_reason: 上次失败原因，None 表示健康
        last_good_at: 上次成功时间戳
    """
    name: str
    provider: str
    api_key: str
    base_url: Optional[str] = None
    cooldown_until: float = 0.0
    failure_reason: Optional[str] = None
    last_good_at: float = 0.0
    
    def is_available(self) -> bool:
        """检查配置是否可用（冷却已过期）。"""
        return time.time() >= self.cooldown_until
    
    def is_healthy(self) -> bool:
        """检查配置是否健康（无失败记录）。"""
        return self.failure_reason is None
    
    def time_until_available(self) -> float:
        """返回距离可用状态的剩余秒数。"""
        remaining = self.cooldown_until - time.time()
        return max(0.0, remaining)
    
    def mark_failure(self, reason: str, cooldown_seconds: float = 300.0) -> None:
        """标记配置失败并进入冷却。"""
        self.cooldown_until = time.time() + cooldown_seconds
        self.failure_reason = reason if isinstance(reason, str) else reason.value
    
    def mark_success(self) -> None:
        """标记配置成功。"""
        self.failure_reason = None
        self.last_good_at = time.time()
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典用于展示。"""
        return {
            "name": self.name,
            "provider": self.provider,
            "status": "available" if self.is_available() else f"cooldown ({self.time_until_available():.0f}s)",
            "failure_reason": self.failure_reason,
            "last_good": (
                time.strftime("%H:%M:%S", time.localtime(self.last_good_at))
                if self.last_good_at > 0 else "never"
            ),
        }


class ProfileManager:
    """管理多个 API 配置，支持冷却感知的轮换。"""
    
    def __init__(self, profiles: Optional[List[AuthProfile]] = None):
        self.profiles: List[AuthProfile] = profiles or []
    
    def add_profile(self, profile: AuthProfile) -> None:
        """添加一个配置。"""
        self.profiles.append(profile)
    
    def select_profile(self) -> Optional[AuthProfile]:
        """返回第一个可用的配置。"""
        now = time.time()
        for profile in self.profiles:
            if now >= profile.cooldown_until:
                return profile
        return None
    
    def select_all_available(self) -> List[AuthProfile]:
        """返回所有可用的配置（未冷却）。"""
        now = time.time()
        return [p for p in self.profiles if now >= p.cooldown_until]
    
    def mark_failure(
        self,
        profile: AuthProfile,
        reason: Any,
        cooldown_seconds: Optional[float] = None,
    ) -> None:
        """标记配置失败并进入冷却。"""
        # 获取冷却时间
        if cooldown_seconds is None:
            if hasattr(reason, 'value'):
                reason_value = reason.value
                cooldown_seconds = COOLDOWN_SECONDS.get(reason_value, 120.0)
            else:
                cooldown_seconds = COOLDOWN_SECONDS.get(str(reason), 120.0)
        
        # 获取失败原因字符串
        if hasattr(reason, 'value'):
            reason_str = reason.value
        else:
            reason_str = str(reason)
        
        profile.mark_failure(reason_str, cooldown_seconds)
    
    def mark_success(self, profile: AuthProfile) -> None:
        """标记配置成功。"""
        profile.mark_success()
    
    def list_profiles(self) -> List[Dict[str, Any]]:
        """返回所有配置的状态用于展示。"""
        return [p.to_dict() for p in self.profiles]
    
    def get_stats(self) -> Dict[str, Any]:
        """返回配置统计信息。"""
        available = len(self.select_all_available())
        return {
            "total": len(self.profiles),
            "available": available,
            "on_cooldown": len(self.profiles) - available,
        }
    
    @classmethod
    def from_config_list(cls, config_list: List[Dict[str, str]]) -> "ProfileManager":
        """从配置列表创建 ProfileManager。"""
        profiles = [
            AuthProfile(
                name=cfg.get("name", f"profile-{i}"),
                provider=cfg.get("provider", "deepseek"),
                api_key=cfg["api_key"],
                base_url=cfg.get("base_url"),
            )
            for i, cfg in enumerate(config_list)
            if cfg.get("api_key")
        ]
        return cls(profiles)


# 全局默认 ProfileManager
_default_manager: Optional[ProfileManager] = None


def get_profile_manager() -> ProfileManager:
    """获取全局 ProfileManager。"""
    global _default_manager
    if _default_manager is None:
        _default_manager = ProfileManager()
    return _default_manager


def set_profile_manager(manager: ProfileManager) -> None:
    """设置全局 ProfileManager。"""
    global _default_manager
    _default_manager = manager
