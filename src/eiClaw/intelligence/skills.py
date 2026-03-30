# -*- coding: utf-8 -*-
"""
Skills Manager - 渐进式披露技能管理器。

支持：
- 渐进式披露：仅加载与用户查询相关的技能
- 懒加载：body 内容按需加载
- 轻量索引：启动时仅加载元数据
"""

from pathlib import Path
from typing import Any, Dict, List, Optional
import re

from eiClaw.config import get_config

# 配置常量
MAX_SKILLS = 150
SKILL_MAX_CHARS = 2000  # 上下文最大字符数
SKILL_MAX_IN_CONTEXT = 5  # 最多包含 5 个技能


class SkillIndex:
    """技能索引（轻量级，不包含 body）"""
    
    def __init__(self, name: str, description: str, invocation: str, path: str):
        self.name = name
        self.description = description
        self.invocation = invocation
        self.path = path
        self._body: Optional[str] = None
    
    def load_body(self) -> str:
        """懒加载 body"""
        if self._body is None:
            skill_md = Path(self.path) / "SKILL.md"
            if skill_md.exists():
                try:
                    content = skill_md.read_text(encoding="utf-8")
                    if content.startswith("---"):
                        parts = content.split("---", 2)
                        if len(parts) >= 3:
                            self._body = parts[2].strip()
                            return self._body
                    self._body = content.strip()
                except Exception:
                    self._body = ""
            else:
                self._body = ""
        return self._body or ""


