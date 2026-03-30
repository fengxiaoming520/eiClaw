# -*- coding: utf-8 -*-
"""
SoulSystem - Agent personality/soul loader.

Soul 系统是 agent 的"灵魂"组件，它从工作区的 SOUL.md 文件加载
agent 的个性定义。这个定义会影响 agent 的行为方式、说话风格等。

支持热重载：SOUL.md 修改后自动生效，无需重启服务。
"""

import time
from pathlib import Path
from typing import Optional

from eiClaw.config import get_config


class SoulSystem:
    """Load and manage agent's soul/personality from SOUL.md.
    
    Soul 系统是 agent 的"灵魂"组件，它从工作区的 SOUL.md 文件加载
    agent 的个性定义。这个定义会影响 agent 的行为方式、说话风格等。
    
    如果 SOUL.md 不存在，会使用默认的基础人格。
    
    支持热重载：SOUL.md 文件修改后自动重新加载。
    """

    def __init__(self, workspace_dir: Optional[Path] = None) -> None:
        """初始化 Soul 系统。
        
        Args:
            workspace_dir: 工作区目录路径。如果为 None，则从配置中获取。
        """
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        # SOUL.md 文件路径
        self.soul_path = workspace_dir / "SOUL.md"
        
        # 默认人格
        self._default_soul: str = "You are a helpful AI assistant."
        
        # 热重载缓存
        self._soul_cache: str = ""
        self._soul_mtime: float = 0.0
    
    def load(self) -> str:
        """加载灵魂内容（带热重载）。
        
        从 SOUL.md 文件读取 agent 的个性定义。
        如果文件不存在，返回默认的基础人格。
        如果文件被修改，自动重新加载。
        
        Returns:
            SOUL.md 的内容，如果不存在则返回默认人格字符串。
        """
        if not self.soul_path.exists():
            return self._default_soul
        
        mtime = self.soul_path.stat().st_mtime
        
        # 检查文件是否被修改
        if mtime != self._soul_mtime:
            content = self.soul_path.read_text(encoding="utf-8").strip()
            self._soul_cache = content
            self._soul_mtime = mtime
            print(f"[Soul] SOUL.md reloaded ({len(content)} bytes)")
        
        return self._soul_cache or self._default_soul
    
    def build_system_prompt(self, extra: str = "") -> str:
        """构建包含灵魂的 system prompt。
        
        将灵魂内容与额外的上下文组合成完整的 system prompt。
        
        Args:
            extra: 额外的上下文内容，可以是空字符串。
            
        Returns:
            组合后的 system prompt，使用双换行分隔各部分。
        """
        parts = [self.load()]
        if extra:
            parts.append(extra)
        return "\n\n".join(parts)
    
    def invalidate(self) -> None:
        """强制刷新缓存（用于测试或手动刷新）"""
        self._soul_mtime = 0.0
        print("[Soul] Cache invalidated")
    
    def get_default(self) -> str:
        """获取默认人格文本"""
        return self._default_soul
    
    def has_custom_soul(self) -> bool:
        """检查是否配置了自定义灵魂"""
        return self.soul_path.exists() and bool(self._soul_cache)
