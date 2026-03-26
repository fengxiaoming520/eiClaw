"""
BindingTable - 5层路由匹配机制

路由层级说明 (从具体到通用):
  Tier 1: peer_id    -- 将特定用户路由到指定 Agent
  Tier 2: guild_id   -- 群组/服务器级别
  Tier 3: account_id -- 机器人账户级别
  Tier 4: channel    -- 整个通道 (如所有 Telegram 消息)
  Tier 5: default    -- 默认兜底

工作原理:
  1. 消息进入 Gateway 时，携带 channel, account_id, guild_id, peer_id 等信息
  2. BindingTable.resolve() 从 Tier 1 开始依次匹配
  3. 第一个匹配的 Binding 生效，确定目标 Agent
  4. 若无匹配，使用 default agent

示例:
  # Tier 4: 所有 Telegram 消息路由到 sage agent
  Binding(agent_id="sage", tier=4, match_key="channel", match_value="telegram")
  
  # Tier 1: 特定管理员用户路由到 admin agent (优先级更高)
  Binding(agent_id="admin", tier=1, match_key="peer_id", match_value="telegram:12345", priority=10)
  
  # Tier 5: 默认路由到 main agent
  Binding(agent_id="main", tier=5, match_key="default", match_value="*")
"""

import re
from dataclasses import dataclass
from typing import Optional


# =============================================================================
# Agent ID 验证和规范化
# =============================================================================

# 合法的 Agent ID: 小写字母、数字、下划线、横线，64字符以内
VALID_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
# 非法字符替换为横线
INVALID_CHARS_RE = re.compile(r"[^a-z0-9_-]+")
# 默认 Agent ID
DEFAULT_AGENT_ID = "main"


def normalize_agent_id(value: str) -> str:
    """
    规范化 Agent ID 为合法格式
    
    规则:
    - 去除首尾空格
    - 转为小写
    - 非法字符替换为横线
    - 长度限制在64字符以内
    - 空值使用默认 ID
    
    Args:
        value: 原始 Agent ID
        
    Returns:
        规范化后的 Agent ID
    """
    trimmed = value.strip()
    if not trimmed:
        return DEFAULT_AGENT_ID
    if VALID_ID_RE.match(trimmed):
        return trimmed.lower()
    cleaned = INVALID_CHARS_RE.sub("-", trimmed.lower()).strip("-")[:64]
    return cleaned or DEFAULT_AGENT_ID


# =============================================================================
# Binding - 路由绑定
# =============================================================================

@dataclass
class Binding:
    """
    路由绑定规则
    
    将消息匹配条件映射到特定 Agent。层级越低(tier越小)越优先匹配。
    
    属性:
        agent_id: 目标 Agent 的 ID
        tier: 匹配层级 (1-5)
        match_key: 匹配键名
        match_value: 匹配值
        priority: 同层级内的优先级，数值越高越优先
    """
    agent_id: str
    tier: int  # 1-5, 越小越优先
    match_key: str  # "peer_id" | "guild_id" | "account_id" | "channel" | "default"
    match_value: str  # 如 "telegram:12345", "discord", "*"
    priority: int = 0  # 同层级内优先级

    def display(self) -> str:
        """返回人类可读的描述字符串"""
        names = {1: "peer", 2: "guild", 3: "account", 4: "channel", 5: "default"}
        label = names.get(self.tier, f"tier-{self.tier}")
        return f"[{label}] {self.match_key}={self.match_value} -> agent:{self.agent_id} (pri={self.priority})"


# =============================================================================
# BindingTable - 路由表
# =============================================================================

