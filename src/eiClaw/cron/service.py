# -*- coding: utf-8 -*-
from __future__ import absolute_import, annotations, print_function

"""
CronService - Enhanced Cron Service

Features:
1. Task timeout control
2. Hot reload config
3. Scheduled execution (at_time)
4. State persistence
5. Missfire compensation (misfire_grace_seconds)
6. Concurrency control (is_running flag)
"""

import json
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Optional

import concurrent.futures

from eiClaw.concurrency.queue import CommandQueue


# Standard lane name
LANE_CRON = "cron"


class ScheduleType(Enum):
    """Schedule type"""
    INTERVAL = "interval"      # Interval execution
    AT_TIME = "at_time"        # Specific time


@dataclass
class CronJob:
    """Cron job definition"""
    id: str
    name: str
    enabled: bool = True
    
    # Schedule config
    schedule_type: ScheduleType = ScheduleType.INTERVAL
    every_seconds: int = 3600  # Interval in seconds
    at_time: Optional[str] = None  # e.g. "09:00"
    
    # Job config
    timeout: float = 60.0  # Task timeout in seconds
    payload: dict = field(default_factory=dict)
    
    # Runtime state
    consecutive_errors: int = 0
    total_runs: int = 0
    total_successes: int = 0
    total_failures: int = 0
    last_run_at: float = 0.0
    next_run_at: float = 0.0
    last_result: Optional[str] = None
    last_error: Optional[str] = None
    
    # Concurrency control
    is_running: bool = False  # Whether the task is currently executing
    misfire_grace_seconds: float = 60.0  # Allowed delay tolerance in seconds
    
    @classmethod
    def from_config(cls, config: dict) -> "CronJob":
        """Create job from config dict"""
        schedule = config.get("schedule", {})
        
        if "at_time" in schedule:
            schedule_type = ScheduleType.AT_TIME
            every_seconds = 0
            at_time = schedule["at_time"]
        else:
            schedule_type = ScheduleType.INTERVAL
            every_seconds = schedule.get("every_seconds", 3600)
            at_time = None
        
        return cls(
            id=config.get("id", ""),
            name=config.get("name", ""),
            enabled=config.get("enabled", True),
            schedule_type=schedule_type,
            every_seconds=every_seconds,
            at_time=at_time,
            timeout=config.get("timeout", 60.0),
            payload=config.get("payload", {}),
            misfire_grace_seconds=config.get("misfire_grace_seconds", 60.0),
        )
    
    def calculate_next_run(self, now: float) -> float:
        """Calculate next run time"""
        if self.schedule_type == ScheduleType.INTERVAL:
            return now + self.every_seconds
        
        elif self.schedule_type == ScheduleType.AT_TIME:
            return self._calculate_at_time(now)
        
        else:
            return now + 3600  # Default 1 hour
    
    def _calculate_at_time(self, now: float) -> float:
        """Calculate next at_time (execute at specific time every day)"""
        if not self.at_time:
            return now + 86400  # Default tomorrow
        
        try:
            hour, minute = map(int, self.at_time.split(":"))
            
            now_dt = datetime.now()
            target_today = now_dt.replace(hour=hour, minute=minute, second=0, microsecond=0)
            target_ts = target_today.timestamp()
            
            if target_ts <= now:
                target_tomorrow = target_today + timedelta(days=1)
                return target_tomorrow.timestamp()
            
            return target_ts
        except (ValueError, OSError):
            return now + 86400


