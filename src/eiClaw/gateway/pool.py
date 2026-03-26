"""
AgentPool - 多 Agent 配置与会话管理

功能:
  - 注册和管理多个 Agent 配置
  - 每个 Agent 可有独立的名称、人格、模型选择
  - 会话管理：按会话键隔离对话历史
  - 支持动态创建和更新 Agent

核心概念:
  - AgentConfig: 单个 Agent 的配置数据类
  - AgentPool: 管理所有 Agent 及其会话的容器
  - Session: 对话历史，按 session_key 隔离
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .binding import normalize_agent_id, build_session_key


# =============================================================================
# 常量定义
# =============================================================================

# Agent 配置存储目录
DEFAULT_AGENTS_DIR = ".agents"

# =============================================================================
# AgentConfig - Agent 配置
# =============================================================================

@dataclass
class AgentConfig:
    """
    单个 Agent 的配置数据类
    
    属性:
        id: Agent 唯一标识符 (规范化后的小写格式)
        name: Agent 显示名称
        personality: Agent 人格描述 (影响系统提示词)
        model: 使用的模型 ID (空则使用默认)
        dm_scope: 消息隔离粒度
    """
    id: str
    name: str
    personality: str = ""
    model: str = ""
    dm_scope: str = "per-peer"  # "main" | "per-peer" | "per-channel-peer" | "per-account-channel-peer"

    def __post_init__(self) -> None:
        """初始化后自动规范化 ID"""
        self.id = normalize_agent_id(self.id)

    @property
    def effective_model(self) -> str:
        """
        获取实际使用的模型 ID
        
        优先使用配置的模型，未配置则从环境变量读取。
        """
        return self.model or os.getenv("MODEL_ID", "deepseek-chat")

    def system_prompt(self) -> str:
        """
        生成系统提示词
        
        根据 Agent 的名称和人格构建系统提示词。
        """
        parts = [f"You are {self.name}."]
        if self.personality:
            parts.append(f"Your personality: {self.personality}")
        parts.append("Answer questions helpfully and stay in character.")
        return " ".join(parts)
    

# =============================================================================
# AgentPool - Agent 池
# =============================================================================

class AgentPool:
    """
    多 Agent 配置与会话管理池
    
    功能:
      - 注册新的 Agent
      - 获取 Agent 配置
      - 管理会话历史
      - 动态创建或更新 Agent
    
    使用示例:
        pool = AgentPool()
        
        # 注册 Agent
        pool.register(AgentConfig(
            id="luna",
            name="Luna",
            personality="friendly and helpful"
        ))
        
        # 获取会话
        session = pool.get_session("agent:luna:direct:user123")
        session.append({"role": "user", "content": "Hello"})
        
        # 列出所有 Agent
        for agent in pool.list_agents():
            print(agent.name)
    """

    def __init__(self, agents_base: Optional[Path] = None) -> None:
        """
        初始化 Agent 池
        
        Args:
            agents_base: Agent 配置存储目录 (可选)
        """
        self._agents: dict[str, AgentConfig] = {}
        self._agents_base = agents_base or Path(DEFAULT_AGENTS_DIR)
        self._sessions: dict[str, list[dict]] = {}

    def register(self, config: AgentConfig) -> None:
        """
        注册一个新的 Agent
        
        如果已存在同名 Agent，则覆盖。
        
        Args:
            config: Agent 配置
        """
        aid = normalize_agent_id(config.id)
        config.id = aid
        self._agents[aid] = config

    def get_agent(self, agent_id: str) -> Optional[AgentConfig]:
        """
        根据 ID 获取 Agent 配置
        
        Args:
            agent_id: Agent ID
            
        Returns:
            Agent 配置，不存在则返回 None
        """
        return self._agents.get(normalize_agent_id(agent_id))

    def list_agents(self) -> list[AgentConfig]:
        """
        列出所有已注册的 Agent
        
        Returns:
            Agent 配置列表
        """
        return list(self._agents.values())

    def get_session(self, session_key: str) -> list[dict]:
        """
        获取或创建会话
        
        会话键决定对话历史的隔离范围。
        
        Args:
            session_key: 会话键 (由 build_session_key 生成)
            
        Returns:
            消息列表，可直接 append 新消息
        """
        if session_key not in self._sessions:
            self._sessions[session_key] = []
        return self._sessions[session_key]

    def list_sessions(self, agent_id: str = "") -> dict[str, int]:
        """
        列出所有会话
        
        可按 Agent ID 过滤。
        
        Args:
            agent_id: 可选的 Agent ID 过滤
            
        Returns:
            字典 {session_key: message_count}
        """
        aid = normalize_agent_id(agent_id) if agent_id else ""
        return {
            k: len(v) for k, v in self._sessions.items()
            if not aid or k.startswith(f"agent:{aid}:")
        }

    def clear_session(self, session_key: str) -> None:
        """
        清除指定会话
        
        Args:
            session_key: 要清除的会话键
        """
        if session_key in self._sessions:
            del self._sessions[session_key]

    def get_or_create_agent(
        self,
        agent_id: str,
        name: str = "",
        personality: str = "",
        model: str = "",
        dm_scope: str = "per-peer",
    ) -> AgentConfig:
        """
        获取现有 Agent 或创建新 Agent
        
        如果 Agent 已存在，使用提供的参数更新其配置。
        
        Args:
            agent_id: Agent ID
            name: 显示名称
            personality: 人格描述
            model: 模型 ID
            dm_scope: 消息隔离粒度
            
        Returns:
            Agent 配置
        """
        aid = normalize_agent_id(agent_id)
        
        if aid in self._agents:
            # 更新现有 Agent
            existing = self._agents[aid]
            if name:
                existing.name = name
            if personality:
                existing.personality = personality
            if model:
                existing.model = model
            if dm_scope:
                existing.dm_scope = dm_scope
            return existing
        
        # 创建新 Agent
        config = AgentConfig(
            id=aid,
            name=name or aid.title(),  # 默认使用 ID 的标题形式
            personality=personality,
            model=model,
            dm_scope=dm_scope,
        )
        self.register(config)
        return config

