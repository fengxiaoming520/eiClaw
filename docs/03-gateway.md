# Gateway - WebSocket 网关

Gateway 提供 WebSocket 接口，支持多客户端同时连接和与 Agent 通信。

## 架构

```
GatewayServer
├── BindingTable - 消息路由绑定
├── AgentPool - 智能体池
└── WebSocket Server - ws://localhost:8765
```

## 绑定表 (BindingTable)

 BindingTable 决定消息如何路由到正确的 Agent：

```python
# 添加绑定
binding = Binding(
    agent_id="default",
    tier=5,
    match_key="default",
    match_value="*",
    priority=0,
)
bindings.add(binding)
```

### 匹配规则

- `match_key`: 匹配键（如 "user_id", "channel"）
- `match_value`: 匹配值（如 "*", "specific_id"）
- `tier`: 优先级层（数值越小越高）
- `priority`: 同层优先级

## 智能体池 (AgentPool)

管理多个 Agent 实例：

```python
# 注册 Agent
agent_pool.register(AgentConfig(
    id="default",
    name="Default Agent",
    model="deepseek-chat",
    dm_scope="per-peer",  # 或 "broadcast"
))
```

### dm_scope 选项

- `per-peer`: 每对连接单独对话
- `broadcast`: 广播模式

## 使用方法

```python
# 启动网关
agent.start_gateway()
# Gateway: ws://localhost:8765

# 停止网关
agent.stop_gateway()
```

## REPL 命令

```
/gateway      # 启动/停止网关
/agents       # 列出网关智能体
/bindings     # 列出绑定规则
```