class CronService:
    """Enhanced Cron Service
    
    Features:
    1. Task timeout control - prevents tasks from blocking forever
    2. Hot reload config - auto reload when CRON.json changes
    3. Scheduled execution - supports at_time config (e.g. 9am daily)
    4. State persistence - saves to .cron_state.json
    5. Missfire compensation - handles delayed execution gracefully
    6. Concurrency control - prevents same task from running multiple times
    
    Usage:
    ```python
    from eiClaw.cron import CronService
    from eiClaw.concurrency import CommandQueue
    
    queue = CommandQueue()
    cron = CronService(Path("workspace/CRON.json"), queue)
    
    # Call every second in main loop
    while True:
        cron.cron_tick()
        time.sleep(1)
    ```
    """
    
    def __init__(
        self,
        cron_file: Path,
        command_queue: CommandQueue,
        auto_reload: bool = True,
        persist_state: bool = True,
    ) -> None:
        """Initialize Cron service
        
        Args:
            cron_file: CRON.json config file path
            command_queue: Command queue for lane execution
            auto_reload: Whether to auto reload config (default True)
            persist_state: Whether to persist task state (default True)
        """
        self.cron_file = cron_file
        self.command_queue = command_queue
        self.auto_reload = auto_reload
        self.persist_state = persist_state
        
        self.jobs = {}
        self._output_queue = []
        self._queue_lock = threading.Lock()
        
        # Concurrency control lock
        self._job_lock = threading.Lock()
        
        # Hot reload
        self._last_file_mtime = 0.0
        if auto_reload and cron_file.exists():
            self._last_file_mtime = cron_file.stat().st_mtime
        
        # Persistence
        self.state_file = cron_file.parent / ".cron_state.json"
        
        # Load config and state
        self._load_config()
        if persist_state:
            self._load_state()
    
    def _load_config(self) -> bool:
        """Load config file"""
        if not self.cron_file.exists():
            return False
        
        try:
            raw = json.loads(self.cron_file.read_text(encoding="utf-8"))
            new_jobs = {}
            now = time.time()
            
            for config in raw.get("jobs", []):
                job_id = config.get("id", "")
                if not job_id:
                    continue
                
                # Preserve existing job state
                if job_id in self.jobs:
                    job = CronJob.from_config(config)
                    old_job = self.jobs[job_id]
                    job.consecutive_errors = old_job.consecutive_errors
                    job.total_runs = old_job.total_runs
                    job.total_successes = old_job.total_successes
                    job.total_failures = old_job.total_failures
                    job.last_run_at = old_job.last_run_at
                    job.last_result = old_job.last_result
                    job.last_error = old_job.last_error
                    job.is_running = old_job.is_running  # Preserve running state
                else:
                    job = CronJob.from_config(config)
                
                # Calculate next run time
                job.next_run_at = job.calculate_next_run(now)
                new_jobs[job_id] = job
            
            self.jobs = new_jobs
            self._last_file_mtime = self.cron_file.stat().st_mtime
            return True
            
        except (json.JSONDecodeError, OSError) as e:
            print(f"[Cron] Config load failed: {e}")
            return False
    
    def _should_reload(self) -> bool:
        """Check if config needs reload"""
        if not self.auto_reload:
            return False
        if not self.cron_file.exists():
            return False
        
        mtime = self.cron_file.stat().st_mtime
        if mtime != self._last_file_mtime:
            self._last_file_mtime = mtime
            return True
        return False
    
    def _load_state(self) -> None:
        """Load persisted task state"""
        if not self.state_file.exists():
            return
        
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
            for job_id, job_state in state.get("jobs", {}).items():
                if job_id in self.jobs:
                    job = self.jobs[job_id]
                    job.consecutive_errors = job_state.get("consecutive_errors", 0)
                    job.total_runs = job_state.get("total_runs", 0)
                    job.total_successes = job_state.get("total_successes", 0)
                    job.total_failures = job_state.get("total_failures", 0)
                    job.last_run_at = job_state.get("last_run_at", 0.0)
                    job.last_result = job_state.get("last_result")
                    job.last_error = job_state.get("last_error")
        except (json.JSONDecodeError, OSError):
            pass
    
    def _save_state(self) -> None:
        """Save task state to file"""
        if not self.persist_state:
            return
        
        state = {
            "jobs": {
                job_id: {
                    "consecutive_errors": job.consecutive_errors,
                    "total_runs": job.total_runs,
                    "total_successes": job.total_successes,
                    "total_failures": job.total_failures,
                    "last_run_at": job.last_run_at,
                    "last_result": job.last_result,
                    "last_error": job.last_error,
                }
                for job_id, job in self.jobs.items()
            }
        }
        
        try:
            self.state_file.write_text(
                json.dumps(state, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )
        except OSError as e:
            print(f"[Cron] State save failed: {e}")
    
    def cron_tick(self) -> None:
        """Tick function called every second
        
        Improvements:
        1. Missfire compensation (trigger once on delay)
        2. Prevent concurrent execution of same task
        """
        # Check hot reload
        if self._should_reload():
            print("[Cron] Config file changed, reloading...")
            self._load_config()
        
        now = time.time()
        
        with self._job_lock:  # Thread-safe
            for job in self.jobs.values():
                if not job.enabled:
                    continue
                
                # Skip task that's already running
                if job.is_running:
                    continue
                
                # Calculate delay
                delay = now - job.next_run_at
                
                if delay < 0:
                    # Task not due yet, skip
                    continue
                
                # Check if delay exceeds grace period
                if delay > job.misfire_grace_seconds:
                    # Missfire: exceeded tolerance, skip this execution
                    print(f"[Cron] Task '{job.name}' missed by {delay:.0f}s, exceeded grace period {job.misfire_grace_seconds}s")
                    # Recalculate next run time
                    job.next_run_at = job.calculate_next_run(now)
                    continue
                
                # Missfire compensation: execute once with delay
                if delay > 0:
                    print(f"[Cron] Task '{job.name}' executing with {delay:.0f}s delay")
                
                # Mark as running
                job.is_running = True
                
                # Enqueue for execution
                self._enqueue_job(job, now)
                
                # Update next run time based on original schedule
                if job.schedule_type == ScheduleType.INTERVAL:
                    job.next_run_at = now + job.every_seconds
                else:
                    job.next_run_at = job.calculate_next_run(now)
    
    def _enqueue_job(self, job: CronJob, now: float) -> None:
        """Enqueue task to command queue
        
        Args:
            job: Job object
            now: Current timestamp
        """
        payload = job.payload
        handler = payload.get("handler", "")
        message = payload.get("message", "")
        
        # Callback function
        def on_done(f: concurrent.futures.Future, j: CronJob = job) -> None:
            self._handle_job_done(f, j)
        
        # Build task function
        if handler:
            def do_task() -> str:
                return self._execute_handler(handler, payload)
        elif message:
            def do_task() -> str:
                return self._execute_message(message)
        else:
            job.is_running = False
            return
        
        # Enqueue with timeout
        future = self.command_queue.enqueue(
            LANE_CRON,
            do_task,
            timeout=job.timeout
        )
        future.add_done_callback(on_done)
    
    def _execute_message(self, message: str) -> str:
        """Execute message task (call LLM)"""
        from datetime import datetime
        from eiClaw.client import get_client
        from eiClaw.config import get_config
        
        config = get_config()
        client = get_client()
        
        sys_prompt = (
            "You are performing a scheduled background task. Be concise. "
            f"Current time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
        )
        
        try:
            response = client.chat.completions.create(
                model=config.model_id,
                max_tokens=2048,
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": message}
                ],
            )
            return response.choices[0].message.content.strip()
        except Exception as exc:
            raise RuntimeError(f"LLM call failed: {exc}")
    
    def _execute_handler(self, handler: str, payload: dict) -> str:
        """Execute handler type task
        
        Currently supported:
        - memory_distill: Daily memory distillation
        - message: 消息队列模式（加入队列，由 Agent 处理）
        - shell: 执行 shell 命令
        """
        if handler == "memory_distill":
            from eiClaw.memory.store import get_memory_store
            date = payload.get("date")
            result = get_memory_store().distill(date)
            return result["message"]
        
        elif handler == "message":
            # 新增：消息队列模式
            from eiClaw.cron.message_queue import get_cron_queue
            
            message = payload.get("message", "")
            if not message:
                return "[error: message is required in payload]"
            
            # 获取 job 信息
            job_id = payload.get("job_id", "")
            job_name = payload.get("job_name", "")
            
            # 加入队列
            cron_queue = get_cron_queue()
            msg_id = cron_queue.enqueue(job_id, job_name, message)
            
            return f"[message queued: {msg_id}]"
        
        elif handler == "shell":
            # 新增：shell 命令模式
            import subprocess
            command = payload.get("command", "")
            if not command:
                return "[error: command is required in payload]"
            
            try:
                result = subprocess.run(
                    command,
                    shell=True,
                    capture_output=True,
                    encoding='utf-8',
                    timeout=payload.get("timeout", 60),
                )
                output = result.stdout or result.stderr or "[no output]"
                return output[:5000]  # 截断
            except Exception as exc:
                return f"[error: {exc}]"
        
        return f"[unknown handler: {handler}]"
    
    def _handle_job_done(self, f: concurrent.futures.Future, job: CronJob) -> None:
        """Handle task completion callback
        
        Args:
            f: Future object
            job: Job object
        """
        job.last_run_at = time.time()
        job.total_runs += 1
        
        # Clear running flag
        job.is_running = False
        
        try:
            result = f.result()
            job.last_result = result
            job.last_error = None
            job.consecutive_errors = 0
            job.total_successes += 1
            
            with self._queue_lock:
                self._output_queue.append(f"[{job.name}] {result}")
                
        except Exception as exc:
            job.last_error = str(exc)
            job.consecutive_errors += 1
            job.total_failures += 1
            
            error_msg = str(exc)
            if "TimeoutError" in error_msg or "timeout" in error_msg.lower():
                error_msg = f"Task timeout ({job.timeout}s)"
            
            with self._queue_lock:
                self._output_queue.append(f"[{job.name}] error: {error_msg}")
            
            if job.consecutive_errors >= 5:
                job.enabled = False
                print(f"[Cron] Task '{job.name}' failed 5 times consecutively, disabled")
        
        self._save_state()
    
    def drain_output(self) -> list:
        """Get all queued output
        
        Thread-safe get and clear output queue.
        
        Returns:
            List of output strings in format "[task_name] result_content"
        """
        with self._queue_lock:
            items = list(self._output_queue)
            self._output_queue.clear()
            return items
    
    def list_jobs(self) -> list:
        """List all cron jobs with status
        
        Returns:
            List of job info including enabled, error count, next run time, etc.
        """
        now = time.time()
        result = []
        
        for job in self.jobs.values():
            next_in = None
            if job.next_run_at > 0:
                diff = job.next_run_at - now
                next_in = round(max(0, diff))
            
            result.append({
                "id": job.id,
                "name": job.name,
                "enabled": job.enabled,
                "is_running": job.is_running,
                "schedule_type": job.schedule_type.value,
                "every_seconds": job.every_seconds,
                "at_time": job.at_time,
                "timeout": job.timeout,
                "misfire_grace_seconds": job.misfire_grace_seconds,
                "errors": job.consecutive_errors,
                "total_runs": job.total_runs,
                "successes": job.total_successes,
                "failures": job.total_failures,
                "last_run": (
                    datetime.fromtimestamp(job.last_run_at).isoformat()
                    if job.last_run_at > 0 else "never"
                ),
                "next_in": next_in,
                "last_result": (
                    job.last_result[:50] + "..." 
                    if job.last_result and len(job.last_result) > 50 
                    else job.last_result
                ) if job.last_result else None,
                "last_error": job.last_error,
            })
        
        return result
    
    def trigger_job(self, job_id: str) -> bool:
        """Manually trigger a job
        
        Args:
            job_id: Job ID
            
        Returns:
            Whether trigger was successful
        """
        if job_id not in self.jobs:
            return False
        
        job = self.jobs[job_id]
        if not job.enabled:
            return False
        
        with self._job_lock:
            if job.is_running:
                return False  # Already running
            job.is_running = True
            self._enqueue_job(job, time.time())
            job.next_run_at = job.calculate_next_run(time.time())
        return True
    
    def enable_job(self, job_id: str) -> bool:
        """Enable a job
        
        Args:
            job_id: Job ID
            
        Returns:
            Whether successful
        """
        if job_id in self.jobs:
            self.jobs[job_id].enabled = True
            self._save_state()
            return True
        return False
    
    def disable_job(self, job_id: str) -> bool:
        """Disable a job
        
        Args:
            job_id: Job ID
            
        Returns:
            Whether successful
        """
        if job_id in self.jobs:
            self.jobs[job_id].enabled = False
            self._save_state()
            return True
        return False
    
    def get_stats(self) -> dict:
        """Get Cron service statistics
        
        Returns:
            Statistics dict
        """
        total_jobs = len(self.jobs)
        enabled_jobs = sum(1 for j in self.jobs.values() if j.enabled)
        running_jobs = sum(1 for j in self.jobs.values() if j.is_running)
        total_runs = sum(j.total_runs for j in self.jobs.values())
        total_successes = sum(j.total_successes for j in self.jobs.values())
        total_failures = sum(j.total_failures for j in self.jobs.values())
        
        return {
            "total_jobs": total_jobs,
            "enabled_jobs": enabled_jobs,
            "disabled_jobs": total_jobs - enabled_jobs,
            "running_jobs": running_jobs,
            "total_runs": total_runs,
            "total_successes": total_successes,
            "total_failures": total_failures,
            "success_rate": (
                round(total_successes / total_runs * 100, 2) 
                if total_runs > 0 else 0
            ),
        }
