import json
import time
from typing import Any

from .base import Channel, ChannelAccount, InboundMessage

# Try to import httpx
try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False


class FeishuChannel(Channel):
    """飞书/ Lark 开放平台通道"""
    
    name = "feishu"
    
    def __init__(self, account: ChannelAccount) -> None:
        if not HAS_HTTPX:
            raise RuntimeError("FeishuChannel requires httpx: pip install httpx")
        
        self.account_id = account.account_id  # 账户信息

        self.app_id = account.config.get("app_id", "")  # 应用凭证
        self.app_secret = account.config.get("app_secret", "")

        self._encrypt_key = account.config.get("encrypt_key", "")  # 加密密钥 (可选，用于验证请求)

        self._bot_open_id = account.config.get("bot_open_id", "")  # 机器人 open_id (用于群聊 @检测)

        is_lark = account.config.get("is_lark", False)
        
        # API base URL
        self.api_base = (
            "https://open.larksuite.com/open-apis" if is_lark
            else "https://open.feishu.cn/open-apis"
        )
        
        self._tenant_token: str = ""  # Tenant Access Token (企业级应用凭证)
        self._token_expires_at: float = 0.0

        self._http = httpx.Client(timeout=15.0)
    
    def _refresh_token(self) -> str:
        """Refresh the tenant access token."""
        if self._tenant_token and time.time() < self._token_expires_at:
            return self._tenant_token
        
        try:
            resp = self._http.post(
                f"{self.api_base}/auth/v3/tenant_access_token/internal",
                json={"app_id": self.app_id, "app_secret": self.app_secret},
            )
            data = resp.json()

            # 检查响应码
            if data.get("code") != 0:
                return ""
            
            # 解析 Token
            self._tenant_token = data.get("tenant_access_token", "")
            expire = data.get("expire", 7200)  # 默认 2 小时

            # 设置过期时间，提前 5 分钟刷新
            self._token_expires_at = time.time() + expire - 300  # 5 min buffer
            return self._tenant_token
        except Exception:
            return ""
    
    def _bot_mentioned(self, event: dict) -> bool:
        """检查机器人是否在群聊中被 @提及"""
        # 获取消息中的提及列表
        for m in event.get("message", {}).get("mentions", []):
            # 提及的 ID 信息
            mid = m.get("id", {})

            # 格式 1: open_id 字典
            if isinstance(mid, dict) and mid.get("open_id") == self._bot_open_id:
                return True
            # 格式 2: user_id 字符串
            if isinstance(mid, str) and mid == self._bot_open_id:
                return True
            # 格式 3: key 字段# 格式 3: key 字段
            if m.get("key") == self._bot_open_id:
                return True
        return False
    
    def _parse_content(self, message: dict) -> tuple[str, list]:
        """Parse feishu message content based on type.
        Args:
            message: 飞书消息对象
        
        Returns:
            (text, media) 元组:
            - text: 解析后的文本内容
            - media: 媒体文件列表
        
        支持的消息类型:
        - text: 纯文本消息
        - post: 富文本消息 (包含标题和段落)
        - image: 图片消息
        """
        msg_type = message.get("msg_type", "text")
        raw = message.get("content", "{}")
        
        try:
            content = json.loads(raw) if isinstance(raw, str) else raw
        except json.JSONDecodeError:
            return "", []
        
        media: list[dict] = []
        
        if msg_type == "text":
            return content.get("text", ""), media
        
        if msg_type == "post":
            texts: list[str] = []
            for lc in content.values():
                if not isinstance(lc, dict):
                    continue

                title = lc.get("title", "")
                if title:
                    texts.append(title)

                for para in lc.get("content", []):
                    for node in para:
                        tag = node.get("tag")

                        if tag == "text":
                            texts.append(node.get("text", ""))

                        elif tag == "a":
                            texts.append(node.get("text", "") + " " + node.get("href", ""))
            return "\n".join(texts), media
        
        if msg_type == "image":
            key = content.get("image_key", "")
            if key:
                media.append({"type": "image", "key": key})
            return "[image]", media
        
        return "", media
    
    def parse_event(self, payload: dict, token: str = "") -> InboundMessage | None:
        """解析飞书事件回调。
        
        这是 Webhook 的核心方法，将飞书发送的 JSON 事件
        转换为统一的 InboundMessage 格式。
        
        Args:
            payload: 飞书发送的事件载荷 (JSON)
            token: 验证 token (可选，如果设置了 encrypt_key)
        
        Returns:
            InboundMessage 或 None:
            - 返回 None 表示忽略此事件 (如验证失败、challenge 等)
            - 返回 InboundMessage 表示有效的消息
        
        事件处理流程:
        1. 验证 token (如果设置了 encrypt_key)
        2. 检查是否为 verification challenge
        3. 解析消息内容
        4. 群聊中检查是否 @了机器人
        5. 转换为 InboundMessage
        """
        # ========== Token 验证 ==========
        if self._encrypt_key and token and token != self._encrypt_key:
            return None
        
        # ========== Verification Challenge ==========
        # 飞书配置 Webhook 时会发送 challenge 进行验证
        if "challenge" in payload:
            return None
        
        # ========== 提取事件信息 ==========
        event = payload.get("event", {})
        message = event.get("message", {})
        
        # 发送者信息
        sender = event.get("sender", {}).get("sender_id", {})
        user_id = sender.get("open_id", sender.get("user_id", ""))
        
        # 会话信息
        chat_id = message.get("chat_id", "")
        chat_type = message.get("chat_type", "")
        is_group = chat_type == "group"
        
        # ========== 群聊 @检测 ==========
        # 群聊中只有 @机器人才需要响应
        if is_group and self._bot_open_id and not self._bot_mentioned(event):
            return None
        
        # ========== 解析消息内容 ==========
        text, media = self._parse_content(message)
        
        # 空消息忽略
        if not text:
            return None
        
        # ========== 转换为 InboundMessage ==========
        return InboundMessage(
            text=text,
            sender_id=user_id,
            channel="feishu",
            account_id=self.account_id,
            # 私聊: peer_id = 用户 ID
            # 群聊: peer_id = 群 ID
            peer_id=user_id if chat_type == "p2p" else chat_id,
            media=media,
            is_group=is_group,
            raw=payload,  # 保留原始数据
        )
    
    def receive(self) -> InboundMessage | None:
        """接收消息。
        
        飞书使用 Webhook 模式，不使用主动拉取。
        此方法返回 None，消息通过 parse_event() 处理。
        
        Returns:
            None (使用 parse_event 代替)
        """
        return None
    
    def send(self, to: str, text: str, **kwargs: Any) -> bool:
        """发送消息到飞书。
        
        调用飞书 IM API 发送消息。
        
        Args:
            to: 接收者 ID
                - 私聊: user open_id
                - 群聊: chat_id
            text: 消息文本
            **kwargs: 其他参数 (未使用)
        
        Returns:
            True 发送成功，False 发送失败
        
        API 调用:
        POST /im/v1/messages
        Headers: Authorization: Bearer {token}
        Body: {
            "receive_id": "xxx",
            "msg_type": "text",
            "content": "{\"text\": \"xxx\"}"
        }
        """
        # 刷新 Token
        token = self._refresh_token()
        if not token:
            return False
        
        try:
            # 调用发送消息 API
            resp = self._http.post(
                f"{self.api_base}/im/v1/messages",
                params={"receive_id_type": "chat_id"},
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "receive_id": to,
                    "msg_type": "text",
                    "content": json.dumps({"text": text})
                },
            )
            data = resp.json()
            
            # 飞书 API 返回 code=0 表示成功
            return data.get("code", -1) == 0
        except Exception:
            return False
    
    def close(self) -> None:
        """关闭通道，释放资源。
        
        关闭 HTTP 客户端连接。
        """
        self._http.close()