class SkillsManager:
    """渐进式披露技能管理器
    
    与传统的全量披露不同，渐进式披露仅在需要时加载相关技能，
    根据用户查询动态选择最匹配的技能，避免不必要的 Token 消耗。
    """
    
    def __init__(self, workspace_dir: Optional[Path] = None) -> None:
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.workspace_dir = workspace_dir
        self._index: List[SkillIndex] = []
        self._body_loaded: set = set()
        
        # 热重载跟踪
        self._last_scan_time: float = 0.0
        self._scan_dirs_mtime: Dict[Path, float] = {}
    
    def _parse_frontmatter(self, text: str) -> dict[str, str]:
        """解析 YAML frontmatter"""
        meta: dict[str, str] = {}
        if not text.startswith("---"):
            return meta
        parts = text.split("---", 2)
        if len(parts) < 3:
            return meta
        for line in parts[1].strip().splitlines():
            if ":" not in line:
                continue
            key, _, value = line.strip().partition(":")
            meta[key.strip()] = value.strip()
        return meta
    
    def _scan_dir(self, base: Path) -> List[SkillIndex]:
        """扫描目录查找技能"""
        found: List[SkillIndex] = []
        if not base.is_dir():
            return found

        for child in sorted(base.iterdir()):
            if not child.is_dir():
                continue
            skill_md = child / "SKILL.md"
            if not skill_md.is_file():
                continue
            try:
                content = skill_md.read_text(encoding="utf-8")
            except Exception:
                continue
            
            meta = self._parse_frontmatter(content)
            if not meta.get("name"):
                continue
            
            found.append(SkillIndex(
                name=meta.get("name", ""),
                description=meta.get("description", ""),
                invocation=meta.get("invocation", ""),
                path=str(child),
            ))
        return found
    
    def discover(self, extra_dirs: List[Path] = None) -> None:
        """发现技能（仅加载索引）"""
        scan_order: List[Path] = []
        
        if extra_dirs:
            scan_order.extend(extra_dirs)
        scan_order.extend([
            self.workspace_dir / "skills",
            self.workspace_dir / ".skills",
            self.workspace_dir / ".agents" / "skills",
            Path.cwd() / ".agents" / "skills",
            Path.cwd() / "skills",
        ])

        seen: Dict[str, SkillIndex] = {}
        for d in scan_order:
            for skill in self._scan_dir(d):
                seen[skill.name] = skill

        self._index = list(seen.values())[:MAX_SKILLS]
        
        # 更新扫描时间
        import time
        self._last_scan_time = time.time()
    
    # ===== 渐进式披露核心 =====
    
    def get_relevant_skills(self, query: str) -> List[SkillIndex]:
        """根据查询获取相关技能（渐进式披露核心）"""
        if not query or not self._index:
            return []
        
        query_lower = query.lower()
        keywords = self._extract_keywords(query_lower)
        
        scored: List[tuple[float, SkillIndex]] = []
        for skill in self._index:
            score = self._calculate_score(skill, query_lower, keywords)
            if score > 0:
                scored.append((score, skill))
        
        # 按分数降序排序
        scored.sort(reverse=True)
        return [s[1] for s in scored[:SKILL_MAX_IN_CONTEXT]]
    
    def _extract_keywords(self, text: str) -> List[str]:
        """从文本中提取关键词"""
        keywords: set = set()
        
        # 英文：按非字母字符分割
        for word in re.split(r'[^\w]+', text):
            if len(word) >= 3:
                keywords.add(word.lower())
        
        # 中文：提取 2-4 字连续中文
        keywords.update(re.findall(r'[\u4e00-\u9fff]{2,4}', text))
        
        return list(keywords)
    
    def _calculate_score(self, skill: SkillIndex, query: str, 
                        keywords: List[str]) -> float:
        """计算技能与查询的相关性分数"""
        score = 0.0
        
        # 1. 名称完全包含（最高权重）
        if skill.name.lower() in query:
            score += 4.0
        
        # 2. 查询词在名称中
        for kw in keywords:
            if kw in skill.name.lower():
                score += 2.0
            if kw in skill.description.lower():
                score += 1.0
            if kw in skill.invocation.lower():
                score += 1.5
        
        return score
    
    def format_skills_for_context(self, query: str = "") -> str:
        """格式化技能供上下文使用（渐进式披露）"""
        if not query:
            return ""
        
        relevant = self.get_relevant_skills(query)
        if not relevant:
            return ""
        
        # 预加载 body
        for s in relevant:
            if s.name not in self._body_loaded:
                s.load_body()
                self._body_loaded.add(s.name)
        
        return self._format_block(relevant)
    
    def _format_block(self, skills: List[SkillIndex]) -> str:
        """格式化技能块"""
        lines = ["## Available Skills", ""]
        total_chars = 0
        
        for skill in skills:
            body = skill.load_body()
            
            block = (
                f"### Skill: {skill.name}\n"
                f"Description: {skill.description}\n"
                f"Invocation: {skill.invocation}\n"
            )
            
            # 截断过长的 body
            if body:
                max_body_len = 500
                if len(body) > max_body_len:
                    body = body[:max_body_len] + "\n...(truncated)"
                block += f"\n{body}\n"
            
            block += "\n"
            
            # 检查总长度限制
            if total_chars + len(block) > SKILL_MAX_CHARS:
                lines.append("(... more skills truncated)")
                break
            
            lines.append(block)
            total_chars += len(block)
        
        return "\n".join(lines)
    
    # ===== 热重载支持 =====
    
    def discover_if_changed(self) -> bool:
        """检查技能目录是否变更（用于热重载）"""
        changed = False
        
        scan_dirs = [
            self.workspace_dir / "skills",
            self.workspace_dir / ".skills",
            self.workspace_dir / ".agents" / "skills",
            Path.cwd() / ".agents" / "skills",
            Path.cwd() / "skills",
        ]
        
        for d in scan_dirs:
            if not d.exists():
                continue
            
            try:
                mtime = d.stat().st_mtime
                if d not in self._scan_dirs_mtime:
                    changed = True
                    self._scan_dirs_mtime[d] = mtime
                elif self._scan_dirs_mtime[d] != mtime:
                    changed = True
                    self._scan_dirs_mtime[d] = mtime
            except Exception:
                pass
        
        if changed:
            self.discover()
        
        return changed
    
    # ===== 兼容性方法 =====
    
    @property
    def skills(self) -> List[dict]:
        """兼容旧接口：返回所有技能（不包含 body）"""
        return [
            {
                "name": s.name,
                "description": s.description,
                "invocation": s.invocation,
                "path": s.path
            }
            for s in self._index
        ]
    
    def format_prompt_block(self) -> str:
        """兼容旧接口（渐进式披露模式下返回空，由 run_turn 时动态加载）"""
        return ""