class BindingTable:
    """
    5层路由匹配表
    
    负责存储和管理所有路由规则，按 tier 和 priority 排序后进行匹配。
    """

    def __init__(self) -> None:
        """初始化空路由表"""
        self._bindings: list[Binding] = []

    def add(self, binding: Binding) -> None:
        """
        添加路由绑定
        
        添加后会自动按 (tier升序, priority降序) 排序，确保匹配顺序正确。
        
        Args:
            binding: 要添加的绑定规则
        """
        self._bindings.append(binding)
        # 按层级升序、优先级降序排序
        self._bindings.sort(key=lambda b: (b.tier, -b.priority))

    def remove(self, agent_id: str, match_key: str, match_value: str) -> bool:
        """
        移除路由绑定
        
        Args:
            agent_id: Agent ID
            match_key: 匹配键名
            match_value: 匹配值
            
        Returns:
            是否成功移除
        """
        before = len(self._bindings)
        self._bindings = [
            b for b in self._bindings
            if not (b.agent_id == agent_id and b.match_key == match_key
                    and b.match_value == match_value)
        ]
        return len(self._bindings) < before

    def list_all(self) -> list[Binding]:
        """获取所有路由绑定"""
        return list(self._bindings)

    def resolve(
        self,
        channel: str = "",
        account_id: str = "",
        guild_id: str = "",
        peer_id: str = "",
    ) -> tuple[Optional[str], Optional[Binding]]:
        """
        解析路由 - 匹配优先级从高到低
        
        按顺序检查每一层绑定，返回第一个匹配的结果。
        
        匹配逻辑:
        - Tier 1 (peer_id): 支持 "channel:peer_id" 或纯 "peer_id" 格式
        - Tier 2 (guild_id): 精确匹配 guild_id
        - Tier 3 (account_id): 精确匹配 account_id
        - Tier 4 (channel): 精确匹配 channel
        - Tier 5 (default): 匹配默认规则
        
        Args:
            channel: 消息来源通道 (如 "telegram", "feishu")
            account_id: 机器人账户 ID
            guild_id: 群组/服务器 ID
            peer_id: 用户/对话 ID
            
        Returns:
            元组 (agent_id, matched_binding)，无匹配时返回 (None, None)
        """
        for b in self._bindings:
            # Tier 1: peer_id 匹配
            if b.tier == 1 and b.match_key == "peer_id":
                # 支持两种格式: "channel:peer_id" 或纯 "peer_id"
                if ":" in b.match_value:
                    if b.match_value == f"{channel}:{peer_id}":
                        return b.agent_id, b
                elif b.match_value == peer_id:
                    return b.agent_id, b
            
            # Tier 2: guild_id 匹配
            elif b.tier == 2 and b.match_key == "guild_id" and b.match_value == guild_id:
                return b.agent_id, b
            
            # Tier 3: account_id 匹配
            elif b.tier == 3 and b.match_key == "account_id" and b.match_value == account_id:
                return b.agent_id, b
            
            # Tier 4: channel 匹配
            elif b.tier == 4 and b.match_key == "channel" and b.match_value == channel:
                return b.agent_id, b
            
            # Tier 5: default 兜底
            elif b.tier == 5 and b.match_key == "default":
                return b.agent_id, b
        
        return None, None


# =============================================================================
# Session Key 构建
# =============================================================================

# Session 隔离粒度选项:
#   main                      -> agent:{id}:main
#   per-peer                  -> agent:{id}:direct:{peer}
#   per-channel-peer          -> agent:{id}:{ch}:direct:{peer}
#   per-account-channel-peer  -> agent:{id}:{ch}:{acc}:direct:{peer}

def build_session_key(
    agent_id: str,
    channel: str = "",
    account_id: str = "",
    peer_id: str = "",
    dm_scope: str = "per-peer",
) -> str:
    """
    根据隔离粒度构建会话键
    
    会话键用于区分不同用户的对话历史，实现上下文隔离。
    
    Args:
        agent_id: Agent ID
        channel: 通道类型
        account_id: 账户 ID
        peer_id: 用户/对话 ID
        dm_scope: 隔离粒度
        
    Returns:
        格式化的会话键字符串
    """
    aid = normalize_agent_id(agent_id)
    ch = (channel or "unknown").strip().lower()
    acc = (account_id or "default").strip().lower()
    pid = (peer_id or "").strip().lower()

    # 按粒度构建不同的会话键格式
    if dm_scope == "per-account-channel-peer" and pid:
        return f"agent:{aid}:{ch}:{acc}:direct:{pid}"
    if dm_scope == "per-channel-peer" and pid:
        return f"agent:{aid}:{ch}:direct:{pid}"
    if dm_scope == "per-peer" and pid:
        return f"agent:{aid}:direct:{pid}"
    
    # 单一共享会话
    return f"agent:{aid}:main"
