# eiClaw

AI Agent Gateway - 基于 claw0 构建，适配 OpenAI/DeepSeek API，增加企业级功能。

## 特性

- 🤖 **Agent Core** - 智能体核心，支持工具调用循环
- 🛡️ **Resilience** - 三层重试洋葱，容错保护
- 🌐 **Gateway** - WebSocket 网关，多协议支持
- 💾 **Memory** - 混合搜索记忆系统
- ⏰ **Heartbeat & Cron** - 主动任务和定时任务
- 📬 **Delivery** - 消息可靠投递
- 📱 **Channels** - 多通道支持（CLI、飞书、Telegram）
- 🔧 **Tools** - 灵活的工具注册系统
- 🎯 **Skills** - 技能扩展系统

## 安装

```sh
cd eiClaw
pip install -r requirements.txt
cp .env.example .env
# 编辑 .env 填入你的 DEEPSEEK_API_KEY
```

## 快速开始

### 基本使用

```python
from eiClaw.agent.runner import AgentRunner
from eiClaw.config import Config

# 配置
config = Config.from_env()
config.workspace_dir = "workspace"

# 创建 Agent
agent = AgentRunner(workspace_dir=config.workspace_dir)
agent.start()

# 运行一轮对话
result = agent.run_turn("你好，请介绍一下自己")
print(result)

# 停止
agent.stop()
```

### REPL 交互模式

```sh
cd eiClaw
python examples/run.py
```

启动后可以在命令行与 Agent 交互，支持丰富的命令（见 REPL 命令章节）。

## 架构

```
eiClaw/
├── src/eiClaw/
│   ├── config.py           # 配置管理
│   ├── client.py           # OpenAI/DeepSeek 客户端
│   ├── agent/              # Agent 核心
│   │   ├── runner.py       # 主运行器（含 Resilience）
│   │   └── loop.py         # Agent 循环
│   ├── tools/              # 工具系统
│   │   ├── registry.py     # 工具注册表
│   │   ├── file_tools.py   # 文件操作工具
│   │   └── memory_tools.py # 记忆工具
│   ├── memory/             # 记忆系统
│   │   └── store.py        # 混合搜索记忆
│   ├── intelligence/        # 智能系统
│   │   ├── bootstrap.py    # 引导加载
│   │   ├── prompt.py       # 提示词构建
│   │   ├── skills.py       # 技能管理
│   │   └── soul.py         # 灵魂人格
│   ├── session/             # 会话管理
│   │   ├── store.py        # 会话存储
│   │   └── guard.py        # 上下文保护
│   ├── concurrency/        # 并发系统
│   │   ├── lane.py         # 命名车道
│   │   └── queue.py        # 命令队列
│   ├── heartbeat/          # 心跳任务
│   │   └── runner.py       # 心跳运行器
│   ├── cron/               # 定时任务
│   │   └── service.py      # Cron 服务
│   ├── gateway/            # WebSocket 网关
│   │   ├── server.py       # 网关服务器
│   │   ├── binding.py      # 绑定表
│   │   └── pool.py         # 智能体池
│   ├── delivery/           # 可靠投递
│   │   ├── queue.py        # 投递队列
│   │   ├── runner.py       # 投递运行器
│   │   └── chunks.py       # 消息分片
│   ├── resilience/         # 容错系统
│   │   ├── profile.py      # API 配置管理
│   │   ├── failover.py     # 故障分类
│   │   ├── resilience_runner.py  # 三层重试洋葱
│   │   └── simulate.py     # 故障模拟
│   └── channels/           # 通信通道
│       ├── base.py         # 通道基类
│       ├── cli.py          # CLI 通道
│       ├── feishu.py       # 飞书 Webhook
│       ├── feishu_ws.py    # 飞书 WebSocket
│       ├── telegram.py     # Telegram 通道
│       ├── delivery.py     # 投递包装通道
│       └── manager.py      # 通道管理器
├── workspace/              # 工作区模板
│   ├── IDENTITY.md         # 身份定义
│   ├── SOUL.md             # 灵魂人格
│   ├── AGENTS.md           # 智能体配置
│   ├── TOOLS.md            # 工具配置
│   ├── BOOTSTRAP.md        # 引导指令
│   ├── HEARTBEAT.md        # 心跳任务
│   ├── CRON.json           # 定时任务
│   ├── MEMORY.md           # 记忆配置
│   ├── USER.md             # 用户信息
│   └── memory/             # 记忆存储
│       └── daily/          # 每日记忆 JSONL
├── docs/                   # 详细文档
│   ├── 01-intro.md
│   ├── 02-resilience.md
│   ├── 03-gateway.md
│   ├── 04-memory.md
│   ├── 05-background.md
│   └── 06-feishu-ws.md
└── examples/               # 使用示例
    └── run.py              # 运行示例
```

## 核心模块

### Agent - 智能体核心

