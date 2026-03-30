# -*- coding: utf-8 -*-
"""
Profile - API 配置管理。

AuthProfile: 单个 API 配置的数据类
ProfileManager: 冷却感知的配置选择器

支持：
- 配置热重载：从配置文件动态加载
- 熔断器模式：连续失败后自动熔断
- 自适应冷却：根据失败历史动态调整冷却时间
"""

import json
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Any, Dict, List, Optional


# 基础冷却时间映射
BASE_COOLDOWN = {
    "rate_limit": 120.0,
    "auth": 300.0,
    "timeout": 60.0,
    "billing": 300.0,
    "overflow": 0.0,
    "unknown": 120.0,
}

# 最大退避倍数
MAX_BACKOFF_MULTIPLIER = 10


class AdaptiveCooldown:
    """自适应冷却时间计算器。
    
    根据失败历史动态调整冷却时间：
    - 失败次数越多，冷却时间越长（指数退避）
    - 成功后重置失败计数
    """
    
    def __init__(self):
        self.failure_counts: Dict[str, int] = {}
    
    def get_cooldown(self, reason: str, profile_name: str) -> float:
        """根据失败历史返回自适应冷却时间。
        
        Args:
            reason: 失败原因
            profile_name: 配置名称
            
        Returns:
            冷却时间（秒）
        """
        base = BASE_COOLDOWN.get(reason, 120.0)
        
        failures = self.failure_counts.get(profile_name, 0)
        if failures > 0:
            multiplier = min(2 ** failures, MAX_BACKOFF_MULTIPLIER)
            return base * multiplier
        
        return base
    
    def record_failure(self, profile_name: str) -> None:
        """记录一次失败"""
        self.failure_counts[profile_name] = self.failure_counts.get(profile_name, 0) + 1
    
    def record_success(self, profile_name: str) -> None:
        """记录成功，清除失败计数"""
        self.failure_counts[profile_name] = 0
    
    def get_failure_count(self, profile_name: str) -> int:
        """获取失败次数"""
        return self.failure_counts.get(profile_name, 0)
    
    def reset(self) -> None:
        """重置所有计数"""
        self.failure_counts.clear()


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
        consecutive_failures: 连续失败次数（用于熔断器）
        circuit_broken: 是否已熔断
    """
    name: str
    provider: str
    api_key: str
    base_url: Optional[str] = None
    cooldown_until: float = 0.0
    failure_reason: Optional[str] = None
    last_good_at: float = 0.0
    
    # 熔断器相关
    consecutive_failures: int = 0
    circuit_broken: bool = False
    
    # 熔断器配置
    CIRCUIT_BREAK_THRESHOLD: int = 5  # 连续失败 5 次后熔断
    CIRCUIT_BREAK_DURATION: float = 600.0  # 熔断 10 分钟
    
    def is_available(self) -> bool:
        """检查配置是否可用（冷却已过期且未熔断）"""
        return not self.circuit_broken and time.time() >= self.cooldown_until
    
    def is_healthy(self) -> bool:
        """检查配置是否健康（无失败记录且未熔断）"""
        return self.failure_reason is None and not self.circuit_broken
    
    def time_until_available(self) -> float:
        """返回距离可用状态的剩余秒数"""
        remaining = self.cooldown_until - time.time()
        return max(0.0, remaining)
    
    def mark_failure(self, reason: str, cooldown_seconds: float = 300.0) -> None:
        """标记配置失败，可能触发熔断。
        
        Args:
            reason: 失败原因字符串
            cooldown_seconds: 冷却时间（秒）
        """
        self.consecutive_failures += 1
        self.failure_reason = reason
        
        # 熔断：连续失败超过阈值
        if self.consecutive_failures >= self.CIRCUIT_BREAK_THRESHOLD:
            self.circuit_broken = True
            self.cooldown_until = time.time() + self.CIRCUIT_BREAK_DURATION
            print(f"[CircuitBreaker] {self.name} opened (failures={self.consecutive_failures})")
        else:
            self.cooldown_until = time.time() + cooldown_seconds
    
    def mark_success(self) -> None:
        """标记配置成功，重置熔断器"""
        if self.circuit_broken:
            print(f"[CircuitBreaker] {self.name} closed")
        
        self.failure_reason = None
        self.last_good_at = time.time()
        self.consecutive_failures = 0
        self.circuit_broken = False
    
    def to_dict(self) -> Dict[str, Any]:
        """转换为字典用于展示"""
        if self.circuit_broken:
            status = "broken"
        elif self.is_available():
            status = "available"
        else:
            status = f"cooldown ({self.time_until_available():.0f}s)"
        
        return {
            "name": self.name,
            "provider": self.provider,
            "status": status,
            "failure_reason": self.failure_reason,
            "consecutive_failures": self.consecutive_failures,
            "circuit_broken": self.circuit_broken,
            "last_good": (
                time.strftime("%H:%M:%S", time.localtime(self.last_good_at))
                if self.last_good_at > 0 else "never"
            ),
        }


class ProfileManager:
    """管理多个 API 配置，支持冷却感知的轮换。
    
    支持：
    - 从配置文件加载（热重载）
    - 自适应冷却时间
    - 熔断器状态管理
    """
    
    def __init__(self, config_path: Optional[str] = None):
        """初始化配置管理器。
        
        Args:
            config_path: 配置文件路径（JSON 格式）
        """
        self._profiles: List[AuthProfile] = []
        self._config_path: Optional[Path] = Path(config_path) if config_path else None
        self._config_mtime: float = 0.0
        self._adaptive_cooldown = AdaptiveCooldown()
        
        if self._config_path and self._config_path.exists():
            self._load_from_file()
    
    def _load_from_file(self) -> None:
        """从配置文件加载"""
        try:
            with open(self._config_path) as f:
                configs = json.load(f)
            
            self._profiles = []
            for cfg in configs:
                if cfg.get("api_key"):
                    # 过滤掉非字段的属性
                    valid_fields = {f.name for f in AuthProfile.__dataclass_fields__.values()}
                    filtered = {k: v for k, v in cfg.items() if k in valid_fields}
                    self._profiles.append(AuthProfile(**filtered))
            
            self._config_mtime = self._config_path.stat().st_mtime
            print(f"[ProfileManager] Loaded {len(self._profiles)} profiles from {self._config_path}")
        except Exception as exc:
            print(f"[ProfileManager] Failed to load profiles: {exc}")
    
    def reload_if_changed(self) -> bool:
        """检查并重新加载配置（如果文件有变化）。
        
        Returns:
            True 表示重新加载了配置，False 表示无变化
        """
        if not self._config_path or not self._config_path.exists():
            return False
        
        try:
            current_mtime = self._config_path.stat().st_mtime
            if current_mtime != self._config_mtime:
                print("[ProfileManager] Config file changed, reloading...")
                self._load_from_file()
                return True
        except Exception as exc:
            print(f"[ProfileManager] Error checking config: {exc}")
        
        return False
    
    @property
    def profiles(self) -> List[AuthProfile]:
        """属性访问，自动检查热重载"""
        self.reload_if_changed()
        return self._profiles
    
    def add_profile(self, profile: AuthProfile) -> None:
        """添加一个配置"""
        self._profiles.append(profile)
    
    def select_profile(self) -> Optional[AuthProfile]:
        """返回第一个可用的配置"""
        self.reload_if_changed()  # 检查热重载
        
        now = time.time()
        for profile in self._profiles:
            if profile.is_available():
                return profile
        return None
    
    def select_all_available(self) -> List[AuthProfile]:
        """返回所有可用的配置（未冷却且未熔断）"""
        self.reload_if_changed()
        return [p for p in self._profiles if p.is_available()]
    
    def mark_failure(
        self,
        profile: AuthProfile,
        reason: Any,
        cooldown_seconds: Optional[float] = None,
    ) -> None:
        """标记配置失败并进入冷却。
        
        使用自适应冷却时间。
        """
        # 记录失败
        self._adaptive_cooldown.record_failure(profile.name)
        
        # 获取冷却时间
        if cooldown_seconds is None:
            reason_str = reason.value if hasattr(reason, 'value') else str(reason)
            cooldown_seconds = self._adaptive_cooldown.get_cooldown(reason_str, profile.name)
        
        # 获取失败原因字符串
        reason_str = reason.value if hasattr(reason, 'value') else str(reason)
        
        profile.mark_failure(reason_str, cooldown_seconds)
    
    def mark_success(self, profile: AuthProfile) -> None:
        """标记配置成功"""
        self._adaptive_cooldown.record_success(profile.name)
        profile.mark_success()
    
    def list_profiles(self) -> List[Dict[str, Any]]:
        """返回所有配置的状态用于展示"""
        self.reload_if_changed()
        return [p.to_dict() for p in self._profiles]
    
    def get_stats(self) -> Dict[str, Any]:
        """返回配置统计信息"""
        available = len(self.select_all_available())
        broken = len([p for p in self._profiles if p.circuit_broken])
        
        return {
            "total": len(self._profiles),
            "available": available,
            "on_cooldown": len(self._profiles) - available - broken,
            "circuit_broken": broken,
            "config_path": str(self._config_path) if self._config_path else None,
        }
    
    def get_failure_stats(self) -> Dict[str, int]:
        """返回失败统计"""
        return dict(self._adaptive_cooldown.failure_counts)
    
    @classmethod
    def from_config_list(cls, config_list: List[Dict[str, str]]) -> "ProfileManager":
        """从配置列表创建 ProfileManager"""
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
        manager = cls()
        manager._profiles = profiles
        return manager


# 全局默认 ProfileManager
_default_manager: Optional[ProfileManager] = None


def get_profile_manager() -> ProfileManager:
    """获取全局 ProfileManager"""
    global _default_manager
    if _default_manager is None:
        _default_manager = ProfileManager()
    return _default_manager


def set_profile_manager(manager: ProfileManager) -> None:
    """设置全局 ProfileManager"""
    global _default_manager
    _default_manager = manager
