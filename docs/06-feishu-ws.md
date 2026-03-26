# 飞书长连接 WebSocket 通道

## 概述

`FeishuWebSocketChannel` 是飞书/ Lark 的长连接 WebSocket 通道实现。相比 Webhook 模式，它不需要公网域名，可以本地运行。

## 与 Webhook 模式对比

| 特性 | Webhook 模式 | WebSocket 长连接模式 |
|------|-------------|---------------------|
| 连接方式 | 被动接收 | 主动建立 |
| 需要公网 | 是 | 否 |
| 实现复杂度 | 简单 | 较复杂 |
| 代码位置 | `feishu.py` | `feishu_ws.py` |

## 配置步骤

### 步骤 1: 创建飞书应用

1. 打开 [飞书开放平台](https://open.feishu.cn/)
2. 创建企业自建应用
3. 获取 **App ID** 和 **App Secret**

### 步骤 2: 配置应用权限

在飞书开放平台后台，需要开启以下权限：

- `im:message:send_as_bot` - 发送消息
- `im:message:receive` - 接收消息（事件回调）

### 步骤 3: 配置 .env 文件

```bash
# 飞书 WebSocket 长连接配置
FEISHU_WS_APP_ID=cli_xxxxxxxxxxxxxx
FEISHU_WS_APP_SECRET=xxxxxxxxxxxxxxxxxxxx
FEISHU_WS_VERIFICATION_TOKEN=xxxxxxxx
```

### 步骤 4: 在代码中使用

```python
from eiClaw.channels import (
    ChannelManager,
    FeishuWebSocketChannel,
    ChannelAccount,
)

# 创建通道账户
account = ChannelAccount(
    account_id="my-feishu-ws",
    config={
        "app_id": "cli_xxx",
        "app_secret": "xxx",
        "verification_token": "xxx",
    }
)

# 创建通道管理器并注册
channel_manager = ChannelManager()
channel_manager.register("feishu_ws", FeishuWebSocketChannel(account))

# 启动通道
channel_manager.start()

# 接收消息
while True:
    msg = channel_manager.receive("feishu_ws")
    if msg:
        print(f"收到消息: {msg.text}")
```

## 配置参数

| 参数 | 必需 | 说明 |
|------|------|------|
| `app_id` | ✅ | 飞书应用 App ID |
| `app_secret` | ✅ | 飞书应用 App Secret |
| `verification_token` | ✅ | 验证 Token |
| `is_lark` | ❌ | 是否使用 Lark（默认 False）|
| `reconnect_delay` | ❌ | 重连延迟秒数（默认 5）|
| `max_reconnect` | ❌ | 最大重连次数（默认 10）|

## API 文档

- [飞书长连接 WebSocket API](https://open.feishu.cn/document/ukTMukTMukTM/uADOwUjLwgDM14CM4ATN)
- [获取 App Access Token](https://open.feishu.cn/document/ukTMukTMukTM/uUDN04SN0QjL1QDN/auth-v3/auth/app_access_token_internal)
- [发送消息 API](https://open.feishu.cn/document/ukTMukTMukTM/uUDN04SN0QjL1QDN/im-v1/message-content-description/create_json)
