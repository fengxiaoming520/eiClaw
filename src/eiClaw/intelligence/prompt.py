from datetime import datetime, timezone
from typing import Any, Optional

from eiClaw.config import get_config


def build_system_prompt(
    mode: str = "full",
    bootstrap: dict[str, str] | None = None,
    skills_block: str = "",
    memory_context: str = "",
    agent_id: str = "main",
    channel: str = "terminal",
) -> str:
    """Build system prompt with 8 layers.
    
    将各种上下文组装成完整的 system prompt。
    
    Args:
        mode: 提示词模式
            - "full": 主 agent，包含所有 8 层
            - "minimal": 子 agent/cron，只包含基础层
            - "none": 最小提示
        bootstrap: 引导文件内容字典（从 BootstrapLoader 加载）
        skills_block: 技能提示块（从 SkillsManager 生成）
        memory_context: 召回的记忆上下文（从 Memory 搜索得到）
        agent_id: agent 标识符
        channel: 通信渠道（terminal/telegram/discord/slack）
        
    Returns:
        组装好的完整 system prompt 字符串
    """
    if bootstrap is None:
        bootstrap = {}

    config = get_config()
    sections: list[str] = []  # 存储各个部分的提示词

    # ========== 第 1 层：Identity（身份） ==========
    # 这是 agent 的基本身份定义，定义了"我是谁"
    # 如果 IDENTITY.md 不存在，使用默认的"有帮助的 AI 助手"
    identity = bootstrap.get("IDENTITY.md", "").strip()
    sections.append(identity if identity else "You are a helpful personal AI assistant.")

    # ========== 第 2 层：Soul（灵魂/个性） ==========
    # 只有 full 模式才包含这一层
    # 这是 agent 的"性格"，影响说话方式和行为风格
    if mode == "full":
        soul = bootstrap.get("SOUL.md", "").strip()
        if soul:
            sections.append(f"## Personality\n\n{soul}")

    # ========== 第 3 层：Tool Guidelines（工具使用指南） ==========
    # 定义如何正确使用各种工具的指南
    tools_md = bootstrap.get("TOOLS.md", "").strip()
    if tools_md:
        sections.append(f"## Tool Usage Guidelines\n\n{tools_md}")

    # ========== 第 4 层：Skills（技能） ==========
    # 只有 full 模式才包含技能
    # 技能是预定义的能力，agent 可以调用它们来完成任务
    if mode == "full" and skills_block:
        sections.append(skills_block)

    # ========== 第 5 层：Memory（记忆） ==========
    # 包含长期记忆和召回的记忆
    # - Evergreen Memory: 永久记住的重要信息
    # - Recalled Memories: 搜索召回的相关记忆
    if mode == "full":
        mem_md = bootstrap.get("MEMORY.md", "").strip()
        parts: list[str] = []
        
        if mem_md:
            parts.append(f"### Evergreen Memory\n\n{mem_md}")
        if memory_context:
            parts.append(f"### Recalled Memories (auto-searched)\n\n{memory_context}")
            
        if parts:
            sections.append("## Memory\n\n" + "\n\n".join(parts))
            
        # 添加记忆使用指令
        sections.append(
            "## Memory Instructions\n\n"
            "- Use memory_write to save important user facts and preferences.\n"
            "- Reference remembered facts naturally in conversation.\n"
            "- Use memory_search to recall specific past information."
        )

    # ========== 第 6 层：Bootstrap Context（引导上下文） ==========
    # 加载其他配置文件：HEARTBEAT、BOOTSTRAP、AGENTS、USER
    # minimal 模式也会加载这些
    if mode in ("full", "minimal"):
        for name in ["HEARTBEAT.md", "BOOTSTRAP.md", "AGENTS.md", "USER.md"]:
            content = bootstrap.get(name, "").strip()
            if content:
                # 移除 .md 后缀作为标题
                sections.append(f"## {name.replace('.md', '')}\n\n{content}")

    # ========== 第 7 层：Runtime Context（运行时上下文） ==========
    # 包含当前运行时的动态信息
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sections.append(
        f"## Runtime Context\n\n"
        f"- Agent ID: {agent_id}\n- Model: {config.model_id}\n"
        f"- Channel: {channel}\n- Current time: {now}\n- Prompt mode: {mode}"
    )

    # ========== 第 8 层：Channel Hints（渠道提示） ==========
    # 根据不同渠道调整输出格式
    hints = {
        "terminal": "You are responding via a terminal REPL. Markdown is supported.",
        "telegram": "You are responding via Telegram. Keep messages concise.",
        "discord": "You are responding via Discord. Keep messages under 2000 characters.",
        "slack": "You are responding via Slack. Use Slack mrkdwn formatting.",
    }
    sections.append(f"## Channel\n\n{hints.get(channel, f'You are responding via {channel}.')}")

    # 使用双换行符连接各个部分
    return "\n\n".join(sections)
