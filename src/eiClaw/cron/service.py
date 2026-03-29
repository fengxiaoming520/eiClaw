import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import concurrent.futures

from eiClaw.client import get_client
from eiClaw.concurrency.queue import CommandQueue
from eiClaw.config import get_config


# 标准车道名称 - 用于命令队列中标识定时任务专用车道
LANE_CRON = "cron"


class CronService:
    """Simple cron service that enqueues tasks to the cron lane.

    定时任务服务 - 后台计划任务调度器

    工作原理:
    - 从 CRON.json 加载任务配置
    - 每秒调用 cron_tick() 检查是否有到期任务
    - 将到期任务加入命令队列异步执行
    - 跟踪任务执行状态，失败5次后自动禁用

    与 HeartbeatRunner 的区别:
    - HeartbeatRunner: 读取 HEARTBEAT.md 指令，结合记忆/灵魂系统
    - CronService: 从 JSON 配置加载，支持多个独立任务

    架构:
        CronService (定时检查)
                |
                v
        cron_tick() -> 检查到期任务
                |
                v (任务到期)
        _enqueue_job() -> 加入 cron 车道
                |
                v
        _do_cron() -> 调用 LLM 执行任务
                |
                v
        _on_done() -> 更新状态/收集结果
    """

    def __init__(self, cron_file: Path, command_queue: CommandQueue) -> None:
        """初始化 Cron 服务

        参数:
            cron_file: CRON.json 配置文件路径
            command_queue: 命令队列，用于将任务加入车道执行
        """
        self.cron_file = cron_file  # CRON.json 文件路径
        self.command_queue = command_queue  # 命令队列
        self.jobs: list[dict[str, Any]] = []  # 任务列表
        self._output_queue: list[str] = []  # 输出结果队列
        self._queue_lock = threading.Lock()  # 线程安全锁
        
        # 初始化时加载任务
        self.load_jobs()

    def load_jobs(self) -> None:
        """从 CRON.json 加载定时任务

        解析 JSON 配置文件，提取任务信息并初始化每个任务的状态。
        只加载有效的任务(配置了 every_seconds > 0)

        CRON.json 格式:
        {
            "jobs": [
                {
                    "id": "唯一标识",
                    "name": "显示名称",
                    "enabled": true/false,
                    "schedule": {
                        "every_seconds": 3600  // 执行间隔(秒)
                    },
                    "payload": {
                        "message": "要执行的任务描述"
                    }
                }
            ]
        }
        """
        self.jobs.clear()
        
        # 检查文件是否存在
        if not self.cron_file.exists():
            return
        
        # 解析 JSON
        try:
            raw = json.loads(self.cron_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        
        now = time.time()
        
        # 遍历每个任务配置
        for jd in raw.get("jobs", []):
            sched = jd.get("schedule", {})
            every = sched.get("every_seconds", 0)
            
            # 跳过无效的任务(间隔 <= 0)
            if every <= 0:
                continue
            
            # 构建任务对象
            job = {
                "id": jd.get("id", ""),
                "name": jd.get("name", ""),
                "enabled": jd.get("enabled", True),
                "every_seconds": every,
                "payload": jd.get("payload", {}),
                "last_run_at": 0.0,  # 上次执行时间
                "next_run_at": now + every,  # 下次执行时间
                "consecutive_errors": 0,  # 连续错误计数
            }
            self.jobs.append(job)

    def cron_tick(self) -> None:
        """每秒调用的 tick 函数

        检查所有任务，将到期的任务加入队列执行。
        由外部定时调用(通常每秒一次)

        检查逻辑:
        1. 跳过未启用的任务
        2. 跳过未到期的任务
        3. 对到期任务调用 _enqueue_job
        """
        now = time.time()
        for job in self.jobs:
            # 跳过未启用的任务
            if not job["enabled"]:
                continue
            # 跳过未到期的任务
            if now < job["next_run_at"]:
                continue
            # 执行到期的任务
            self._enqueue_job(job, now)

    def _enqueue_job(self, job: dict[str, Any], now: float) -> None:
        """将定时任务加入命令队列

        参数:
            job: 任务字典
            now: 当前时间戳

        执行步骤:
        1. 提取任务类型（message 或 handler）
        2. 定义任务执行函数
        3. 加入命令队列
        4. 设置完成回调
        """
        payload = job["payload"]
        handler = payload.get("handler", "")
        message = payload.get("message", "")
        job_name = job["name"]

        # 定义完成回调
        def _on_done(f: concurrent.futures.Future, j: dict = job, n: str = job_name) -> None:
            """任务完成后的回调函数"""
            # 更新最后运行时间和下次运行时间
            j["last_run_at"] = time.time()
            j["next_run_at"] = time.time() + j["every_seconds"]
            
            try:
                result = f.result()
                j["consecutive_errors"] = 0  # 重置错误计数
                if result:
                    # 线程安全地添加到输出队列
                    with self._queue_lock:
                        self._output_queue.append(f"[{n}] {result}")
            except Exception as exc:
                # 增加错误计数
                j["consecutive_errors"] += 1
                with self._queue_lock:
                    self._output_queue.append(f"[{n}] error: {exc}")
                # 连续错误达到5次，禁用该任务
                if j["consecutive_errors"] >= 5:
                    j["enabled"] = False

        # Handler 类型任务 - 直接调用注册的处理函数
        if handler:
            def _do_handler_cron() -> str:
                """执行 handler 类型任务"""
                return self._execute_handler(handler, payload)
            
            future = self.command_queue.enqueue(LANE_CRON, _do_handler_cron)
            future.add_done_callback(_on_done)
            job["next_run_at"] = now + job["every_seconds"]
            return

        # Message 类型任务 - 调用 LLM 执行
        if not message:
            job["next_run_at"] = now + job["every_seconds"]
            return

        def _do_cron() -> str:
            """实际执行定时任务的函数"""
            config = get_config()
            client = get_client()
            
            # 构建系统提示词
            sys_prompt = (
                "You are performing a scheduled background task. Be concise. "
                f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
            )
            try:
                # 调用 LLM 执行任务
                response = client.chat.completions.create(
                    model=config.model_id,
                    max_tokens=2048,
                    messages=[{"role": "user", "content": sys_prompt}, {"role": "user", "content": message}],
                )
                # 提取文本内容
                return response.choices[0].message.content.strip()
            except Exception as exc:
                return f"[error: {exc}]"

        # 加入命令队列
        future = self.command_queue.enqueue(LANE_CRON, _do_cron)
        future.add_done_callback(_on_done)
        
        # 立即设置下次运行时间(避免重复执行)
        job["next_run_at"] = now + job["every_seconds"]
    
    def _execute_handler(self, handler: str, payload: dict[str, Any]) -> str:
        """执行 handler 类型任务
        
        目前支持：
        - memory_distill: 每日记忆提炼
        """
        if handler == "memory_distill":
            return self._do_memory_distill(payload)
        return f"[unknown handler: {handler}]"
    
    def _do_memory_distill(self, payload: dict[str, Any]) -> str:
        """执行每日记忆提炼任务"""
        from datetime import timedelta
        from eiClaw.memory.store import get_memory_store
        
        # 获取昨天日期
        date = payload.get("date")
        if date is None:
            date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
        
        try:
            store = get_memory_store()
            entries = store.load_daily(date)
            
            if not entries:
                return f"No daily entries found for {date}"
            
            # 构建提炼 prompt
            content_parts = []
            for entry in entries:
                ts = entry.get("ts", "")
                entry_type = entry.get("type", "unknown")
                content = entry.get("content", "")
                content_parts.append(f"[{ts}] ({entry_type}): {content}")
            
            combined_content = "\n\n".join(content_parts)
            
            from eiClaw.config import get_config
            client = get_client()
            
            prompt = f"""你是一个知识整理助手。请从以下每日记忆中提炼关键信息：

## 日期：{date}

## 原始内容
{combined_content}

## 提炼规则
请识别以下分类的信息：
1. identity: 用户身份、角色、工作相关信息
2. preference: 用户偏好、习惯、风格偏好
3. tech: 技术细节、代码、项目相关信息
4. memory: 其他值得记住的信息

## 输出格式
请严格按以下格式输出，每个分类下提炼 1-3 条最重要的信息：

[identity]
- 信息1

[preference]
- 信息1

[tech]
- 信息1

[memory]
- 信息1"""

            # 调用 LLM
            response = client.chat.completions.create(
                model=get_config().model_id,
                messages=[{"role": "user", "content": prompt}],
                temperature=0.3,
            )
            distilled = response.choices[0].message.content
            
            # 解析并追加到 @*.md
            files_updated = []
            current_category = None
            
            for line in distilled.split("\n"):
                line = line.strip()
                if line.startswith("[") and line.endswith("]"):
                    current_category = line[1:-1].lower()
                elif line.startswith("- ") and current_category:
                    content = line[2:].strip()
                    if content:
                        result = store.append_to_atomic(current_category, content)
                        if "Appended" in result:
                            files_updated.append(current_category)
            
            # 保存 summary
            store.write_memory(
                content=f"Daily summary:\n{distilled}",
                category="summary",
                entry_type="summary",
            )
            
            return f"Distilled to {len(set(files_updated))} files: {set(files_updated)}"
            
        except Exception as exc:
            return f"Distill failed: {exc}"

    def drain_output(self) -> list[str]:
        """获取所有排队的输出

        线程安全地获取并清空输出队列。
        用于主线程获取定时任务的执行结果。

        返回:
            输出字符串列表，格式: "[任务名] 结果内容"
        """
        with self._queue_lock:
            items = list(self._output_queue)
            self._output_queue.clear()
            return items

    def list_jobs(self) -> list[dict[str, Any]]:
        """列出所有定时任务的状态

        返回每个任务的详细信息，包括启用状态、错误计数、下次运行时间等。

        返回:
            任务信息列表，每个包含:
            - id: 任务唯一标识
            - name: 显示名称
            - enabled: 是否启用
            - every_seconds: 执行间隔(秒)
            - errors: 连续错误次数
            - last_run: 上次运行时间(ISO格式)
            - next_in: 距离下次运行的秒数
        """
        now = time.time()
        result = []
        for j in self.jobs:
            # 计算下次运行时间
            nxt = max(0.0, j["next_run_at"] - now) if j["next_run_at"] > 0 else None
            result.append({
                "id": j["id"],
                "name": j["name"],
                "enabled": j["enabled"],
                "every_seconds": j["every_seconds"],
                "errors": j["consecutive_errors"],
                "last_run": datetime.fromtimestamp(j["last_run_at"]).isoformat() if j["last_run_at"] > 0 else "never",
                "next_in": round(nxt) if nxt is not None else None,
            })
        return result
