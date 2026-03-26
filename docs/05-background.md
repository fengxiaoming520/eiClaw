# Heartbeat & Cron - 后台任务

eiClaw 支持两种后台任务：Heartbeat（主动任务）和 Cron（定时任务）。

## Heartbeat - 主动任务

Heartbeat 定期检查并执行主动任务，类似生物的"心跳"。

### 配置

在 `workspace/HEARTBEAT.md` 中定义任务：

```markdown
# Heartbeat Instructions

请检查工作区状态，返回 HEARTBEAT_OK。

你是一个后台心跳任务。请执行以下操作：
1. 检查 workspace 目录下最近修改的文件
2. 列出当天的重要活动摘要
3. 返回 HEARTBEAT_OK 表示执行成功
```

### 执行条件

1. HEARTBEAT.md 文件存在且非空
2. 距离上次执行超过指定间隔（默认 30 分钟）
3. 当前时间在活跃时间范围内（默认 9:00-22:00）
4. heartbeat 车道空闲（非阻塞）

### 配置选项

```python
# 在 .env 中配置
HEARTBEAT_INTERVAL=1800      # 间隔秒数
HEARTBEAT_ACTIVE_START=9     # 活跃开始时间
HEARTBEAT_ACTIVE_END=22      # 活跃结束时间
```

## Cron - 定时任务

Cron 从 JSON 配置文件读取定时任务，类似 Unix crontab。

### 配置

在 `workspace/CRON.json` 中定义任务：

```json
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

### 字段说明

| 字段 | 说明 |
|------|------|
| id | 唯一标识 |
| name | 显示名称 |
| enabled | 是否启用 |
| schedule.every_seconds | 执行间隔（秒）|
| payload.message | 任务内容 |

## 使用方法

由 AgentRunner 自动管理，无需手动启动：

```python
agent = AgentRunner()
agent.start()  # 自动启动 heartbeat 和 cron

# 查看状态
agent.heartbeat.status()
agent.cron_svc.list_jobs()

# 获取输出
agent.heartbeat.drain_output()
agent.cron_svc.drain_output()
```
