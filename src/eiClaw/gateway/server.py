# -*- coding: utf-8 -*-
"""
GatewayServer - WebSocket 网关服务器 + JSON-RPC 2.0 接口

功能:
  - 提供 WebSocket 实时通信
  - JSON-RPC 2.0 标准接口
  - 支持消息发送、路由管理、Agent 管理、会话管理
  - WebSocket 心跳检测，防止僵尸连接

JSON-RPC 方法:
  - send: 发送消息到 Agent
  - bindings.set: 添加路由绑定
  - bindings.list: 列出所有绑定
  - bindings.remove: 移除绑定
  - agents.list: 列出所有 Agent
  - agents.create: 创建新 Agent
  - sessions.list: 列出所有会话
  - sessions.clear: 清除会话
  - status: 获取服务器状态

使用示例:
  # 启动服务器
  gateway = GatewayServer(pool, bindings)
  await gateway.start()
  
  # WebSocket 客户端发送消息
  # {"jsonrpc": "2.0", "method": "send", "params": {"text": "Hello"}, "id": 1}
"""

import asyncio
import json
import time
from dataclasses import dataclass
from typing import Any, Optional

import websockets

from eiClaw.tools.registry import ToolRegistry

from .binding import Binding, BindingTable, build_session_key, normalize_agent_id
from .pool import AgentPool


# =============================================================================
# 配置类
# =============================================================================

@dataclass
class GatewayConfig:
    """
    网关服务器配置
    
    属性:
        host: 监听主机名
        port: 监听端口
        max_concurrent: 最大并发 Agent 数量
        heartbeat_timeout: 心跳超时时间（秒）
    """
    host: str = "localhost"
    port: int = 8765
    max_concurrent: int = 4
    heartbeat_timeout: float = 60.0  # 心跳超时时间


# =============================================================================
# GatewayServer - 网关服务器
# =============================================================================

