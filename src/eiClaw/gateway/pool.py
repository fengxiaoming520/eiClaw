# -*- coding: utf-8 -*-
"""
AgentPool - 多 Agent 配置与会话管理

功能:
  - 注册和管理多个 Agent 配置
  - 每个 Agent 可有独立的名称、人格、模型选择
  - 会话管理：按会话键隔离对话历史
  - 支持动态创建和更新 Agent
  - 会话历史上限控制，防止内存泄漏
  - 线程安全，支持多协程并发访问
"""

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, List, Dict

from .binding import normalize_agent_id, build_session_key


# =============================================================================
# 常量定义
# =============================================================================

# Agent 配置存储目录
DEFAULT_AGENTS_DIR = ".agents"

# 会话历史上限
MAX_HISTORY = 100  # 最多保留 100 条消息
COMPRESS_THRESHOLD = 150  # 触发压缩的阈值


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
    id: str = ""
    name: str = ""
    personality: str = ""
    model: str = ""
    dm_scope: str = "per-peer"  # "main" | "per-peer" | "per-channel-peer" | "per-account-channel-peer"

    def __post_init__(self) -> None:
        """初始化后自动规范化 ID"""
        if self.id:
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
      - 管理会话历史（带上限控制）
      - 动态创建或更新 Agent
      - 线程安全，支持多协程并发访问
    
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
        self._agents: Dict[str, AgentConfig] = {}
        self._agents_base = agents_base or Path(DEFAULT_AGENTS_DIR)
        self._sessions: Dict[str, List[dict]] = {}
        self._lock = threading.RLock()  # 递归锁，支持嵌套调用

    def register(self, config: AgentConfig) -> None:
        """
        注册一个新的 Agent
        
        如果已存在同名 Agent，则覆盖。
        
        Args:
            config: Agent 配置
        """
        with self._lock:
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
        with self._lock:
            return self._agents.get(normalize_agent_id(agent_id))

    def list_agents(self) -> List[AgentConfig]:
        """
        列出所有已注册的 Agent
        
        Returns:
            Agent 配置列表
        """
        with self._lock:
            return list(self._agents.values())

    def get_session(self, session_key: str) -> List[dict]:
        """
        获取或创建会话（带历史上限控制）
        
        会话键决定对话历史的隔离范围。
        当会话超过 COMPRESS_THRESHOLD 条消息时，自动压缩保留最近消息。
        
        Args:
            session_key: 会话键 (由 build_session_key 生成)
            
        Returns:
            消息列表，可直接 append 新消息
        """
        with self._lock:
            if session_key not in self._sessions:
                self._sessions[session_key] = []
            session = self._sessions[session_key]
            
            # 超过压缩阈值时触发清理
            if len(session) > COMPRESS_THRESHOLD:
                self._compress_session(session_key)
            
            return session
    
    def _compress_session(self, session_key: str) -> None:
        """
        压缩会话历史，保留 system prompt + 最近消息
        
        Args:
            session_key: 会话键
        """
        session = self._sessions[session_key]
        if len(session) <= MAX_HISTORY:
            return
        
        # 找出 system prompt 的位置
        system_idx = 0
        for i, msg in enumerate(session):
            if msg.get("role") == "system":
                system_idx = i
                break
        
        # 保留 system + 最近消息
        keep = session[:system_idx + 1] + session[-(MAX_HISTORY - system_idx - 1):]
        self._sessions[session_key] = keep
        print(f"[AgentPool] Session {session_key[:30]}... compressed: {len(session)} -> {len(keep)}")

    def list_sessions(self, agent_id: str = "") -> Dict[str, int]:
        """
        列出所有会话
        
        可按 Agent ID 过滤。
        
        Args:
            agent_id: 可选的 Agent ID 过滤
            
        Returns:
            字典 {session_key: message_count}
        """
        with self._lock:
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
        with self._lock:
            if session_key in self._sessions:
                del self._sessions[session_key]

    def clear_all_sessions(self) -> int:
        """
        清除所有会话
        
        Returns:
            清除的会话数量
        """
        with self._lock:
            count = len(self._sessions)
            self._sessions.clear()
            return count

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
        with self._lock:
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
            self._agents[aid] = config
            return config

    def get_stats(self) -> Dict:
        """
        获取统计信息
        
        Returns:
            包含会话数量、消息总数等统计信息
        """
        with self._lock:
            total_messages = sum(len(v) for v in self._sessions.values())
            return {
                "agent_count": len(self._agents),
                "session_count": len(self._sessions),
                "total_messages": total_messages,
                "max_history": MAX_HISTORY,
                "compress_threshold": COMPRESS_THRESHOLD,
            }
