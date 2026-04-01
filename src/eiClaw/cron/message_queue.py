# -*- coding: utf-8 -*-
"""
CronMessageQueue - Cron 消息队列

功能：
- 存储待处理的定时任务消息
- 持久化到文件系统
- 线程安全
"""

import json
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional


@dataclass
class CronMessage:
    """定时任务消息"""
    id: str
    job_id: str
    job_name: str
    text: str  # Agent 需要处理的文本
    created_at: str
    priority: int = 0
    
    @classmethod
    def create(cls, job_id: str, job_name: str, text: str, priority: int = 0) -> "CronMessage":
        return cls(
            id=uuid.uuid4().hex[:12],
            job_id=job_id,
            job_name=job_name,
            text=text,
            created_at=datetime.now(timezone.utc).isoformat(),
            priority=priority,
        )
    
    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "job_id": self.job_id,
            "job_name": self.job_name,
            "text": self.text,
            "created_at": self.created_at,
            "priority": self.priority,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "CronMessage":
        return cls(**data)


class CronMessageQueue:
    """Cron 消息队列 - 线程安全实现"""
    
    def __init__(self, queue_dir: Path):
        self.queue_dir = queue_dir
        self.queue_dir.mkdir(parents=True, exist_ok=True)
        self._queue_file = queue_dir / "cron_messages.jsonl"
        self._lock = threading.Lock()
    
    def enqueue(self, job_id: str, job_name: str, text: str, priority: int = 0) -> str:
        """将消息加入队列
        
        Args:
            job_id: 定时任务 ID
            job_name: 定时任务名称
            text: Agent 需要处理的文本
            priority: 优先级（越大越优先）
            
        Returns:
            消息 ID
        """
        msg = CronMessage.create(job_id, job_name, text, priority)
        
        with self._lock:
            with open(self._queue_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(msg.to_dict(), ensure_ascii=False) + "\n")
        
        print(f"[CronQueue] Message queued: {job_name}")
        return msg.id
    
    def dequeue(self) -> Optional[CronMessage]:
        """取出最早的消息（FIFO）"""
        with self._lock:
            if not self._queue_file.exists():
                return None
            
            lines = []
            for line in self._queue_file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    lines.append(line)
            
            if not lines:
                return None
            
            # 取最早的一条
            msg_data = json.loads(lines[0])
            
            # 从队列中移除（重写文件）
            if len(lines) > 1:
                self._queue_file.write_text(
                    "\n".join(lines[1:]) + "\n",
                    encoding="utf-8"
                )
            else:
                self._queue_file.write_text("", encoding="utf-8")
            
            return CronMessage.from_dict(msg_data)
    
    def peek(self) -> Optional[CronMessage]:
        """查看队首消息但不移除"""
        with self._lock:
            if not self._queue_file.exists():
                return None
            lines = self._queue_file.read_text(encoding="utf-8").splitlines()
            if not lines or not lines[0].strip():
                return None
            return CronMessage.from_dict(json.loads(lines[0]))
    
    def size(self) -> int:
        """队列中消息数量"""
        with self._lock:
            if not self._queue_file.exists():
                return 0
            lines = self._queue_file.read_text(encoding="utf-8").splitlines()
            return sum(1 for line in lines if line.strip())
    
    def clear(self) -> int:
        """清空队列"""
        with self._lock:
            if not self._queue_file.exists():
                return 0
            count = self.size()
            self._queue_file.write_text("", encoding="utf-8")
            return count


# 全局单例
_cron_queue: Optional[CronMessageQueue] = None


def get_cron_queue(queue_dir: Optional[Path] = None) -> CronMessageQueue:
    """获取全局 Cron 消息队列实例"""
    global _cron_queue
    if _cron_queue is None:
        from eiClaw.config import get_config
        config = get_config()
        if queue_dir is None:
            queue_dir = config.workspace_dir / "cron-queue"
        _cron_queue = CronMessageQueue(queue_dir)
    return _cron_queue


def reset_cron_queue() -> None:
    """重置队列（用于测试）"""
    global _cron_queue
    _cron_queue = None
