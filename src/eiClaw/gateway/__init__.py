"""
Gateway - 消息路由与多 Agent 管理模块

本模块提供 Gateway 核心功能:

1. BindingTable (binding.py)
   - 5层路由匹配机制
   - 支持 peer_id, guild_id, account_id, channel, default 等匹配
   - 按优先级和层级排序匹配

2. AgentPool (pool.py)
   - 多 Agent 配置管理
   - 会话管理 (按 session_key 隔离)
   - 支持动态创建和更新 Agent

3. GatewayServer (server.py)
   - WebSocket 服务器
   - JSON-RPC 2.0 接口
   - 支持实时消息推送

快速开始:
    from .gateway import BindingTable, AgentPool, GatewayServer, Binding, AgentConfig
    
    # 创建组件
    bindings = BindingTable()
    pool = AgentPool()
    
    # 注册 Agent
    pool.register(AgentConfig(
        id="luna",
        name="Luna",
        personality="friendly"
    ))
    
    # 添加路由规则
    bindings.add(Binding(
        agent_id="luna",
        tier=5,
        match_key="default",
        match_value="*"
    ))
    
    # 启动 Gateway
    gateway = GatewayServer(pool, bindings)
    await gateway.start()
"""

from .binding import Binding, BindingTable
from .pool import AgentConfig, AgentPool
from .server import GatewayServer, GatewayConfig

__all__ = [
    "Binding",
    "BindingTable",
    "AgentConfig", 
    "AgentPool",
    "GatewayConfig",
    "GatewayServer",
]