AgentRunner 是整个系统的核心，整合了所有模块：

```python
agent = AgentRunner(workspace_dir=config.workspace_dir)
agent.start()

# 核心方法
result = agent.run_turn("用户输入")  # 运行一轮对话
agent.heartbeat.status()            # 查看心跳状态
agent.cron_svc.list_jobs()          # 列出 Cron 任务
```

### Resilience - 三层重试洋葱

eiClaw 的核心创新，实现了企业级的容错能力：

1. **Layer 1: Auth Rotation** - 遍历多个 API 配置
2. **Layer 2: Overflow Recovery** - 上下文溢出时压缩消息
3. **Layer 3: Tool-Use Loop** - 标准工具调用循环

```python
# 配置多个 API Key（可选）
# .env 文件中添加:
DEEPSEEK_API_KEY=sk-xxx      # 主配置
DEEPSEEK_API_KEY_2=sk-yyy    # 备选配置
DEEPSEEK_API_KEY_3=sk-zzz   # 紧急配置
```

**故障处理机制：**

| 故障类型 | 冷却时间 | 处理方式 |
|---------|---------|---------|
| rate_limit | 120s | 冷却后重试 |
| auth | 300s | 切换配置 |
| billing | 300s | 切换配置 |
| timeout | 60s | 冷却后重试 |
| overflow | 0s | 压缩消息 |
| unknown | 120s | 冷却后重试 |

### Gateway - WebSocket 网关

提供 WebSocket 接口，支持多客户端连接和 JSON-RPC 2.0 协议：

```python
agent.start_gateway()  # 启动网关
# Gateway: ws://localhost:8765
```

**JSON-RPC 接口：**

```json
// 发送消息
{"jsonrpc": "2.0", "method": "send", "params": {"text": "Hello"}, "id": 1}

// 列出 Agent
{"jsonrpc": "2.0", "method": "agents.list", "params": {}, "id": 2}

// 添加路由绑定
{"jsonrpc": "2.0", "method": "bindings.set", "params": {"agent_id": "main", "tier": 5}, "id": 3}

// 获取状态
{"jsonrpc": "2.0", "method": "status", "params": {}, "id": 4}
```

**支持的方法：**
- `send` - 发送消息到 Agent
- `bindings.set` - 添加路由绑定
- `bindings.list` - 列出所有绑定
- `bindings.remove` - 移除绑定
- `agents.list` - 列出所有 Agent
- `agents.create` - 创建新 Agent
- `sessions.list` - 列出所有会话
- `sessions.clear` - 清除会话
- `status` - 获取服务器状态

### Memory - 混合搜索记忆

结合 TF-IDF 和向量相似度的混合搜索记忆系统：

**两层结构：**
- **Evergreen Memory（长期记忆）**：来自 `workspace/MEMORY.md`，永久保存的重要信息
- **Daily Memory（每日记忆）**：来自 `workspace/memory/daily/YYYY-MM-DD.jsonl`，按天存储的对话/事件记录

**搜索流程：**
1. 加载所有记忆 chunks
2. 并行执行 TF-IDF 和向量搜索
3. 合并结果（权重：向量 70%，关键词 30%）

```python
# 写入记忆
agent.memory_store.write_memory(
    content="重要信息",
    category="evergreen"  # 长期记忆
)

# 搜索记忆
results = agent.memory_store.hybrid_search("查询", top_k=3)
```

### Heartbeat & Cron - 后台任务

- **Heartbeat**: 读取 `HEARTBEAT.md`，定时执行主动任务
- **Cron**: 读取 `CRON.json`，按配置执行定时任务

```json
// CRON.json 示例
{
  "jobs": [
    {
      "id": "daily-report",
      "name": "每日报告",
      "enabled": true,
      "schedule": {
        "every_seconds": 3600
      },
      "payload": {
        "message": "生成每日报告 HEARTBEAT_OK"
      }
    }
  ]
}
```

### Channels - 多通道支持

- **CLI**: 命令行交互
- **Feishu WebSocket**: 飞书机器人 WebSocket 实时通信
- **Telegram**: Telegram 机器人

**飞书 WebSocket 配置：**
```bash
FEISHU_APP_ID=your_app_id
FEISHU_APP_SECRET=your_app_secret
FEISHU_VERIFICATION_TOKEN=your_token  # 可选
```

### Tools - 工具系统

灵活的插件式工具注册系统：

```python
from eiClaw.tools.registry import ToolRegistry, register_builtin_tools

# 创建注册表
registry = ToolRegistry()
registry.workdir = workspace_dir

# 注册内置工具
register_builtin_tools(registry)

# 获取工具 schema（供 LLM 使用）
tools = registry.get_schemas()

# 处理工具调用
result = registry.process_tool_call("tool_name", {"arg": "value"})
```

**内置工具：**
- 文件操作（read_file, write_to_file, list_files 等）
- 记忆工具（write_memory, search_memory 等）

