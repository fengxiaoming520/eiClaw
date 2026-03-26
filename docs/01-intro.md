# eiClaw 介绍

eiClaw 是基于 claw0 构建的 AI Agent Gateway，专门适配 OpenAI/DeepSeek API，并增加了多项企业级功能。

## 与 claw0 的区别

| 功能 | claw0 | eiClaw |
|------|-------|----------|
| API 支持 | Anthropic | OpenAI/DeepSeek |
| Gateway | ❌ | ✅ WebSocket |
| Resilience | ❌ | ✅ 三层重试 |
| Delivery | ❌ | ✅ 可靠投递 |
| Channels | CLI | CLI + 飞书 + Telegram |

## 核心特性

### 1. 三层重试洋葱 (Resilience)

这是 eiClaw 的核心创新，实现了企业级的容错能力：

1. **Layer 1: Auth Rotation** - 遍历多个 API 配置
2. **Layer 2: Overflow Recovery** - 上下文溢出时压缩消息
3. **Layer 3: Tool-Use Loop** - 标准工具调用循环

### 2. WebSocket 网关 (Gateway)

提供 WebSocket 接口，支持多客户端同时连接和通信。

### 3. 消息可靠投递 (Delivery)

确保消息一定能送达目标客户端，支持离线消息和重试。

### 4. 多通道支持 (Channels)

支持多种通信渠道：
- CLI - 命令行
- 飞书 - 企业微信/飞书机器人
- Telegram - Telegram 机器人
