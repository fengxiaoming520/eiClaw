# Resilience - 三层重试洋葱

Resilience 是 eiClaw 的核心创新，实现了企业级的容错能力。

## 架构

```
ResilienceRunner
├── Layer 1: Auth Rotation - 遍历多个 API 配置
├── Layer 2: Overflow Recovery - 上下文溢出时压缩消息
└── Layer 3: Tool-Use Loop - 标准工具调用循环
```

## 工作原理

### Layer 1: Auth Rotation

管理多个 API 配置，支持轮换和故障转移：

```python
# 可以配置多个 API Key
DEEPSEEK_API_KEY=sk-xxx      # 主配置
DEEPSEEK_API_KEY_2=sk-yyy    # 备选配置
DEEPSEEK_API_KEY_3=sk-zzz    # 紧急配置
```

当一个配置失败时，会自动切换到下一个配置。

### Layer 2: Overflow Recovery

当上下文溢出时，自动压缩消息历史：

1. **Stage 1**: 截断过大的工具输出
2. **Stage 2**: 使用 LLM 摘要压缩旧消息

### Layer 3: Tool-Use Loop

标准工具调用循环，处理多轮工具调用。

## 故障分类

| 类型 | 冷却时间 | 处理方式 |
|------|---------|---------|
| rate_limit | 120s | 冷却后重试 |
| auth | 300s | 切换配置 |
| billing | 300s | 切换配置 |
| timeout | 60s | 冷却后重试 |
| overflow | 0s | 压缩消息 |
| unknown | 120s | 冷却后重试 |

## 使用方法

ResilienceRunner 由 AgentRunner 自动管理，无需手动配置：

```python
agent = AgentRunner()
result = agent.run_turn("你好")
# 内部自动处理重试、切换配置、压缩消息等
```

## 调试命令

在 REPL 中可以使用以下命令：

```
/profiles   # 查看 API 配置状态
/stats      # 查看弹性统计
/simulate   # 模拟故障（测试用）
```
