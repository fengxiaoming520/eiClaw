# -*- coding: utf-8 -*-
"""
Agent Runner - 主运行器，整合所有模块。

支持：
- 热重载：定期检查配置文件变化
- 生命周期管理：统一的启停控制
- 统一配置：减少重复代码
"""

import json
import os
from pathlib import Path
import threading
import time
from typing import Any, List, Optional

from eiClaw.client import get_client
from eiClaw.config import get_config
from eiClaw.session.store import SessionStore
from eiClaw.session.guard import ContextGuard
from eiClaw.tools.registry import ToolRegistry, register_builtin_tools
from eiClaw.channels import ChannelManager, CLIChannel, ChannelAccount

# 尝试导入飞书 WebSocket 通道
try:
    from eiClaw.channels import FeishuWebSocketChannel
    HAS_FEISHU_WS = True
except ImportError:
    HAS_FEISHU_WS = False
from eiClaw.gateway import BindingTable, AgentPool, GatewayServer, AgentConfig, GatewayConfig
from eiClaw.intelligence.bootstrap import BootstrapLoader
from eiClaw.intelligence.prompt import build_system_prompt
from eiClaw.intelligence.skills import SkillsManager
from eiClaw.memory.store import MemoryStore, get_memory_store
from eiClaw.concurrency.queue import CommandQueue
from eiClaw.cron.service import CronService
from eiClaw.heartbeat.runner import HeartbeatRunner
from eiClaw.resilience import (
    AuthProfile,
    ProfileManager,
    ResilienceRunner,
    SimulatedFailure,
)


# Standard lane names
LANE_MAIN = "main"
LANE_HEARTBEAT = "heartbeat"
LANE_CRON = "cron"


class RunnerConfig:
    """Runner 统一配置类"""
    
    def __init__(self, config=None):
        if config is None:
            config = get_config()
        
        # Heartbeat 配置
        self.heartbeat_interval = getattr(config, 'heartbeat_interval', 1800.0)
        self.heartbeat_active_start = getattr(config, 'heartbeat_active_start', 9)
        self.heartbeat_active_end = getattr(config, 'heartbeat_active_end', 22)
        self.heartbeat_timeout = getattr(config, 'heartbeat_timeout', 60.0)
        
        # Gateway 配置
        self.gateway_enabled = getattr(config, 'gateway_enabled', False)
        self.gateway_port = getattr(config, 'gateway_port', 8765)
        
        # 热重载配置
        self.reload_interval = 60.0  # 秒
        
        # 统计配置
        self.stats_enabled = True


