# -*- coding: utf-8 -*-
"""
Bootstrap loader - loads workspace bootstrap files.

Bootstrap（引导）系统负责在 agent 启动时加载工作区的各类配置文件。
这些文件定义了 agent 的身份、工具、能力等核心信息。

支持热重载：配置文件修改后自动生效，无需重启服务。

加载的文件包括：
- SOUL.md: agent 个性/灵魂
- IDENTITY.md: agent 身份定义
- TOOLS.md: 工具使用指南
- USER.md: 用户相关信息
- HEARTBEAT.md: 心跳任务配置
- BOOTSTRAP.md: 引导额外配置
- AGENTS.md: 多 agent 协作配置

注意：MEMORY 相关文件现在通过 memory/store.py 动态加载，不在此列表中。
"""

import time
from pathlib import Path
from typing import Optional, Dict

from eiClaw.config import get_config

# 默认引导文件列表 - 启动时加载的配置文件
BOOTSTRAP_FILES = [
    "SOUL.md",       # agent 个性/灵魂
    "IDENTITY.md",   # agent 身份定义
    "TOOLS.md",      # 工具使用指南
    "USER.md",       # 用户相关信息
    "HEARTBEAT.md",  # 心跳任务配置
    "BOOTSTRAP.md",  # 引导额外配置
    "AGENTS.md",     # 多 agent 协作配置
]

# 单个文件的最大字符数（防止超大文件）
MAX_FILE_CHARS = 20000
# 所有引导文件的总字符数上限
MAX_TOTAL_CHARS = 150000


