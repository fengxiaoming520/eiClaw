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
"""

import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import concurrent.futures

from eiClaw.client import get_client
from eiClaw.concurrency.queue import CommandQueue
from eiClaw.config import get_config
from eiClaw.intelligence.prompt import build_system_prompt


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
        active_hours: tuple[int, int] = (9, 22),
    ) -> None:
        """初始化心跳运行器

        参数:
            workspace: 工作区目录路径，用于定位 HEARTBEAT.md 等配置文件
            command_queue: 命令队列，用于将心跳任务加入车道执行
            interval: 心跳执行间隔时间(秒)，默认 1800 秒(30分钟)
            active_hours: 活跃时间范围(小时)，默认 9:00-22:00
        """
        self.workspace = workspace
        # HEARTBEAT.md 文件路径，包含心跳任务的指令
        self.heartbeat_path = workspace / "HEARTBEAT.md"
        self.command_queue = command_queue
        self.interval = interval  # 心跳间隔(秒)
        self.active_hours = active_hours  # 活跃时间范围(小时)
        self.last_run_at: float = 0.0  # 上次执行时间戳
        self._stopped: bool = False  # 停止标志
        self._thread: threading.Thread | None = None  # 后台线程
        self._output_queue: list[str] = []  # 输出结果队列
        self._queue_lock = threading.Lock()  # 线程安全锁
        self._last_output: str = ""  # 上次输出，用于去重

    def should_run(self) -> tuple[bool, str]:
        """检查运行前置条件

        在执行心跳任务前检查多个条件:
        1. HEARTBEAT.md 文件必须存在
        2. HEARTBEAT.md 内容不能为空
        3. 距离上次执行必须超过指定间隔
        4. 当前时间必须在活跃时间范围内

        返回:
            (是否应该运行, 原因说明)
            - (True, "all checks passed") 表示所有检查通过
            - (False, 具体失败原因) 表示某个条件不满足
        """
        # 检查 HEARTBEAT.md 是否存在
        if not self.heartbeat_path.exists():
            return False, "HEARTBEAT.md not found"
        # 检查 HEARTBEAT.md 是否为空
        if not self.heartbeat_path.read_text(encoding="utf-8").strip():
            return False, "HEARTBEAT.md is empty"
        
        # 检查时间间隔 - 距离上次执行是否超过 interval
        now = time.time()
        elapsed = now - self.last_run_at
        if elapsed < self.interval:
            return False, f"interval not elapsed ({self.interval - elapsed:.0f}s remaining)"
        
        # 检查活跃时间 - 当前小时是否在指定范围内
        hour = datetime.now().hour
        s, e = self.active_hours
        # 处理跨午夜的情况(如 22:00-06:00)
        in_hours = (s <= hour < e) if s <= e else not (e <= hour < s)
        if not in_hours:
            return False, f"outside active hours ({s}:00-{e}:00)"
        
        return True, "all checks passed"

    def _build_heartbeat_prompt(self) -> tuple[str, str]:
        """构建心跳提示词

        从 HEARTBEAT.md 读取指令，结合记忆系统和灵魂系统构建完整的提示词。

        返回:
            (用户指令, 系统提示词)
            - 用户指令: 直接来自 HEARTBEAT.md 的任务描述
            - 系统提示词: 包含记忆上下文和灵魂人格的完整系统提示
        """
        from eiClaw.intelligence.soul import SoulSystem
        from eiClaw.memory.store import get_memory_store

        # 读取心跳指令
        instructions = self.heartbeat_path.read_text(encoding="utf-8").strip()
        
        # 获取长期记忆
        memory = get_memory_store()
        mem = memory.load_evergreen()
        
        # 构建额外上下文
        extra = ""
        if mem:
            extra = f"## Known Context\n\n{mem}\n\n"
        # 添加当前时间
        extra += f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"

        # 构建灵魂系统提示词
        soul = SoulSystem(self.workspace)
        return instructions, soul.build_system_prompt(extra)

    def _parse_response(self, response: str) -> str | None:
        """解析心跳响应

        检查响应中是否包含 HEARTBEAT_OK 标记，该标记表示任务执行成功。

        参数:
            response: LLM 返回的响应文本

        返回:
            解析后的文本，如果响应为空或无效返回 None
        """
        # 检查是否包含成功标记 HEARTBEAT_OK
        if "HEARTBEAT_OK" in response:
            # 移除标记后返回，如果内容太少则返回 None
            stripped = response.replace("HEARTBEAT_OK", "").strip()
            return stripped if len(stripped) > 5 else None
        # 否则返回去除首尾空白后的内容
        return response.strip() or None

    def heartbeat_tick(self) -> None:
        """执行一次心跳 tick

        这是心跳任务的主执行逻辑:
        1. 首先检查前置条件是否满足
        2. 检查心跳车道是否空闲(非阻塞)
        3. 构建提示词并调用 LLM 执行任务
        4. 通过回调函数收集执行结果

        注意: 如果车道已有活跃任务，本次 tick 会被跳过
        """
        # 步骤1: 检查前置条件
        ok, reason = self.should_run()
        if not ok:
            return

        # 步骤2: 检查车道是否空闲
        lane = self.command_queue.get_or_create_lane(LANE_HEARTBEAT)
        stats = lane.stats()
        if stats["active"] > 0:  # 车道忙碌，跳过本次
            return

        # 步骤3: 定义实际执行任务(闭包)
        def _do_heartbeat() -> str | None:
            """实际执行心跳任务的函数，将被加入命令队列"""
            instructions, sys_prompt = self._build_heartbeat_prompt()
            if not instructions:
                return None
            
            config = get_config()
            client = get_client()
            try:
                # 调用 LLM 执行心跳任务
                response = client.chat.completions.create(
                    model=config.model_id,
                    max_tokens=2048,
                    messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": instructions}],
                )
                # 提取文本内容
                return response.choices[0].message.content.strip()
            except Exception as exc:
                return f"[agent error: {exc}]"

        # 步骤4: 加入命令队列
        future = self.command_queue.enqueue(LANE_HEARTBEAT, _do_heartbeat)

        # 步骤5: 定义完成回调 - 收集结果
        def _on_done(f: concurrent.futures.Future) -> None:
            """任务完成后的回调函数"""
            self.last_run_at = time.time()  # 更新最后运行时间
            try:
                meaningful = f.result()
                if meaningful is None:
                    return
                # 避免重复输出相同内容
                if meaningful.strip() == self._last_output:
                    return
                self._last_output = meaningful.strip()
                # 线程安全地添加到输出队列
                with self._queue_lock:
                    self._output_queue.append(meaningful)
            except Exception as exc:
                with self._queue_lock:
                    self._output_queue.append(f"[heartbeat error: {exc}]")

        # 绑定回调到 Future
        future.add_done_callback(_on_done)

    def _loop(self) -> None:
        """主心跳循环

        在后台线程中无限循环:
        1. 尝试执行一次心跳 tick
        2. 无论成功失败，都等待 1 秒后继续
        3. 直到 _stopped 被设置为 True
        """
        while not self._stopped:
            try:
                self.heartbeat_tick()
            except Exception:
                pass  # 忽略异常，继续运行
            time.sleep(1.0)

    def start(self) -> None:
        """启动心跳运行器

        创建一个守护线程来运行心跳循环。
        如果已经启动过，则什么都不做。
        """
        if self._thread is not None:
            return
        self._stopped = False
        # 创建守护线程，名称为 "heartbeat-timer"
        self._thread = threading.Thread(target=self._loop, daemon=True, name="heartbeat-timer")
        self._thread.start()

    def stop(self) -> None:
        """停止心跳运行器

        设置停止标志并等待线程结束。
        最多等待 3 秒超时。
        """
        self._stopped = True
        if self._thread:
            self._thread.join(timeout=3.0)
            self._thread = None

    def drain_output(self) -> list[str]:
        """获取所有排队的输出

        线程安全地获取并清空输出队列。
        用于主线程获取心跳任务的执行结果。

        返回:
            输出字符串列表
        """
        with self._queue_lock:
            items = list(self._output_queue)
            self._output_queue.clear()
            return items

    def status(self) -> dict[str, Any]:
        """获取心跳状态

        返回当前心跳运行器的详细状态信息。

        返回:
            包含以下字段的字典:
            - enabled: HEARTBEAT.md 是否存在
            - should_run: 当前是否应该运行
            - reason: 不应该运行的原因
            - last_run: 上次运行时间(ISO 格式)
            - next_in: 距离下次运行的秒数
            - interval: 配置的心跳间隔
            - active_hours: 活跃时间范围
            - queue_size: 输出队列大小
        """
        now = time.time()
        elapsed = now - self.last_run_at if self.last_run_at > 0 else None
        next_in = max(0.0, self.interval - elapsed) if elapsed is not None else self.interval
        ok, reason = self.should_run()
        with self._queue_lock:
            qsize = len(self._output_queue)
        return {
            "enabled": self.heartbeat_path.exists(),
            "should_run": ok,
            "reason": reason,
            "last_run": datetime.fromtimestamp(self.last_run_at).isoformat() if self.last_run_at > 0 else "never",
            "next_in": f"{round(next_in)}s",
            "interval": f"{self.interval}s",
            "active_hours": f"{self.active_hours[0]}:00-{self.active_hours[1]}:00",
            "queue_size": qsize,
        }