class GatewayServer:
    """
    WebSocket 网关服务器
    
    通过 JSON-RPC 2.0 协议提供以下功能:
    - 消息路由和 Agent 调用
    - 路由绑定管理
    - Agent 配置管理
    - 会话管理
    - 实时状态推送 (typing 指示器)
    - WebSocket 心跳检测，防止僵尸连接
    
    架构:
      WebSocket 客户端
             |
             v
      [WebSocket Server]
             |
             v
      [JSON-RPC Dispatcher] --> BindingTable (路由)
             |                        |
             v                        v
        AgentPool <--------------- Agent
             |
             v
        Session
    """

    def __init__(
        self,
        pool: AgentPool,
        bindings: BindingTable,
        config: Optional[GatewayConfig] = None,
    ) -> None:
        """
        初始化网关服务器
        
        Args:
            pool: Agent 池
            bindings: 路由绑定表
            config: 服务器配置
        """
        self._pool = pool
        self._bindings = bindings
        self._config = config or GatewayConfig()
        
        self._clients: set = set()  # 连接的 WebSocket 客户端
        self._server: Optional[Any] = None
        self._running = False
        self._start_time = time.monotonic()
        
        # 并发限制信号量
        self._semaphore = asyncio.Semaphore(self._config.max_concurrent)

        self.tool_registry = ToolRegistry()
        self._event_loop: Optional[asyncio.AbstractEventLoop] = None
        
        # ResilienceRunner 实例（可选注入）
        self._resilience_runner: Optional[Any] = None

    def set_tool_registry(self, registry: Any) -> None:
        """
        设置工具注册表
        
        Args:
            registry: ToolRegistry 实例
        """
        self._tool_registry = registry

    def set_resilience_runner(self, runner: Any) -> None:
        """
        设置 ResilienceRunner 实例。
        
        Gateway 将使用 ResilienceRunner 来处理 LLM 调用，
        从而获得三层容错保护（Auth Rotation、Overflow Recovery、Tool-Use Loop）。
        
        Args:
            runner: ResilienceRunner 实例
        """
        self._resilience_runner = runner
        print(f"[Gateway] ResilienceRunner injected: {runner is not None}")

    @property
    def is_running(self) -> bool:
        """服务器是否正在运行"""
        return self._running

    @property
    def url(self) -> str:
        """服务器 URL"""
        return f"ws://{self._config.host}:{self._config.port}"

    @property
    def connected_clients(self) -> int:
        """当前连接的客户端数量"""
        return len(self._clients)

    async def start(self) -> bool:
        """
        启动 WebSocket 服务器
        
        Returns:
            启动是否成功
            
        Raises:
            RuntimeError: 如果 websockets 库未安装
        """
        try:
            import websockets
            print(f"[Gateway] Starting websockets server...")
            print(f"[Gateway] Websockets version: {websockets.__version__}")
        except ImportError:
            raise RuntimeError("websockets 未安装: pip install websockets")
        
        self._start_time = time.monotonic()
        self._running = True
        self._event_loop = asyncio.get_event_loop()
        
        try:
            self._server = await websockets.serve(
                self._handle,
                self._config.host,
                self._config.port,
                reuse_address=True,
                ping_interval=30,  # 每 30 秒发送一次 ping
                ping_timeout=self._config.heartbeat_timeout,
            )
            print(f"[Gateway] Server started on {self._config.host}:{self._config.port}")
            print(f"[Gateway] Heartbeat timeout: {self._config.heartbeat_timeout}s")
        except Exception as e:
            print(f"[Gateway] Server start error: {e}")
            import traceback
            traceback.print_exc()
            raise
        return True

    async def stop(self) -> None:
        """停止 WebSocket 服务器"""
        if self._server:
            self._server.close()
            self._running = False

    async def _handle(self, ws: Any, path: str = "") -> None:
        """
        处理 WebSocket 连接（带心跳检测）
        
        - 客户端连接时加入客户端列表
        - 接收消息并派发到 JSON-RPC 处理器
        - 超时检测：60秒无消息则断开连接
        - 客户端断开时从列表移除
        
        Args:
            ws: WebSocket 连接
            path: 连接路径
        """
        client_id = id(ws)
        print(f"[Gateway] Client {client_id} connected from {path}")
        self._clients.add(ws)
        
        try:
            while True:
                try:
                    # 等待消息，最多等待 heartbeat_timeout 秒
                    raw = await asyncio.wait_for(
                        ws.recv(), 
                        timeout=self._config.heartbeat_timeout
                    )
                except asyncio.TimeoutError:
                    # 超时，发送 ping 检测连接
                    try:
                        await ws.ping()
                        print(f"[Gateway] Client {client_id} heartbeat OK")
                        continue
                    except Exception as ping_err:
                        print(f"[Gateway] Client {client_id} ping failed: {ping_err}")
                        break
                
                # 处理消息
                resp = await self._dispatch(raw)
                if resp:
                    await ws.send(json.dumps(resp))
                    
        except websockets.exceptions.ConnectionClosed as cc:
            print(f"[Gateway] Client {client_id} connection closed: code={cc.code}, reason={cc.reason}")
        except Exception as e:
            print(f"[Gateway] Client {client_id} error: {e}")
        finally:
            self._clients.discard(ws)
            print(f"[Gateway] Client {client_id} removed, remaining: {len(self._clients)}")

    def _broadcast_typing(self, agent_id: str, typing: bool) -> None:
        """
        向所有客户端广播 typing 状态
        
        用于实时通知客户端某个 Agent 正在处理请求。
        
        Args:
            agent_id: Agent ID
            typing: 是否正在输入
        """
        msg = json.dumps({
            "jsonrpc": "2.0",
            "method": "typing",
            "params": {"agent_id": agent_id, "typing": typing},
        })
        for client in list(self._clients):
            try:
                asyncio.ensure_future(client.send(msg))
            except Exception:
                self._clients.discard(client)

    async def _dispatch(self, raw: str) -> Optional[dict]:
        """
        派发 JSON-RPC 请求
        
        解析 JSON-RPC 请求，调用对应的处理方法，返回响应。
        
        Args:
            raw: JSON 格式的请求字符串
            
        Returns:
            JSON-RPC 响应字典
        """
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            return {
                "jsonrpc": "2.0",
                "error": {"code": -32700, "message": "Parse error"},
                "id": None,
            }

        rid = req.get("id")
        method = req.get("method", "")
        params = req.get("params", {})

        # 方法映射表
        methods = {
            "send": self._m_send,
            "bindings.set": self._m_bind_set,
            "bindings.list": self._m_bind_list,
            "bindings.remove": self._m_bind_remove,
            "sessions.list": self._m_sessions,
            "sessions.clear": self._m_session_clear,
            "agents.list": self._m_agents,
            "agents.create": self._m_agent_create,
            "status": self._m_status,
        }

        handler = methods.get(method)
        if not handler:
            return {
                "jsonrpc": "2.0",
                "error": {"code": -32601, "message": f"Unknown method: {method}"},
                "id": rid,
            }

        try:
            result = await handler(params)
            return {"jsonrpc": "2.0", "result": result, "id": rid}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "error": {"code": -32000, "message": str(exc)},
                "id": rid,
            }

    # -------------------------------------------------------------------------
    # JSON-RPC 方法实现
    # -------------------------------------------------------------------------

    async def _m_send(self, p: dict) -> dict:
        """
        发送消息到 Agent
        
        JSON-RPC: send
        参数:
          - text: 消息文本 (必需)
          - channel: 通道类型 (默认 "websocket")
          - peer_id: 对端 ID (默认 "ws-client")
          - agent_id: 指定 Agent ID (可选，不指定则使用路由)
          
        返回:
          - agent_id: 实际处理的 Agent
          - session_key: 会话键
          - reply: Agent 回复
        """
        text = p.get("text", "")
        if not text:
            raise ValueError("text is required")

        channel = p.get("channel", "websocket")
        peer_id = p.get("peer_id", "ws-client")

        # 确定使用的 Agent 和会话
        if p.get("agent_id"):
            # 指定了 Agent
            agent_id = normalize_agent_id(p["agent_id"])
            agent = self._pool.get_agent(agent_id)
            dm_scope = agent.dm_scope if agent else "per-peer"
            session_key = build_session_key(
                agent_id,
                channel=channel,
                peer_id=peer_id,
                dm_scope=dm_scope,
            )
        else:
            # 使用路由匹配
            agent_id, matched = self._bindings.resolve(
                channel=channel,
                peer_id=peer_id,
            )
            if not agent_id:
                agent_id = "main"
            
            agent = self._pool.get_agent(agent_id)
            dm_scope = agent.dm_scope if agent else "per-peer"
            session_key = build_session_key(
                agent_id,
                channel=channel,
                peer_id=peer_id,
                dm_scope=dm_scope,
            )

        # 运行 Agent
        reply = await self._run_agent(agent_id, session_key, text)
        
        return {
            "agent_id": agent_id,
            "session_key": session_key,
            "reply": reply,
        }

    async def _run_agent(self, agent_id: str, session_key: str, text: str) -> str:
        """
        运行 Agent 处理消息
        
        如果已注入 ResilienceRunner，则使用它进行三层容错处理：
        - Layer 1: Auth Rotation（多 API Key 轮换）
        - Layer 2: Overflow Recovery（上下文压缩）
        - Layer 3: Tool-Use Loop（工具调用循环）
        
        否则降级到简单的直接调用。
        
        Args:
            agent_id: Agent ID
            session_key: 会话键
            text: 用户消息
            
        Returns:
            Agent 回复文本
        """
        async with self._semaphore:
            self._broadcast_typing(agent_id, True)
            try:
                # 获取或创建会话
                messages = self._pool.get_session(session_key)
                messages.append({"role": "user", "content": text})
                
                # 获取 Agent 配置
                agent = self._pool.get_agent(agent_id)
                if not agent:
                    return f"Error: agent '{agent_id}' not found"
                
                # 获取工具注册表
                tool_registry = getattr(self, '_tool_registry', None)
                tools = tool_registry.get_schemas() if tool_registry else []
                
                # 定义工具处理器
                def tool_handler(name: str, args: dict) -> str:
                    return self.tool_registry.process_tool_call(name, args)
                
                # 检查是否注入了 ResilienceRunner
                if self._resilience_runner is not None:
                    # 使用 ResilienceRunner（带三层容错）
                    return await self._run_agent_with_resilience(
                        agent, messages, tools, tool_handler
                    )
                else:
                    # 降级：使用原有逻辑
                    return await self._run_agent_fallback(
                        agent, messages, tools
                    )
                
            finally:
                self._broadcast_typing(agent_id, False)

    async def _run_agent_with_resilience(
        self,
        agent: Any,
        messages: list,
        tools: list,
        tool_handler: callable,
    ) -> str:
        """使用 ResilienceRunner 执行 Agent（带三层容错）"""
        
        try:
            # 使用异步的 ResilienceRunner
            response, updated_messages = await self._resilience_runner.run_async(
                system=agent.system_prompt(),
                messages=list(messages),
                tools=tools,
                tool_handler=tool_handler,
            )
            
            # 更新会话消息
            messages.clear()
            messages.extend(updated_messages)
            
            return response.choices[0].message.content or "[无文本回复]"
            
        except RuntimeError as exc:
            # 所有配置都失败
            return f"[All profiles exhausted: {exc}]"
        except Exception as exc:
            return f"[Resilience Error: {exc}]"

    async def _run_agent_fallback(
        self,
        agent: Any,
        messages: list,
        tools: list,
    ) -> str:
        """降级：直接调用 LLM（无容错保护，仅保留原有逻辑）"""
        from eiClaw.client import get_client
        from eiClaw.config import get_config
        
        config = get_config()
        client = get_client()
        
        # 多轮对话循环 (最多15轮)
        for _ in range(15):
            try:
                response = client.chat.completions.create(
                    model=agent.effective_model,
                    max_tokens=4096,
                    messages=[{"role": "system", "content": agent.system_prompt()}] + list(messages),
                )
            except Exception as exc:
                # API 错误处理：移除最后一条消息
                while messages and messages[-1]["role"] != "user":
                    messages.pop()
                if messages:
                    messages.pop()
                return f"API Error: {exc}"

            finish_reason = response.choices[0].finish_reason
            if finish_reason == "stop":
                messages.append({
                    "role": "assistant", 
                    "content": response.choices[0].message.content
                })
                return response.choices[0].message.content or "[无文本回复]"

            elif finish_reason == "tool_calls":
                tool_calls = response.choices[0].message.tool_calls
                assistant_msg = {
                    "role": "assistant",
                    "content": response.choices[0].message.content,
                    "tool_calls": tool_calls
                }
                messages.append(assistant_msg)

                for tc in tool_calls:
                    args = json.loads(tc.function.arguments)
                    result = self.tool_registry.process_tool_call(tc.function.name, args)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": str(result),
                    })
                continue

            else:
                return response.choices[0].message.content or f"[stop={finish_reason}]"

        return "[最大迭代次数达到]"

    async def process_tool_calls(self, response: list) -> list:
        tool_calls = response.choices[0].message.tool_calls
        
        assistant_msg = {
            "role": "assistant",
            "content": response.choices[0].message.content,
            "tool_calls": tool_calls
        }
        messages= [assistant_msg]

        for tc in tool_calls:
            args = json.loads(tc.function.arguments)
            result = self.tool_registry.process_tool_call(tc.function.name, args)
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": str(result),
            })
        return messages

    async def _m_bind_set(self, p: dict) -> dict:
        """
        添加路由绑定
        
        JSON-RPC: bindings.set
        参数:
          - agent_id: Agent ID (默认 "main")
          - tier: 匹配层级 1-5 (默认 5)
          - match_key: 匹配键 (默认 "default")
          - match_value: 匹配值 (默认 "*")
          - priority: 优先级 (默认 0)
        """
        binding = Binding(
            agent_id=normalize_agent_id(p.get("agent_id", "main")),
            tier=int(p.get("tier", 5)),
            match_key=p.get("match_key", "default"),
            match_value=p.get("match_value", "*"),
            priority=int(p.get("priority", 0)),
        )
        self._bindings.add(binding)
        return {"ok": True, "binding": binding.display()}

    async def _m_bind_remove(self, p: dict) -> dict:
        """
        移除路由绑定
        
        JSON-RPC: bindings.remove
        参数:
          - agent_id: Agent ID
          - match_key: 匹配键
          - match_value: 匹配值
        """
        removed = self._bindings.remove(
            agent_id=p.get("agent_id", ""),
            match_key=p.get("match_key", ""),
            match_value=p.get("match_value", ""),
        )
        return {"ok": removed}

    async def _m_bind_list(self, p: dict) -> list:
        """
        列出所有路由绑定
        
        JSON-RPC: bindings.list
        """
        return [
            {
                "agent_id": b.agent_id,
                "tier": b.tier,
                "match_key": b.match_key,
                "match_value": b.match_value,
                "priority": b.priority,
            }
            for b in self._bindings.list_all()
        ]

    async def _m_agents(self, p: dict) -> list:
        """
        列出所有 Agent
        
        JSON-RPC: agents.list
        """
        return [
            {
                "id": a.id,
                "name": a.name,
                "model": a.effective_model,
                "dm_scope": a.dm_scope,
                "personality": a.personality,
            }
            for a in self._pool.list_agents()
        ]

    async def _m_agent_create(self, p: dict) -> dict:
        """
        创建新 Agent
        
        JSON-RPC: agents.create
        参数:
          - id: Agent ID
          - name: 显示名称
          - personality: 人格描述
          - model: 模型 ID
          - dm_scope: 消息隔离粒度
        """
        agent = self._pool.get_or_create_agent(
            agent_id=p.get("id", "main"),
            name=p.get("name", ""),
            personality=p.get("personality", ""),
            model=p.get("model", ""),
            dm_scope=p.get("dm_scope", "per-peer"),
        )
        return {
            "id": agent.id,
            "name": agent.name,
            "model": agent.effective_model,
            "dm_scope": agent.dm_scope,
        }

    async def _m_sessions(self, p: dict) -> dict:
        """
        列出所有会话
        
        JSON-RPC: sessions.list
        参数:
          - agent_id: 可选的 Agent ID 过滤
        """
        return self._pool.list_sessions(p.get("agent_id", ""))

    async def _m_session_clear(self, p: dict) -> dict:
        """
        清除会话
        
        JSON-RPC: sessions.clear
        参数:
          - session_key: 会话键 (必需)
        """
        session_key = p.get("session_key", "")
        if not session_key:
            raise ValueError("session_key is required")
        self._pool.clear_session(session_key)
        return {"ok": True}

    async def _m_status(self, p: dict) -> dict:
        """
        获取服务器状态
        
        JSON-RPC: status
        
        返回:
          - running: 是否运行中
          - uptime_seconds: 运行时间 (秒)
          - connected_clients: 连接的客户端数量
          - agent_count: Agent 数量
          - binding_count: 绑定数量
          - heartbeat_timeout: 心跳超时设置
        """
        return {
            "running": self._running,
            "uptime_seconds": round(time.monotonic() - self._start_time, 1),
            "connected_clients": len(self._clients),
            "agent_count": len(self._pool.list_agents()),
            "binding_count": len(self._bindings.list_all()),
            "heartbeat_timeout": self._config.heartbeat_timeout,
            "pool_stats": self._pool.get_stats(),
        }
