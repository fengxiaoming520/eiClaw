from pathlib import Path
from typing import Any, Optional

from eiClaw.config import get_config

# 技能数量上限
MAX_SKILLS = 150
# 技能提示块的最大字符数
MAX_SKILLS_PROMPT = 30000


class SkillsManager:
    """Discover and manage skills from workspace.
    
    技能管理器负责从工作区发现和管理技能。
    它会扫描预定义的目录列表，查找包含 SKILL.md 文件的子目录，
    解析其中的 frontmatter 元数据，并将技能组织成提示块供 LLM 使用。
    
    扫描顺序（后面的目录会覆盖前面的同名技能）：
    1. 额外指定的目录（extra_dirs）
    2. workspace/skills
    3. workspace/.skills
    4. workspace/.agents/skills
    5. .agents/skills（相对于当前目录）
    6. skills（相对于当前目录）
    """

    def __init__(self, workspace_dir: Optional[Path] = None) -> None:
        """初始化技能管理器。
        
        Args:
            workspace_dir: 工作区目录路径。如果为 None，则从配置中获取。
        """
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.workspace_dir = workspace_dir
        self.skills: list[dict[str, str]] = []  # 已发现的技能列表
    
    def _parse_frontmatter(self, text: str) -> dict[str, str]:
        """解析简单的 YAML frontmatter。
        
        Frontmatter 是 SKILL.md 文件开头的元数据块，格式为：
        ---
        name: skill_name
        description: 技能描述
        invocation: @skill_name
        ---
        
        Args:
            text: SKILL.md 文件的完整内容
            
        Returns:
            包含 frontmatter 键值对的字典。如果解析失败返回空字典。
        """
        meta: dict[str, str] = {}
        
        # 检查是否以 --- 开头（frontmatter 标记）
        if not text.startswith("---"):
            return meta
            
        # 按 --- 分割，取中间部分
        parts = text.split("---", 2)
        if len(parts) < 3:
            return meta
            
        # 解析每一行的 key: value
        for line in parts[1].strip().splitlines():
            if ":" not in line:
                continue
            key, _, value = line.strip().partition(":")
            meta[key.strip()] = value.strip()
            
        return meta
    
    def _scan_dir(self, base: Path) -> list[dict[str, str]]:
        """扫描目录查找技能。
        
        扫描指定目录，查找所有包含 SKILL.md 文件的子目录。
        每个子目录代表一个技能。
        
        Args:
            base: 要扫描的根目录
            
        Returns:
            技能字典列表，每个字典包含 name, description, invocation, body, path。
        """
        found: list[dict[str, str]] = []
        
        if not base.is_dir():
            return found

        # 遍历目录下的所有子目录（按字母顺序排序）
        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
                
            # 检查是否存在 SKILL.md 文件
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
                
            # 读取 SKILL.md 内容
            try:
                content = skill_md.read_text(encoding="utf-8")
            except Exception:
                continue
                
            # 解析 frontmatter
            meta = self._parse_frontmatter(content)
            if not meta.get("name"):
                continue  # 没有 name 的技能被跳过
                
            # 提取 body（frontmatter 之后的内容）
            body = ""
            if content.startswith("---"):
                parts = content.split("---", 2)
                if len(parts) >= 3:
                    body = parts[2].strip()
                    
            # 构建技能字典
            found.append({
                "name": meta.get("name", ""),
                "description": meta.get("description", ""),
                "invocation": meta.get("invocation", ""),
                "body": body,
                "path": str(child),
            })
            
        return found
    
    def discover(self, extra_dirs: list[Path] | None = None) -> None:
        """发现工作区中的技能。
        
        扫描多个目录查找技能，后面的目录会覆盖前面的同名技能。
        
        Args:
            extra_dirs: 额外的扫描目录列表。这些目录会优先扫描。
        """
        # 构建扫描顺序列表
        scan_order: list[Path] = []
        
        # 1. 额外指定的目录
        if extra_dirs:
            scan_order.extend(extra_dirs)

        # 2. 工作区内的 skills 目录
        scan_order.append(self.workspace_dir / "skills")
        scan_order.append(self.workspace_dir / ".skills")
        scan_order.append(self.workspace_dir / ".agents" / "skills")
        
        # 3. 当前目录下的 .agents/skills
        scan_order.append(Path.cwd() / ".agents" / "skills")
        scan_order.append(Path.cwd() / "skills")

        # 使用字典去重，后扫描的同名技能会覆盖先扫描的
        seen: dict[str, dict[str, str]] = {}
        for d in scan_order:
            for skill in self._scan_dir(d):
                seen[skill["name"]] = skill

        # 转换为列表并限制数量
        self.skills = list(seen.values())[:MAX_SKILLS]
    
    def format_prompt_block(self) -> str:
        """将技能格式化为提示块。
        
        将所有已发现的技能格式化为 LLM 可读的提示文本。
        每个技能包含名称、描述、调用方式和详细内容。
        
        Returns:
            格式化的技能提示块，如果没有任何技能则返回空字符串。
        """
        if not self.skills:
            return ""
            
        lines = ["## Available Skills", ""]  # 标题行
        total = 0  # 当前字符总数
        
        for skill in self.skills:
            # 构建单个技能的文本块
            block = (
                f"### Skill: {skill['name']}\n"
                f"Description: {skill['description']}\n"
                f"Invocation: {skill['invocation']}\n"
            )
            
            # 如果有详细内容，添加到块中
            if skill.get("body"):
                block += f"\n{skill['body']}\n"
                
            block += "\n"  # 块之间空行
            
            # 检查是否超过最大字符数限制
            if total + len(block) > MAX_SKILLS_PROMPT:
                lines.append("(... more skills truncated)")
                break
                
            lines.append(block)
            total += len(block)
            
        return "\n".join(lines)
