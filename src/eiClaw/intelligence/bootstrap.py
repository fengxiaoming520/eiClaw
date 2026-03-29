"""
Bootstrap loader - loads workspace bootstrap files.

Bootstrap（引导）系统负责在 agent 启动时加载工作区的各类配置文件。
这些文件定义了 agent 的身份、工具、能力等核心信息。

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

from pathlib import Path
from typing import Optional

from eiClaw.config import get_config

# 默认引导文件列表 - 启动时加载的配置文件
# 注意：MEMORY 相关文件现在通过 memory/store.py 动态加载
BOOTSTRAP_FILES = [
    "SOUL.md",       # agent 个性/灵魂
    "IDENTITY.md",   # agent 身份定义
    "TOOLS.md",      # 工具使用指南
    "USER.md",       # 用户相关信息
    "HEARTBEAT.md", # 心跳任务配置
    "BOOTSTRAP.md", # 引导额外配置
    "AGENTS.md",    # 多 agent 协作配置
    # MEMORY.md 已移除 → 现在通过 memory/store.py 动态加载原子文件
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

    def load_file(self, name: str) -> str:
        """加载单个引导文件。
        
        尝试读取工作区中指定的引导文件。
        如果文件不存在或读取失败，返回空字符串。
        
        Args:
            name: 文件名（如 "SOUL.md"）
            
        Returns:
            文件内容，如果不存在或出错则返回空字符串。
        """
        path = self.workspace_dir / name
        if not path.is_file():
            return ""
        try:
            return path.read_text(encoding="utf-8")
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

    def load_all(self, mode: str = "full") -> dict[str, str]:
        """加载所有引导文件。
        
        根据指定模式加载引导文件，并进行必要的截断处理。
        
        Args:
            mode: 加载模式，可选值：
                - "full": 加载所有 BOOTSTRAP_FILES 中的文件
                - "minimal": 只加载 AGENTS.md 和 TOOLS.md
                - "none": 不加载任何文件
                
        Returns:
            字典，键为文件名，值为文件内容（已截断）。
        """
        # none 模式：直接返回空字典
        if mode == "none":
            return {}

        # minimal 模式：只加载最少的必要文件
        if mode == "minimal":
            names = ["AGENTS.md", "TOOLS.md"]
        else:
            # full 模式：加载所有文件
            names = list(BOOTSTRAP_FILES)

        result: dict[str, str] = {}
        total = 0  # 已加载的总字符数
        
        for name in names:
            raw = self.load_file(name)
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
