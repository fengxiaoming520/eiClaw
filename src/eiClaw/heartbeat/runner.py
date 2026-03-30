# -*- coding: utf-8 -*-
"""
Heartbeat runner - proactive background agent tasks.

心跳运行器 - 主动型后台智能体任务

这个模块实现了 Agent 的"心跳"功能，使其能够在后台主动执行任务，
而不需要等待用户输入。类似于生物的"心跳"，这个后台任务会定期检查
是否需要执行某些操作。

主要功能:
1. 定时检查是否应该运行心跳任务
2. 在指定的时间间隔和活跃时间内执行
3. 将任务加入命令队列执行
4. 收集并输出执行结果
5. 执行超时控制
6. HEARTBEAT.md 热重载支持
7. 失败重试机制
"""

import concurrent.futures
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional, Tuple

from eiClaw.client import get_client
from eiClaw.concurrency.queue import CommandQueue
from eiClaw.config import get_config


# 标准车道名称 - 用于命令队列中标识心跳任务专用车道
LANE_HEARTBEAT = "heartbeat"


class HeartbeatRunner:
    """Background heartbeat that enqueues work to the heartbeat lane.

    心跳运行器 - 后台心跳任务调度器

    工作原理:
    - 继承自 threading.Thread 的守护线程，定期检查是否应该执行心跳任务
    - 每次 tick 检查前置条件(HEARTBEAT.md 存在、非空、时间间隔、活跃时间)
    - 如果心跳车道已经有活跃工作，则跳过该次 tick(非阻塞语义)
    - 满足条件时，将任务加入命令队列异步执行

    架构:
        HeartbeatRunner (定时检查)
                |
                v
        should_run() -> 前置条件检查
                |
                v (条件满足且车道空闲)
        CommandQueue.enqueue() -> 加入心跳车道
                |
                v
        _do_heartbeat() -> 调用 LLM 执行任务
                |
                v
        _on_done() -> 收集结果到输出队列
    """

    def __init__(
        self,
        workspace: Path,
        command_queue: CommandQueue,
        interval: float = 1800.0,
        active_hours: Tuple[int, int] = (9, 22),
        heartbeat_timeout: float = 60.0,
        max_retries: int = 3,
        retry_delay: float = 60.0,
    ) -> None:
        """初始化心跳运行器

        参数:
            workspace: 工作区目录路径，用于定位 HEARTBEAT.md 等配置文件
            command_queue: 命令队列，用于将心跳任务加入车道执行
            interval: 心跳执行间隔时间(秒)，默认 1800 秒(30分钟)
            active_hours: 活跃时间范围(小时)，默认 9:00-22:00
            heartbeat_timeout: 单次心跳执行超时时间(秒)，默认 60 秒
            max_retries: 连续失败重试次数，默认 3 次
            retry_delay: 重试前等待时间(秒)，默认 60 秒
        """
        self.workspace = workspace
        self.heartbeat_path = workspace / "HEARTBEAT.md"
        self.command_queue = command_queue
        self.interval = interval
        self.active_hours = active_hours
        self.heartbeat_timeout = heartbeat_timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        
        self.last_run_at: float = 0.0
        self._stopped: bool = False
        self._thread: Optional[threading.Thread] = None
        self._output_queue = []
        self._queue_lock = threading.Lock()
        self._last_output: str = ""
        
        # 热重载缓存
        self._content_cache: str = ""
        self._content_mtime: float = 0.0
        
        # 失败重试
        self._consecutive_errors: int = 0
        self._retry_scheduled: bool = False
        
        # 统计
        self.total_runs: int = 0
        self.total_errors: int = 0

    def _get_instructions(self) -> Optional[str]:
        """获取心跳指令（带缓存和热重载）

        检查 HEARTBEAT.md 是否被修改，如果是则重新读取。
        
        返回:
            指令内容，文件不存在或为空则返回 None
        """
        if not self.heartbeat_path.exists():
            return None
        
        mtime = self.heartbeat_path.stat().st_mtime
        
        # 检查文件是否被修改
        if mtime != self._content_mtime:
            content = self.heartbeat_path.read_text(encoding="utf-8")
            self._content_cache = content.strip()
            self._content_mtime = mtime
            print(f"[Heartbeat] HEARTBEAT.md reloaded ({len(content)} bytes)")
        
        return self._content_cache if self._content_cache else None

    def should_run(self) -> Tuple[bool, str]:
        """检查运行前置条件

        在执行心跳任务前检查多个条件:
        1. HEARTBEAT.md 文件必须存在
        2. HEARTBEAT.md 内容不能为空
        3. 距离上次执行必须超过指定间隔
        4. 当前时间必须在活跃时间范围内
        5. 没有超过最大重试次数

        返回:
            (是否应该运行, 原因说明)
        """
        # 检查重试是否被禁止
        if self._consecutive_errors >= self.max_retries and not self._retry_scheduled:
            return False, f"max retries reached ({self._consecutive_errors}/{self.max_retries})"
        
        # 检查 HEARTBEAT.md
        instructions = self._get_instructions()
        if instructions is None:
            return False, "HEARTBEAT.md not found"
        if not instructions:
            return False, "HEARTBEAT.md is empty"
        
        # 检查时间间隔
        now = time.time()
        elapsed = now - self.last_run_at
        if elapsed < self.interval and not self._retry_scheduled:
            return False, f"interval not elapsed ({self.interval - elapsed:.0f}s remaining)"
        
        # 检查活跃时间
        hour = datetime.now().hour
        s, e = self.active_hours
        in_hours = (s <= hour < e) if s <= e else not (e <= hour < s)
        if not in_hours:
            return False, f"outside active hours ({s}:00-{e}:00)"
        
        return True, "all checks passed"

    def _build_heartbeat_prompt(self) -> Tuple[str, str]:
        """构建心跳提示词

        从 HEARTBEAT.md 读取指令，结合记忆系统和灵魂系统构建完整的提示词。

        返回:
            (用户指令, 系统提示词)
        """
        from eiClaw.intelligence.soul import SoulSystem
        from eiClaw.memory.store import get_memory_store

        instructions = self._get_instructions() or ""
        
        # 获取长期记忆
        memory = get_memory_store()
        mem = memory.load_evergreen()
        
        # 构建额外上下文
        extra = ""
        if mem:
            extra = f"## Known Context\n\n{mem}\n\n"
        extra += f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"

        # 构建灵魂系统提示词
        soul = SoulSystem(self.workspace)
        return instructions, soul.build_system_prompt(extra)

    def _parse_response(self, response: str) -> Optional[str]:
        """解析心跳响应

        检查响应中是否包含 HEARTBEAT_OK 标记。
        """
        if "HEARTBEAT_OK" in response:
            stripped = response.replace("HEARTBEAT_OK", "").strip()
            return stripped if len(stripped) > 5 else None
        return response.strip() or None

    def heartbeat_tick(self) -> None:
        """执行一次心跳 tick

        这是心跳任务的主执行逻辑:
        1. 首先检查前置条件是否满足
        2. 检查心跳车道是否空闲(非阻塞)
        3. 构建提示词并调用 LLM 执行任务
        4. 通过回调函数收集执行结果
        """
        # 步骤1: 检查前置条件
        ok, reason = self.should_run()
        if not ok:
            return

        # 步骤2: 检查车道是否空闲
        lane = self.command_queue.get_or_create_lane(LANE_HEARTBEAT)
        stats = lane.stats()
        if stats["active"] > 0:
            return

        # 步骤3: 定义实际执行任务(闭包)
        def _do_heartbeat() -> str:
            """实际执行心跳任务的函数，带超时控制"""
            instructions, sys_prompt = self._build_heartbeat_prompt()
            if not instructions:
                return ""
            
            config = get_config()
            client = get_client()
            
            def call_llm():
                response = client.chat.completions.create(
                    model=config.model_id,
                    max_tokens=2048,
                    messages=[
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": instructions}
                    ],
                )
                return response.choices[0].message.content.strip()
            
            # 使用线程池 + 超时控制
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(call_llm)
                try:
                    return future.result(timeout=self.heartbeat_timeout)
                except concurrent.futures.TimeoutError:
                    return "[heartbeat timeout after {}s]".format(self.heartbeat_timeout)
                except Exception as exc:
                    return f"[agent error: {exc}]"

        # 步骤4: 加入命令队列
        future = self.command_queue.enqueue(LANE_HEARTBEAT, _do_heartbeat)

        # 步骤5: 定义完成回调
        def _on_done(f: concurrent.futures.Future) -> None:
            """任务完成后的回调函数"""
            self.last_run_at = time.time()
            self.total_runs += 1
            
            try:
                meaningful = f.result()
                self._consecutive_errors = 0
                self._retry_scheduled = False
                
                if meaningful is None or meaningful == "":
                    return
                
                # 避免重复输出
                if meaningful.strip() == self._last_output:
                    return
                self._last_output = meaningful.strip()
                
                with self._queue_lock:
                    self._output_queue.append(meaningful)
                    
            except Exception as exc:
                self.total_errors += 1
                self._consecutive_errors += 1
                error_msg = str(exc)
                
                with self._queue_lock:
                    self._output_queue.append(f"[heartbeat error: {error_msg}]")
                
                # 如果连续失败次数小于上限，安排重试
                if self._consecutive_errors < self.max_retries:
                    self.last_run_at = time.time() - self.interval + self.retry_delay
                    self._retry_scheduled = True
                    print(f"[Heartbeat] Retry scheduled in {self.retry_delay}s ({self._consecutive_errors}/{self.max_retries})")
                else:
                    print(f"[Heartbeat] Max retries reached ({self.max_retries}), disabling for this interval")

        future.add_done_callback(_on_done)

    def _loop(self) -> None:
        """主心跳循环"""
        while not self._stopped:
            try:
                self.heartbeat_tick()
            except Exception:
                pass
            time.sleep(1.0)

    def start(self) -> None:
        """启动心跳运行器"""
        if self._thread is not None:
            return
        self._stopped = False
        self._thread = threading.Thread(target=self._loop, daemon=True, name="heartbeat-timer")
        self._thread.start()

    def stop(self) -> None:
        """停止心跳运行器"""
        self._stopped = True
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None

    def drain_output(self) -> list:
        """获取所有排队的输出"""
        with self._queue_lock:
            items = list(self._output_queue)
            self._output_queue.clear()
            return items

    def reset_errors(self) -> None:
        """重置错误计数，用于手动恢复心跳"""
        self._consecutive_errors = 0
        self._retry_scheduled = False
        print("[Heartbeat] Error count reset, heartbeat re-enabled")

    def status(self) -> dict:
        """获取心跳状态"""
        now = time.time()
        elapsed = now - self.last_run_at if self.last_run_at > 0 else None
        next_in = max(0.0, self.interval - elapsed) if elapsed is not None else self.interval
        ok, reason = self.should_run()
        with self._queue_lock:
            qsize = len(self._output_queue)
        
        success_rate = 0.0
        if self.total_runs > 0:
            success_rate = round((self.total_runs - self.total_errors) / self.total_runs * 100, 1)
        
        return {
            "enabled": self.heartbeat_path.exists(),
            "should_run": ok,
            "reason": reason,
            "last_run": datetime.fromtimestamp(self.last_run_at).isoformat() if self.last_run_at > 0 else "never",
            "next_in": f"{round(next_in)}s",
            "interval": f"{self.interval}s",
            "active_hours": f"{self.active_hours[0]}:00-{self.active_hours[1]}:00",
            "heartbeat_timeout": f"{self.heartbeat_timeout}s",
            "max_retries": self.max_retries,
            "consecutive_errors": self._consecutive_errors,
            "retry_scheduled": self._retry_scheduled,
            "queue_size": qsize,
            "total_runs": self.total_runs,
            "total_errors": self.total_errors,
            "success_rate": f"{success_rate}%",
        }