### Skills - 技能扩展

从 `workspace/skills/` 目录自动发现和加载技能：

```python
# 列出技能
agent.skills_manager.discover()
skills_block = agent.skills_manager.format_prompt_block()
```

### Delivery - 可靠投递

消息可靠投递系统，确保消息不丢失：

```python
# 配置投递
config.enable_delivery = True
config.delivery_queue_dir = "workspace/delivery-queue"
```

- 所有发送的消息先进入投递队列
- 后台 DeliveryRunner 处理实际投递
- 失败时自动重试
- 失败消息保存到 failed/ 目录

### Concurrency - 并发系统

命名车道式命令队列，支持任务隔离：

```python
# 创建车道
lane_main = command_queue.get_or_create_lane("main", max_concurrency=1)
lane_heartbeat = command_queue.get_or_create_lane("heartbeat", max_concurrency=1)
```

## 工作区配置

### IDENTITY.md

定义 Agent 的身份和角色：

```markdown
# Identity

You are a helpful personal AI assistant.
```

### SOUL.md

定义 Agent 的灵魂和性格：

```markdown
# Soul

You are curious and always eager to learn.
```

### HEARTBEAT.md

配置主动后台任务：

```markdown
# Heartbeat Instructions

请检查工作区状态，返回 HEARTBEAT_OK。
```

### CRON.json

配置定时任务（见上文示例）

### AGENTS.md

配置多个 Agent（用于 Gateway）：

```markdown
# Agents Configuration

- id: main
  name: Main Agent
  model: deepseek-chat
  dm_scope: per-peer
```

### BOOTSTRAP.md

引导指令，加载顺序优先于其他配置。

## 配置

### 环境变量

```bash
# 必需
DEEPSEEK_API_KEY=sk-xxx

# 可选
DEEPSEEK_BASE_URL=https://api.deepseek.com
MODEL_ID=deepseek-chat
WORKSPACE_DIR=./workspace

# 多 API Key 配置（用于故障转移）
DEEPSEEK_API_KEY_2=sk-xxx
DEEPSEEK_API_KEY_3=sk-xxx

# 心跳配置
HEARTBEAT_INTERVAL=1800
HEARTBEAT_ACTIVE_START=9
HEARTBEAT_ACTIVE_END=22
MAX_TOOL_OUTPUT=50000

# 飞书配置
FEISHU_APP_ID=xxx
FEISHU_APP_SECRET=xxx
FEISHU_VERIFICATION_TOKEN=xxx

# Telegram 配置
TELEGRAM_BOT_TOKEN=xxx

# 投递配置
ENABLE_DELIVERY=true
DELIVERY_QUEUE_DIR=./workspace/delivery-queue
```

### REPL 命令

运行 `python examples/run.py` 后，可以使用以下命令：

**会话管理：**
- `/new [label]` - 创建新会话
- `/list` - 列出所有会话
- `/switch <label>` - 切换会话（支持前缀匹配）
- `/session` - 查看当前会话信息
- `/clear` - 清除当前会话
- `/save` - 手动保存会话
- `/context` - 查看上下文使用

**通道和网关：**
- `/channels` - 列出通道
- `/gateway` - 启动/停止网关
- `/agents` - 列出网关智能体
- `/bindings` - 列出绑定

**后台任务：**
- `/heartbeat` - 查看心跳状态
- `/cron` - 列出 Cron 任务
- `/queue` - 查看命令队列状态

**智能系统：**
- `/skills` - 列出技能
- `/bootstrap` - 查看引导文件
- `/reload` - 重新加载

**记忆系统：**
- `/memory` - 查看记忆统计

**调试和测试：**
- `/profiles` - 查看 API 配置状态
- `/simulate <reason>` - 模拟故障（测试用）
- `/stats` - 查看弹性统计

**其他：**
- `/delivery` - 查看投递状态
- `/help` - 显示帮助

### 模拟故障测试

```bash
/simulate rate_limit    # 模拟速率限制
/simulate auth          # 模拟认证错误
/simulate timeout       # 模拟超时
/simulate billing       # 模拟计费错误
/simulate overflow      # 模拟上下文溢出
/simulate unknown       # 模拟未知错误
```

## 依赖

```
openai
anthropic
python-dotenv
websockets
aiofiles
tiktoken
```

## 目录

更多详细信息，请参阅 `docs/` 目录：

- [01-intro.md](docs/01-intro.md) - 介绍
- [02-resilience.md](docs/02-resilience.md) - 弹性系统详解
- [03-gateway.md](docs/03-gateway.md) - 网关详解
- [04-memory.md](docs/04-memory.md) - 记忆系统详解
- [05-background.md](docs/05-background.md) - 后台任务
- [06-feishu-ws.md](docs/06-feishu-ws.md) - 飞书 WebSocket

## 许可证

MIT