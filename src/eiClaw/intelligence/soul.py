from pathlib import Path
from typing import Optional

from eiClaw.config import get_config


class SoulSystem:
    """Load and manage agent's soul/personality from SOUL.md.
    
    Soul 系统是 agent 的"灵魂"组件，它从工作区的 SOUL.md 文件加载
    agent 的个性定义。这个定义会影响 agent 的行为方式、说话风格等。
    
    如果 SOUL.md 不存在，会使用默认的基础人格。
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
    
    def load(self) -> str:
        """加载灵魂内容。
        
        从 SOUL.md 文件读取 agent 的个性定义。
        如果文件不存在，返回默认的基础人格。
        
        Returns:
            SOUL.md 的内容，如果不存在则返回默认人格字符串。
        """
        if self.soul_path.exists():
            # 读取并去除首尾空白
            return self.soul_path.read_text(encoding="utf-8").strip()
        return "You are a helpful AI assistant."
    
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