class AgentRunner:
    """Full agent runner with all modules integrated.
    
    支持：
    - 热重载：定期检查配置文件变化
    - 生命周期管理：统一的启停控制
    """
    
    def __init__(self, workspace_dir: Optional[Path] = None, agent_id: str = "default") -> None:
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.workspace_dir = workspace_dir
        self.agent_id = agent_id

        # ===== 统一配置 =====
        self.config = RunnerConfig()

        # Initialize components
        self.command_queue = CommandQueue()
        self.command_queue.get_or_create_lane(LANE_MAIN, max_concurrency=1)
        self.command_queue.get_or_create_lane(LANE_HEARTBEAT, max_concurrency=1)
        self.command_queue.get_or_create_lane(LANE_CRON, max_concurrency=1)

        # Tool registry
        self.tool_registry = ToolRegistry()
        self.tool_registry.workdir = workspace_dir
        register_builtin_tools(self.tool_registry)

        # Bootstrap and skills
        self.bootstrap_loader = BootstrapLoader(workspace_dir)
        self.bootstrap_data = self.bootstrap_loader.load_all(mode="full")

        self.skills_manager = SkillsManager(workspace_dir)
        self.skills_manager.discover()
        self.skills_block = self.skills_manager.format_prompt_block()

        self.session_store = SessionStore(agent_id=agent_id, workspace_dir=workspace_dir)
        self.context_guard = ContextGuard()
        
        # Memory store
        self.memory_store = MemoryStore(workspace_dir)

        # ===== Resilience: 多 API Key 配置 =====
        config = get_config()
        profiles = []
        
        # 主 API Key
        if config.deepseek_api_key:
            profiles.append(AuthProfile(
                name="main",
                provider="deepseek",
                api_key=config.deepseek_api_key,
                base_url=config.deepseek_base_url,
            ))
        
        # 备选 API Keys
        key2 = os.getenv("DEEPSEEK_API_KEY_2")
        if key2:
            profiles.append(AuthProfile(
                name="backup",
                provider="deepseek",
                api_key=key2,
                base_url=os.getenv("DEEPSEEK_BASE_URL_2"),
            ))
        
        key3 = os.getenv("DEEPSEEK_API_KEY_3")
        if key3:
            profiles.append(AuthProfile(
                name="emergency",
                provider="deepseek",
                api_key=key3,
                base_url=os.getenv("DEEPSEEK_BASE_URL_3"),
            ))
        
        self.profile_manager = ProfileManager()
        self.profile_manager._profiles = profiles
        
        # 模拟失败实例
        self.simulated_failure = SimulatedFailure()
        
        # ResilienceRunner
        self.resilience_runner = ResilienceRunner(
            profile_manager=self.profile_manager,
            model_id=config.model_id,
            guard=self.context_guard,
            simulated_failure=self.simulated_failure,
        )

        # Initialize heartbeat and cron
        self.heartbeat = HeartbeatRunner(
            workspace=workspace_dir,
            command_queue=self.command_queue,
            interval=self.config.heartbeat_interval,
            active_hours=(
                self.config.heartbeat_active_start,
                self.config.heartbeat_active_end,
            ),
            heartbeat_timeout=self.config.heartbeat_timeout,
        )
        self.cron_svc = CronService(workspace_dir / "CRON.json", self.command_queue)

        # Agent state
        sessions = self.session_store.list_sessions()
        if sessions:
            self.messages = self.session_store.load_session(sessions[0][0])
        else:
            self.session_store.create_session("initial")
            self.messages = []
        self._running = False

        self.channel_manager = ChannelManager()
        self.channel_manager.register_raw(CLIChannel())

        # ===== 飞书 WebSocket 通道 =====
        self._feishu_ws_channel = None
        if HAS_FEISHU_WS:
            feishu_app_id = os.getenv("FEISHU_APP_ID")
            feishu_app_secret = os.getenv("FEISHU_APP_SECRET")
            if feishu_app_id and feishu_app_secret:
                try:
                    feishu_verification_token = os.getenv("FEISHU_VERIFICATION_TOKEN", "")
                    feishu_account = ChannelAccount(
                        channel="feishu_ws",
                        account_id="feishu-ws",
                        config={
                            "app_id": feishu_app_id,
                            "app_secret": feishu_app_secret,
                            "verification_token": feishu_verification_token,
                        }
                    )
                    self._feishu_ws_channel = FeishuWebSocketChannel(feishu_account)
                    self._feishu_ws_channel.start()
                    self.channel_manager.register_raw(self._feishu_ws_channel)
                except Exception as e:
                    print(f"[Feishu] Failed to start WebSocket channel: {e}")

        # ===== 生命周期管理 =====
        self._started: bool = False
        self._start_time: float = 0.0
        self._components: List[Any] = []
        
        # ===== 热重载检查 =====
        self._last_reload_check: float = 0.0
        self._reload_interval: float = self.config.reload_interval

        self._init_gateway()
        
        # 注册组件到生命周期管理
        self._register_component(self.heartbeat)
        self._register_component(self.cron_svc)
    
    def _register_component(self, component: Any) -> None:
        """注册需要生命周期管理的组件"""
        self._components.append(component)
    
    def _init_gateway(self) -> None:
        """Initialize Gateway components."""
        config = get_config()
        
        self.gateway_bindings = BindingTable()
        self.gateway_pool = AgentPool()
        
        self.gateway_pool.register(AgentConfig(
            id=self.agent_id,
            name=self.agent_id.title(),
            personality="",
            model=config.model_id,
            dm_scope="per-peer",
        ))

        from eiClaw.gateway.binding import Binding
        self.gateway_bindings.add(Binding(
            agent_id=self.agent_id,
            tier=5,
            match_key="default",
            match_value="*",
            priority=0,
        ))
        
        self.gateway = GatewayServer(
            self.gateway_pool,
            self.gateway_bindings,
            GatewayConfig(host="localhost", port=self.config.gateway_port),
        )
        
        self.gateway.set_tool_registry(self.tool_registry)
        self.gateway.set_resilience_runner(self.resilience_runner)
        
        # 注册 Gateway 到生命周期管理
        self._register_component(self.gateway)
    
    def _check_hot_reload(self) -> None:
        """定期检查热重载"""
        now = time.time()
        if now - self._last_reload_check < self._reload_interval:
            return
        
        self._last_reload_check = now
        changed = False
        
        # 检查 Bootstrap
        if self.bootstrap_loader.reload_if_changed():
            self.bootstrap_data = self.bootstrap_loader.load_all(mode="full")
            changed = True
        
        # 检查 Skills
        if self.skills_manager.discover_if_changed():
            self.skills_block = self.skills_manager.format_prompt_block()
            changed = True
        
        # 检查 Memory
        self.memory_store.invalidate()
        
        # 检查 Session 索引
        self.session_store.invalidate()
        
        if changed:
            print("[Agent] Intelligence components reloaded")

    def build_system_prompt(self, memory_context: str = "", skill_query: str = "") -> str:
        """Build system prompt with current context.
        
        Args:
            memory_context: 记忆上下文
            skill_query: 技能查询词（用于渐进式披露）
        """
        # 渐进式披露：根据用户查询获取相关技能
        skills_block = self.skills_manager.format_skills_for_context(skill_query)
        
        return build_system_prompt(
            mode="full",
            bootstrap=self.bootstrap_data,
            skills_block=skills_block,
            memory_context=memory_context,
            workspace_dir=self.workspace_dir,
        )
    
    def process_tool_calls(self, response: list[Any]) -> list[dict[str, Any]]:
        tool_calls = response.choices[0].message.tool_calls

        tool_calls_as_dicts = []
        for tc in tool_calls:
            tool_calls_as_dicts.append({
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments
                }
            })
        
        self.session_store.save_tool_calls(tool_calls_as_dicts)
            
        assistant_msg = {
            "role": "assistant",
            "content": response.choices[0].message.content,
            "tool_calls": tool_calls
        }
        messages = [assistant_msg]

        for tc in tool_calls:
            args = json.loads(tc.function.arguments)
            result = self.tool_registry.process_tool_call(tc.function.name, args)
            
            self.session_store.save_tool_output(
                tc.id, result
            )
            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": str(result),
            })
        return messages

    def _auto_recall(self, query: str) -> str:
        """Automatically recall relevant memories."""
        results = self.memory_store.hybrid_search(query, top_k=3)
        if not results:
            return ""
        return "\n".join(f"- [{r['path']}] {r['snippet']}" for r in results)

    def run_turn(
            self, 
            user_input: str, 
            system_prompt: str = (
                "You are a helpful AI assistant with access to tools.\n"
                "Use the tools to help the user with file operations and shell commands.\n"
                "IMPORTANT: When you decide to use a tool, you MUST call it and return the actual result. "
                "Do NOT just show the command - you must execute it via tool_calls and return the output.\n"
                "For example, when user asks for current directory, run 'pwd' via bash tool and return the result.\n"
                "Always read a file before editing it.\n"
                "When using edit_file, the old_string must match EXACTLY (including whitespace)."
            )
        ) -> str:
        """Run a single turn with the user."""
        # 热重载检查
        self._check_hot_reload()
        
        # Auto recall memories
        memory_context = self._auto_recall(user_input)
        
        # 构建系统提示（渐进式披露：传入用户查询）
        skills_block = self.skills_manager.format_skills_for_context(user_input)
        system_prompt = build_system_prompt(
            mode="full",
            bootstrap=self.bootstrap_data,
            skills_block=skills_block,
            memory_context=memory_context,
            workspace_dir=self.workspace_dir,
        )

        if not any(m.get("role") == "system" for m in self.messages):
            self.messages.insert(0, {"role": "system", "content": system_prompt})

        self.messages.append({"role": "user", "content": user_input})
        
        # 异步保存用户消息，不阻塞主流程
        self._async_save_turn("user", user_input)

        def tool_handler(name: str, args: dict) -> str:
            return self.tool_registry.process_tool_call(name, args)

        try:
            response, self.messages = self.resilience_runner.run(
                system=system_prompt,
                messages=self.messages,
                tools=self.tool_registry.get_schemas(),
                tool_handler=tool_handler,
            )
        except Exception as exc:
            while self.messages and self.messages[-1]["role"] != "user":
                self.messages.pop()
            if self.messages:
                self.messages.pop()
            return f"[API Error: {exc}]"

        finish_reason = response.choices[0].finish_reason
        
        if finish_reason == "stop":
            result = response.choices[0].message.content
            # 异步保存助手回复，不阻塞主流程
            self._async_save_turn("assistant", result)
            self._auto_memorize(user_input, result)
            return result
        else:
            result = response.choices[0].message.content or ""
            self._auto_memorize(user_input, result)
            return result
    
    def _auto_memorize(self, user_input: str, assistant_result: str) -> None:
        """自动保存对话到 daily 记忆。"""
        try:
            self.memory_store.write_memory(
                content=f"User: {user_input}\nAssistant: {assistant_result}",
                category="conversation",
                session_id=self.session_store.current_session_id,
                entry_type="conversation",
            )
        except Exception:
            pass
    
    def _async_save_turn(self, role: str, content: Any) -> None:
        """异步保存会话，不阻塞主流程。"""
        def _do_save():
            try:
                self.session_store.save_turn(role, content)
            except Exception as e:
                print(f"[Session] Async save failed for {role}: {e}")
        
        threading.Thread(target=_do_save, daemon=True).start()

    def start(self) -> None:
        """Start the agent runner."""
        if self._started:
            return
        
        self._started = True
        self._start_time = time.time()
        self.heartbeat.start()

        # Start cron tick loop
        self._cron_stop = threading.Event()

        def cron_loop() -> None:
            while not self._cron_stop.is_set():
                try:
                    self.cron_svc.cron_tick()
                except Exception:
                    pass
                self._cron_stop.wait(timeout=1.0)

        threading.Thread(target=cron_loop, daemon=True, name="cron-tick").start()
        
        # 自动启动 Gateway
        if self.config.gateway_enabled:
            self.start_gateway()
            print(f"\n\033[32m[Auto] Gateway started: {self.gateway.url}\033[0m")

    def stop(self) -> None:
        """Stop the agent runner."""
        if not self._started:
            return
        
        self._started = False
        self.heartbeat.stop()
        self._cron_stop.set()
        self.command_queue.wait_for_all(timeout=3.0)
        self.channel_manager.close_all()
        
        # 停止所有组件
        for component in reversed(self._components):
            if hasattr(component, 'stop'):
                try:
                    if hasattr(component, 'is_running'):
                        if component.is_running:
                            component.stop()
                    else:
                        component.stop()
                except Exception as e:
                    pass

    @property
    def is_running(self) -> bool:
        """Agent 是否在运行"""
        return self._started
    
    @property
    def uptime(self) -> float:
        """Agent 运行时间（秒）"""
        if not self._started:
            return 0.0
        return time.time() - self._start_time
    
    def health_status(self) -> dict:
        """健康状态"""
        return {
            "running": self._started,
            "uptime": round(self.uptime, 1),
            "components": {
                "heartbeat": self.heartbeat.status(),
                "profiles": self.profile_manager.get_stats(),
                "resilience": self.resilience_runner.get_stats(),
            }
        }

    async def start_gateway_async(self) -> bool:
        """Start the Gateway WebSocket server asynchronously."""
        return await self.gateway.start()

    def start_gateway(self) -> bool:
        """Start the Gateway WebSocket server."""
        import asyncio
        
        if (hasattr(self, '_gateway_thread') and 
            self._gateway_thread is not None and 
            self._gateway_thread.is_alive()):
            return True
        
        def start_server():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._gateway_loop = loop
            
            try:
                loop.run_until_complete(self.gateway.start())
                loop.run_forever()
            except Exception as e:
                print(f"Error starting gateway server: {e}")
            finally:
                loop.close()
                self._gateway_loop = None
        
        self._gateway_thread = threading.Thread(
            target=start_server,
            daemon=True,
            name="gateway-event-loop"
        )
        self._gateway_thread.start()
        time.sleep(0.5)
        return True

    async def stop_gateway_async(self) -> None:
        """Stop the Gateway WebSocket server asynchronously."""
        await self.gateway.stop()

    def stop_gateway(self) -> None:
        """Stop the Gateway WebSocket server."""
        import asyncio
        try:
            asyncio.get_event_loop().run_until_complete(self.gateway.stop())
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self.gateway.stop())

    def run(self) -> None:
        """Run the agent in REPL mode with slash commands."""
        cli = self.channel_manager.get("cli")
        feishu = self.channel_manager.get("feishu_ws")
        
        # 获取 Cron 消息队列
        from eiClaw.cron.message_queue import get_cron_queue
        cron_queue = get_cron_queue()
        
        print("=" * 60)
        print("  eiClaw Agent")
        print("  Commands: /new, /list, /switch, /context, /channels, /gateway, /agents, /bindings, /memory, /skills, /bootstrap, /reload, /health, /help")
        print("  Type 'quit' or 'exit' to exit")
        print("=" * 60)
        print()

        while True:
            # ===== 检查 Cron 消息队列 =====
            cron_msg = cron_queue.dequeue()
            if cron_msg:
                print(f"\n[Cron] Processing: {cron_msg.job_name}")
                print(f"[Cron] Task: {cron_msg.text[:100]}...")
                
                # 使用 Agent 处理消息
                result = self.run_turn(cron_msg.text)
                
                # 输出结果到 CLI
                if result:
                    print(f"\n[Cron] Result:\n{result}\n")
                continue
            # ================================
            
            # 检查飞书消息
            if feishu:
                feishu_msg = feishu.receive()
                if feishu_msg:
                    try:
                        result = self.run_turn(feishu_msg.text)
                        if result:
                            feishu.send(feishu_msg.peer_id, result)
                    except Exception as e:
                        print(f"[Feishu] Error: {e}")
            
            # 检查 CLI 消息
            msg = cli.receive()
            
            if msg is None:
                time.sleep(0.1)
                continue
            
            user_input = msg.text

            if not user_input:
                continue
            if user_input.lower() in ("quit", "exit"):
                print("Goodbye.")
                break

            # Slash command handling
            if user_input.startswith("/"):
                if self.handle_repl_command(user_input):
                    continue
            
            # Normal conversation
            result = self.run_turn(user_input)
            if result:
                cli.send(msg.peer_id, result)

    # ===== REPL 命令处理（保持原有功能）=====
    
    def handle_repl_command(self, command: str) -> bool:
        """Handle /-prefixed commands. Returns True if handled."""
        parts = command.strip().split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""

        if cmd == "/new":
            label = arg or ""
            sid = self.session_store.create_session(label)
            self.messages = []
            label_info = f" ({label})" if label else ""
            print(f"\n\033[35m[Created new session: {sid}]{label_info}\033[0m")
            return True

        elif cmd == "/list":
            sessions = self.session_store.list_sessions()
            if not sessions:
                print("\n\033[33mNo sessions found.\033[0m")
            else:
                print("\n\033[33mSessions:\033[0m")
                for sid, meta in sessions:
                    active = " <-- current" if sid == self.session_store.current_session_id else ""
                    status_icon = "📁" if meta.get("status") == "archived" else "💬"
                    label = meta.get("label", "")
                    label_str = f" ({label})" if label else ""
                    count = meta.get("message_count", 0)
                    tags = meta.get("tags", [])
                    summary = meta.get("summary", "")
                    last_msg = meta.get("last_message", "")
                    
                    print(f"  {status_icon} {sid}{label_str}{active}")
                    print(f"      msgs={count}, tags={tags if tags else 'none'}")
                    if last_msg:
                        print(f"      last: {last_msg[:50]}...")
                    if summary:
                        print(f"      summary: {summary[:40]}...")
            return True

        elif cmd == "/switch":
            if not arg:
                print("\n\033[31mUsage: /switch <label>\033[0m")
                return True
            target_label = arg.strip().lower()
            matched = []
            for sid, meta in self.session_store._index.items():
                label = meta.get("label", "").lower()
                if label == target_label:
                    matched = [sid]
                    break
                if target_label in label:
                    matched.append(sid)
            
            if len(matched) == 0:
                print(f"\n\033[31mSession not found: {arg}\033[0m")
            elif len(matched) > 1:
                print(f"\n\033[31mAmbiguous label, matches: {', '.join(matched)}\033[0m")
            else:
                sid = matched[0]
                self.messages = self.session_store.load_session(sid)
                label = self.session_store._index[sid].get("label", "")
                print(f"\n\033[35m[Switched to session: {sid}] ({label})\033[0m")
            return True

        elif cmd == "/context":
            estimated = self.context_guard.estimate_messages_tokens(self.messages)
            pct = (estimated / self.context_guard.max_tokens) * 100
            bar_len = 30
            filled = int(bar_len * min(pct, 100) / 100)
            bar = "#" * filled + "-" * (bar_len - filled)
            color = "\033[32m" if pct < 50 else ("\033[33m" if pct < 80 else "\033[31m")
            print(f"\n  Context usage: ~{estimated:,} / {self.context_guard.max_tokens:,} tokens")
            print(f"  {color}[{bar}] {pct:.1f}%\033[0m")
            print(f"  Messages: {len(self.messages)}")
            return True
        
        elif cmd == "/channels":
            for name in self.channel_manager.list_channels():
                print(f"  - {name}")
            return True
        
        elif cmd == "/gateway":
            action = arg.strip().lower()
            
            if action == "start":
                if self.gateway.is_running:
                    print(f"\n\033[33mGateway already running: {self.gateway.url}\033[0m")
                else:
                    self.start_gateway()
                    print(f"\n\033[32mGateway started: {self.gateway.url}\033[0m")
            elif action == "stop":
                if self.gateway.is_running:
                    self.stop_gateway()
                    print(f"\n\033[31mGateway stopped\033[0m")
                else:
                    print(f"\n\033[33mGateway not running\033[0m")
            elif action == "restart":
                if self.gateway.is_running:
                    self.stop_gateway()
                    time.sleep(0.5)
                self.start_gateway()
                print(f"\n\033[32mGateway restarted: {self.gateway.url}\033[0m")
            elif self.gateway.is_running:
                print(f"\n\033[33mGateway running: {self.gateway.url}\033[0m")
                print("  Use /gateway start|stop|restart to control")
            else:
                print(f"\n\033[33mGateway not running\033[0m")
                print("  Use /gateway start to start it")
            return True
    
        elif cmd == "/agents":
            agents = self.gateway_pool.list_agents()
            if not agents:
                print("\n\033[33mNo agents registered\033[0m")
            else:
                print("\n\033[33mGateway Agents:\033[0m")
                for a in agents:
                    print(f"  - {a.id}: {a.name} (model={a.effective_model}, scope={a.dm_scope})")
            return True

        elif cmd == "/bindings":
            bindings = self.gateway_bindings.list_all()
            if not bindings:
                print("\n\033[33mNo bindings configured\033[0m")
            else:
                print("\n\033[33mGateway Bindings:\033[0m")
                for b in bindings:
                    print(f"  - agent={b.agent_id}, tier={b.tier}, {b.match_key}={b.match_value}, priority={b.priority}")
            return True
        
        elif cmd == "/memory":
            store = get_memory_store()
            stats = store.get_stats()
            print(f"\n\033[33mMemory Stats:\033[0m")
            print(f"  Index: {stats['evergreen_chars']} chars")
            print(f"  Atomic files: {stats['atomic_files']} ({', '.join(stats.get('atomic_memory_files', []))})")
            print(f"  Daily files: {stats['daily_files']}")
            print(f"  Daily entries: {stats['daily_entries']}")
            return True

        elif cmd == "/remember":
            if not arg:
                print("\n\033[31mUsage: /remember <content>\033[0m")
                return True
            result = self.memory_store.write_memory(
                content=arg,
                category="manual",
                session_id=self.session_store.current_session_id,
                entry_type="memory",
            )
            print(f"\n\033[32m{result}\033[0m")
            return True

        elif cmd == "/distill":
            date = arg.strip() if arg else None
            if date and not date.startswith("202"):
                print("\n\033[31mUsage: /distill [YYYY-MM-DD]\033[0m")
                return True
            
            print(f"\n\033[33mDistilling daily memories...\033[0m")
            result = self.memory_store.distill(date)
            
            if result["success"]:
                print(f"\n\033[32mDistilled {result['entries']} entries to {len(result['files_updated'])} files:\033[0m")
                for f in result['files_updated']:
                    print(f"  - {f}")
            else:
                print(f"\n\033[33m{result['message']}\033[0m")
            return True

        elif cmd == "/skills":
            print(f"\n\033[33mDiscovered Skills ({len(self.skills_manager.skills)}):\033[0m")
            for s in self.skills_manager.skills:
                print(f"  - {s['name']}: {s['description']}")
            return True

        elif cmd == "/bootstrap":
            print(f"\n\033[33mBootstrap Files:\033[0m")
            for name, content in self.bootstrap_data.items():
                print(f"  - {name}: {len(content)} chars")
            return True

        elif cmd == "/reload":
            self._check_hot_reload()
            print("\n\033[32mIntelligence components reloaded!\033[0m")
            print(f"  - Bootstrap files: {len(self.bootstrap_data)}")
            print(f"  - Skills discovered: {len(self.skills_manager.skills)}")
            return True
        
        elif cmd == "/profiles":
            profiles = self.profile_manager.list_profiles()
            print("\n\033[33mAPI Profiles:\033[0m")
            for p in profiles:
                print(f"  - {p['name']}: {p['status']}")
                if p.get('failure_reason'):
                    print(f"      failure_reason: {p['failure_reason']}")
            return True
        
        elif cmd == "/simulate":
            if not arg:
                print("\n\033[31mUsage: /simulate <reason>\033[0m")
                print("  Valid reasons: rate_limit, auth, timeout, billing, overflow, unknown")
                return True
            result = self.simulated_failure.arm(arg.strip())
            print(f"\n\033[35m{result}\033[0m")
            return True
        
        elif cmd == "/stats":
            stats = self.resilience_runner.get_stats()
            print("\n\033[33mResilience Stats:\033[0m")
            print(f"  Total Attempts: {stats['total_attempts']}")
            print(f"  Successes: {stats['total_successes']}")
            print(f"  Failures: {stats['total_failures']}")
            print(f"  Compactions: {stats['total_compactions']}")
            print(f"  Rotations: {stats['total_rotations']}")
            return True
        
        elif cmd == "/heartbeat":
            status = self.heartbeat.status()
            print("\n\033[33mHeartbeat Status:\033[0m")
            for key, value in status.items():
                print(f"  - {key}: {value}")
            return True
        
        elif cmd == "/cron":
            jobs = self.cron_svc.list_jobs()
            if not jobs:
                print("\n\033[33mNo cron jobs configured\033[0m")
            else:
                print("\n\033[33mCron Jobs:\033[0m")
                for job in jobs:
                    print(f"  - {job['name']}: enabled={job['enabled']}, every={job['every_seconds']}s, next_in={job['next_in']}s, errors={job['errors']}")
            return True
        
        elif cmd == "/queue":
            print("\n\033[33mCommand Queue:\033[0m")
            for lane_name in [LANE_MAIN, LANE_HEARTBEAT, LANE_CRON]:
                lane = self.command_queue.get_or_create_lane(lane_name)
                stats = lane.stats()
                print(f"  - {lane_name}: active={stats['active']}, queued={stats['queued']}, completed={stats['completed']}")
            return True
        
        elif cmd == "/delivery":
            if hasattr(self, 'delivery_runner'):
                stats = self.delivery_runner.get_stats()
                print("\n\033[33mDelivery Stats:\033[0m")
                for key, value in stats.items():
                    print(f"  - {key}: {value}")
            else:
                print("\n\033[33mDelivery not initialized\033[0m")
            return True
        
        elif cmd == "/session":
            sid = self.session_store.current_session_id
            meta = self.session_store._index.get(sid, {})
            print("\n\033[33mCurrent Session:\033[0m")
            print(f"  - ID: {sid}")
            print(f"  - Label: {meta.get('label', 'none')}")
            print(f"  - Messages: {len(self.messages)}")
            print(f"  - Created: {meta.get('created_at', 'unknown')}")
            return True
        
        elif cmd == "/health":
            """新增：健康状态检查"""
            status = self.health_status()
            print("\n\033[33mAgent Health Status:\033[0m")
            print(f"  - Running: {status['running']}")
            print(f"  - Uptime: {status['uptime']}s")
            print(f"  - Heartbeat: {status['components']['heartbeat'].get('enabled', False)}")
            print(f"  - Profiles: {status['components']['profiles'].get('available', 0)}/{status['components']['profiles'].get('total', 0)} available")
            return True
        
        elif cmd == "/clear":
            self.messages = []
            self.session_store.create_session("cleared")
            print("\n\033[32mSession cleared and reset\033[0m")
            return True
        
        elif cmd == "/save":
            if self.messages:
                self.session_store.save_turn("assistant", "[manual save]")
                print("\n\033[32mSession saved\033[0m")
            else:
                print("\n\033[33mNo messages to save\033[0m")
            return True
        
        elif cmd == "/help":
            print("\n\033[33mCommands:\033[0m")
            print("  /new [label]       Create a new session")
            print("  /list              List all sessions")
            print("  /switch <id>       Switch to a session")
            print("  /session           Show current session info")
            print("  /clear             Clear current session")
            print("  /save              Manually save session")
            print("  /context           Show context token usage")
            print("  /channels          List all channels")
            print("  /gateway           Show Gateway status")
            print("  /gateway start     Start Gateway server")
            print("  /gateway stop      Stop Gateway server")
            print("  /gateway restart   Restart Gateway server")
            print("  /agents            List Gateway agents")
            print("  /bindings          List Gateway bindings")
            print("  /memory            Show memory statistics")
            print("  /remember <content> Remember important info")
            print("  /distill [date]    Distill daily to @*.md")
            print("  /heartbeat         Show heartbeat status")
            print("  /cron              List cron jobs")
            print("  /queue             Show command queue status")
            print("  /skills            List discovered skills")
            print("  /bootstrap         Show bootstrap files")
            print("  /reload            Reload intelligence components")
            print("  /profiles          Show API profile status")
            print("  /simulate <reason> Simulate API failure")
            print("  /stats             Show resilience statistics")
            print("  /health            Show agent health status")
            print("  /help              Show this help")
            return True

        return False
