# -*- coding: utf-8 -*-
"""飞书/ Lark 长连接 WebSocket 通道实现"""

import json
import queue
import threading
import time
from typing import Any, Optional

from .base import Channel, ChannelAccount, InboundMessage

try:
    import httpx
    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False

try:
    import lark_oapi as lark
    from lark_oapi import LogLevel
    HAS_LARK_OAPI = True
except ImportError:
    HAS_LARK_OAPI = False


class FeishuWebSocketChannel(Channel):
    """飞书/ Lark 长连接 WebSocket 通道
    
    使用飞书企业自建应用的长连接 WebSocket API 实现消息收发。
    相比 Webhook 模式，不需要公网域名，可以本地运行。
    
    API 文档: https://open.feishu.cn/document/ukTMukTMukTM/uADOwUjLwgDM14CM4ATN
    """
    
    name = "feishu_ws"
    
    def __init__(self, account: ChannelAccount) -> None:
        """初始化飞书 WebSocket 通道
        
        Args:
            account: 通道账户配置
            
        Required config:
            - app_id: 飞书应用 App ID
            - app_secret: 飞书应用 App Secret
            - verification_token: 验证 Token
            
        Optional config:
            - is_lark: 是否使用飞书（Lark），默认 False
            - reconnect_delay: 重连延迟（秒），默认 5
            - max_reconnect: 最大重连次数，默认 10
        """
        if not HAS_HTTPX:
            raise RuntimeError("FeishuWebSocketChannel requires httpx: pip install httpx")
        if not HAS_LARK_OAPI:
            raise RuntimeError("FeishuWebSocketChannel requires lark-oapi: pip install lark-oapi")
        
        self.account_id = account.account_id
        
        # 必需配置
        self.app_id = account.config.get("app_id", "")
        self.app_secret = account.config.get("app_secret", "")
        self.verification_token = account.config.get("verification_token", "")
        
        # 可选配置
        self.is_lark = account.config.get("is_lark", False)
        self.reconnect_delay = account.config.get("reconnect_delay", 5)
        self.max_reconnect = account.config.get("max_reconnect", 10)
        
        # API base URL
        self.api_base = (
            "https://open.larksuite.com/open-apis" if self.is_lark
            else "https://open.feishu.cn/open-apis"
        )
        
        # 内部状态
        self._running = False  # 运行状态
        self._message_queue: queue.Queue = queue.Queue()
        self._http = httpx.Client(timeout=30.0)
        
        # Token 管理
        self._app_access_token: str = ""
        self._token_expires_at: float = 0.0
        
        # 线程
        self._thread: Optional[threading.Thread] = None
        self._ws_client = None
    
    def _refresh_app_token(self) -> str:
        """获取 App Access Token
        
        Returns:
            Token 字符串，失败返回空字符串
        """
        # 检查现有 Token 是否有效
        if self._app_access_token and time.time() < self._token_expires_at:
            return self._app_access_token
        
        try:
            # print(f"[DEBUG] Getting app token from {self.api_base}/auth/v3/app_access_token/internal")
            resp = self._http.post(
                f"{self.api_base}/auth/v3/app_access_token/internal",
                json={
                    "app_id": self.app_id,
                    "app_secret": self.app_secret,
                },
            )
            # print(f"[DEBUG] Token response status: {resp.status_code}")
            # print(f"[DEBUG] Token response text: {resp.text[:500]}")
            
            if resp.status_code != 200:
                print(f"[feishu_ws] Token HTTP error: status={resp.status_code}, text={resp.text[:200]}")
                return ""
            
            data = resp.json()
            
            if data.get("code") != 0:
                print(f"[feishu_ws] Failed to get app token: {data.get('msg')}")
                return ""
            
            self._app_access_token = data.get("app_access_token", "")
            expire = data.get("expire", 7200)
            # 提前 5 分钟刷新
            self._token_expires_at = time.time() + expire - 300
            
            # print(f"[DEBUG] Got app token: {self._app_access_token[:20]}...")
            return self._app_access_token
        except Exception as e:
            print(f"[feishu_ws] Error getting app token: {e}")
            import traceback
            traceback.print_exc()
            return ""
    
    def _handle_message_event(self, data: lark.im.v1.P2ImMessageReceiveV1) -> None:
        """处理消息事件
        
        Args:
            data: 消息事件数据
        """
        try:
            event = data.event
            message = event.message
            
            # 获取发送者
            sender = event.sender
            user_id = sender.sender_id.open_id or sender.sender_id.user_id or ""
            
            # 获取会话信息
            chat_id = message.chat_id
            chat_type = message.chat_type
            is_group = chat_type == "group"
            
            # 解析消息内容
            msg_type = message.message_type
            content_raw = message.content
            
            try:
                content = json.loads(content_raw) if isinstance(content_raw, str) else content_raw
            except Exception as e:
                print(f"[feishu_ws] Error parsing content: {e}")
                content = {}
            
            text = ""
            if msg_type == "text":
                text = content.get("text", "")
            elif msg_type == "post":
                # 解析富文本消息
                text = self._parse_post_content(content)
            
            print(f"[feishu_ws] Received message: {text} from {user_id} in {chat_id}")
            
            if not text:
                print("[feishu_ws] Empty message, skipping")
                return
            
            # 群聊中检查是否 @了机器人
            if is_group:
                mentions = message.mentions
                if mentions:
                    # 检查是否 @了机器人
                    bot_mentioned = False
                    for m in mentions:
                        if m.id.type == "app":
                            bot_mentioned = True
                            break
                    if not bot_mentioned:
                        print("[feishu_ws] Bot not mentioned in group chat, skipping")
                        return
            
            msg = InboundMessage(
                text=text,
                sender_id=user_id,
                channel=self.name,
                account_id=self.account_id,
                peer_id=user_id if chat_type == "p2p" else chat_id,
                is_group=is_group,
                raw=data,
            )
            print(f"[feishu_ws] Putting message into queue: {text[:20]}...")
            self._message_queue.put(msg)
            print(f"[feishu_ws] Message queued successfully")
        except Exception as e:
            print(f"[feishu_ws] Error handling message event: {e}")
            import traceback
            traceback.print_exc()
    
    def _handle_message_read_event(self, data: lark.im.v1.P2ImMessageMessageReadV1) -> None:
        """处理消息已读事件
        
        Args:
            data: 消息已读事件数据
        """
        try:
            event = data.event
            message_ids = event.message_id_list
            reader = event.reader
            user_id = reader.reader_id.open_id or reader.reader_id.user_id or ""
            print(f"[feishu_ws] Message read by {user_id}: {message_ids}")
        except Exception as e:
            print(f"[feishu_ws] Error handling message read event: {e}")
    
    def _parse_post_content(self, content: dict) -> str:
        """解析富文本消息内容
        
        Args:
            content: 消息内容
            
        Returns:
            解析后的文本
        """
        texts = []
        for lang, block in content.items():
            if not isinstance(block, dict):
                continue
            title = block.get("title", "")
            if title:
                texts.append(title)
            for para in block.get("content", []):
                for node in para:
                    tag = node.get("tag")
                    if tag == "text":
                        texts.append(node.get("text", ""))
                    elif tag == "a":
                        texts.append(node.get("text", ""))
        return "\n".join(texts)
    
    def _run_ws_client(self) -> None:
        """运行 WebSocket 客户端"""
        try:
            # 创建事件处理器 - 添加消息已读事件处理
            event_handler = lark.EventDispatcherHandler.builder("", "")\
                .register_p2_im_message_receive_v1(self._handle_message_event)\
                .register_p2_im_message_message_read_v1(self._handle_message_read_event)\
                .build()
            
            # 创建 WebSocket 客户端 - 关闭 DEBUG 日志
            self._ws_client = lark.ws.Client(
                self.app_id,
                self.app_secret,
                event_handler=event_handler,
                log_level=LogLevel.ERROR  # 只输出错误日志
            )
            
            print("[feishu_ws] Starting WebSocket client...")
            # 启动客户端
            self._ws_client.start()
        except Exception as e:
            print(f"[feishu_ws] WebSocket client error: {e}")
            import traceback
            traceback.print_exc()
    
    def start(self) -> bool:
        """启动通道，建立 WebSocket 连接
        
        Returns:
            启动是否成功
        """
        if self._running:
            return True
        
        self._running = True
        
        # 启动 WebSocket 客户端线程
        self._thread = threading.Thread(target=self._run_ws_client, daemon=True)
        self._thread.start()
        
        # 等待连接建立
        time.sleep(2)
        
        return True
    
    def stop(self) -> None:
        """停止通道，关闭连接"""
        self._running = False
        
        if self._ws_client:
            try:
                # 停止 WebSocket 客户端
                pass  # lark-oapi 的 ws.Client 会自动处理
            except:
                pass
        
        if self._thread:
            self._thread.join(timeout=5)
        
        self._http.close()
    
    def receive(self) -> Optional[InboundMessage]:
        """从消息队列获取消息（非阻塞）
        
        Returns:
            消息或 None
        """
        try:
            return self._message_queue.get_nowait()
        except queue.Empty:
            return None
    
    def send(self, to: str, text: str, **kwargs: Any) -> bool:
        """发送消息到飞书
        
        注意：由于 WebSocket 通道主要接收消息，
        发送消息仍然使用 HTTP API。
        
        Args:
            to: 接收者 ID
                - 私聊: user open_id
                - 群聊: chat_id
            text: 消息文本
            **kwargs: 其他参数
            
        Returns:
            发送是否成功
        """
        token = self._refresh_app_token()
        if not token:
            print("[feishu_ws] Send failed: no token")
            return False
        
        try:
            # 自动判断ID类型：以oc_开头的是chat_id，否则是open_id
            receive_id_type = "chat_id" if to.startswith("oc_") else "open_id"
            # print(f"[feishu_ws] Sending message to {to} (type: {receive_id_type})")
            
            resp = self._http.post(
                f"{self.api_base}/im/v1/messages",
                params={"receive_id_type": receive_id_type},
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "receive_id": to,
                    "msg_type": "text",
                    "content": json.dumps({"text": text}),
                },
            )
            
            # print(f"[feishu_ws] Send response status: {resp.status_code}")
            # print(f"[feishu_ws] Send response text: {resp.text[:500]}")
            
            data = resp.json()
            if data.get("code", -1) == 0:
                # print(f"[feishu_ws] Send success: {data.get('msg')}")
                return True
            else:
                print(f"[feishu_ws] Send failed: code={data.get('code')}, msg={data.get('msg')}")
                return False
        except Exception as e:
            print(f"[feishu_ws] Send error: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    def close(self) -> None:
        """关闭通道"""
        self.stop()