class BootstrapLoader:
    """Load bootstrap files from workspace at startup.
    
    引导加载器负责在 agent 启动时从工作区加载各类配置文件。
    这些配置会被组装成 system prompt 的各个部分。
    
    支持三种加载模式：
    - full: 加载所有文件（默认）
    - minimal: 只加载 AGENTS.md 和 TOOLS.md
    - none: 不加载任何文件
    
    支持热重载：配置文件修改后自动重新加载。
    
    文件加载时会进行截断处理，防止：
    1. 单个文件过大（MAX_FILE_CHARS）
    2. 所有文件总和过大（MAX_TOTAL_CHARS）
    """

    def __init__(self, workspace_dir: Optional[Path] = None) -> None:
        """初始化引导加载器。
        
        Args:
            workspace_dir: 工作区目录路径。如果为 None，则从配置中获取。
        """
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.workspace_dir = workspace_dir
        
        # 缓存
        self._cache: Dict[str, str] = {}
        self._cache_time: float = 0.0
        self._cache_ttl: float = 60.0  # 缓存 60 秒
        
        # 文件修改时间缓存
        self._file_mtimes: Dict[str, float] = {}

    def _get_file_mtime(self, name: str) -> float:
        """获取文件的修改时间"""
        path = self.workspace_dir / name
        if not path.exists():
            return 0.0
        return path.stat().st_mtime

    def _should_reload(self) -> bool:
        """检查是否需要重新加载（文件被修改）"""
        for name in BOOTSTRAP_FILES:
            current_mtime = self._get_file_mtime(name)
            cached_mtime = self._file_mtimes.get(name, 0.0)
            if current_mtime != cached_mtime:
                return True
        return False

    def _update_mtimes(self) -> None:
        """更新文件修改时间缓存"""
        for name in BOOTSTRAP_FILES:
            self._file_mtimes[name] = self._get_file_mtime(name)

    def load_file(self, name: str, force: bool = False) -> str:
        """加载单个引导文件（带热重载）。
        
         Args:
            name: 文件名（如 "SOUL.md"）
            force: 是否强制重新读取
            
        Returns:
            文件内容，如果不存在或出错则返回空字符串。
        """
        path = self.workspace_dir / name
        if not path.is_file():
            return ""
        
        current_mtime = path.stat().st_mtime
        cached_mtime = self._file_mtimes.get(name, 0.0)
        
        # 检查是否需要重新读取
        if not force and name in self._cache and current_mtime == cached_mtime:
            return self._cache[name]
        
        try:
            content = path.read_text(encoding="utf-8")
            self._cache[name] = content
            self._file_mtimes[name] = current_mtime
            return content
        except Exception:
            return ""

    def truncate_file(self, content: str, max_chars: int = MAX_FILE_CHARS) -> str:
        """截断过大的文件内容。
        
        在换行边界处截断内容，保留前半部分。
        这样可以保持内容的可读性（不会截断在行中间）。
        
        Args:
            content: 原始文件内容
            max_chars: 最大字符数限制
            
        Returns:
            截断后的内容，如果未超过限制则返回原内容。
        """
        if len(content) <= max_chars:
            return content
        # 在 max_chars 位置向前查找最后一个换行符
        cut = content.rfind("\n", 0, max_chars)
        # 如果没找到换行符，直接在 max_chars 处截断
        if cut <= 0:
            cut = max_chars
        # 添加截断提示
        return content[:cut] + f"\n\n[... truncated ({len(content)} chars total) ...]"

    def load_all(self, mode: str = "full", force: bool = False) -> Dict[str, str]:
        """加载所有引导文件（带热重载和缓存）。
        
        Args:
            mode: 加载模式，可选值：
                - "full": 加载所有 BOOTSTRAP_FILES 中的文件
                - "minimal": 只加载 AGENTS.md 和 TOOLS.md
                - "none": 不加载任何文件
            force: 是否强制刷新缓存
            
        Returns:
            字典，键为文件名，值为文件内容（已截断）。
        """
        # none 模式：直接返回空字典
        if mode == "none":
            return {}

        # 检查是否需要重新加载（文件被修改）
        if not force and not self._should_reload():
            # 检查缓存是否有效
            if time.time() - self._cache_time < self._cache_ttl:
                cached_result = getattr(self, f"_cache_{mode}", None)
                if cached_result is not None:
                    return cached_result

        # 重新加载
        result = self._do_load(mode)
        
        # 更新缓存
        self._cache_time = time.time()
        self._update_mtimes()
        setattr(self, f"_cache_{mode}", result)
        
        return result

    def _do_load(self, mode: str) -> Dict[str, str]:
        """实际执行加载逻辑"""
        if mode == "minimal":
            names = ["AGENTS.md", "TOOLS.md"]
        else:
            names = list(BOOTSTRAP_FILES)

        result: Dict[str, str] = {}
        total = 0
        
        for name in names:
            raw = self.load_file(name, force=True)  # 强制重新读取最新内容
            if not raw:
                continue
            
            # 第一次截断：单个文件大小限制
            truncated = self.truncate_file(raw)
            
            # 检查是否会超过总字符数限制
            if total + len(truncated) > MAX_TOTAL_CHARS:
                remaining = MAX_TOTAL_CHARS - total
                if remaining > 0:
                    # 还有剩余空间，进行第二次截断
                    truncated = self.truncate_file(raw, remaining)
                else:
                    # 没有剩余空间了，跳过剩余文件
                    break
                    
            result[name] = truncated
            total += len(truncated)
            
        return result

    def invalidate(self) -> None:
        """清除所有缓存，强制下次加载时重新读取"""
        self._cache.clear()
        self._cache_time = 0.0
        self._file_mtimes.clear()
        # 清除模式缓存
        for mode in ("full", "minimal"):
            cache_key = f"_cache_{mode}"
            if hasattr(self, cache_key):
                delattr(self, cache_key)
        print("[Bootstrap] Cache invalidated")

    def reload_if_changed(self) -> bool:
        """检查文件是否有变化，如有则重新加载
        
        Returns:
            True 表示有文件被修改并重新加载，False 表示无变化
        """
        if self._should_reload():
            self.invalidate()
            print("[Bootstrap] Files changed, cache refreshed")
            return True
        return False

    def get_stats(self) -> Dict:
        """获取加载器统计信息"""
        return {
            "cached_files": len(self._cache),
            "cache_time": self._cache_time,
            "cache_ttl": self._cache_ttl,
            "workspace": str(self.workspace_dir),
        }
