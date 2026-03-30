# -*- coding: utf-8 -*-
"""
Session Store - 会话管理和持久化。

支持：
- 会话持久化（JSONL 格式）
- 增强元数据（标签、摘要、渠道等）
- 热重载：索引文件修改后自动重新加载
- 并发安全：所有读写操作都受锁保护
"""

import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from typing import Any, Optional

from eiClaw.config import get_config


class SessionStore:
    """Manage agent session persistence with JSONL storage.
    
    支持：
    - 会话持久化（JSONL 格式）
    - 增强的会话元数据
    - 热重载：索引文件修改后自动重新加载
    - 并发安全：所有读写操作都受锁保护
    """
    
    def __init__(self, agent_id: str = "default", workspace_dir: Optional[Path] = None):
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.agent_id = agent_id
        self.base_dir = workspace_dir / ".sessions" / "agents" / agent_id / "sessions"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.base_dir.parent / "sessions.json"
        
        # 并发安全
        self._write_lock = Lock()
        self._index_lock = Lock()
        
        # 热重载缓存
        self._index_mtime: float = 0.0
        self._index: dict[str, dict] = self._load_index()
        
        self.current_session_id: str | None = None
    
    def _check_index_hot_reload(self) -> None:
        """检查并热重载索引文件"""
        if self.index_path.exists():
            try:
                mtime = self.index_path.stat().st_mtime
                if mtime != self._index_mtime:
                    self._index = self._load_index()
                    self._index_mtime = mtime
                    print(f"[Session] Index reloaded ({len(self._index)} sessions)")
            except Exception:
                pass

    def _load_index(self) -> dict[str, dict]:
        """加载索引，自动补全缺失的字段。"""
        if self.index_path.exists():
            try:
                index = json.loads(self.index_path.read_text(encoding="utf-8"))
                # 补全缺失的字段（向后兼容）
                for sid, meta in index.items():
                    for key, default in self._default_meta().items():
                        if key not in meta:
                            meta[key] = default
                # 更新 mtime
                self._index_mtime = self.index_path.stat().st_mtime
                return index
            except (json.JSONDecodeError, OSError):
                return {}
        return {}
 
    def _save_index(self) -> None:
        """保存索引（线程安全）"""
        with self._index_lock:
            self.index_path.write_text(
                json.dumps(self._index, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            self._index_mtime = self.index_path.stat().st_mtime
    
    @staticmethod
    def _default_meta() -> dict:
        """返回默认元数据字段。"""
        return {
            "label": "",
            "created_at": "",
            "last_active": "",
            "message_count": 0,
            "summary": "",
            "tags": [],
            "user_id": "default",
            "channel": "cli",
            "status": "active",
            "first_message": "",
            "last_message": "",
        }

    def _session_path(self, session_id: str) -> Path:
        return self.base_dir / f"{session_id}.jsonl"

    def create_session(self, label: str = "", **kwargs) -> str:
        """Create a new session with extended metadata.
        
        Args:
            label: 会话标签
            **kwargs: 可选字段 (tags, user_id, channel, summary)
        """
        session_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        
        # 构建元数据
        meta = self._default_meta()
        meta.update({
            "label": label,
            "created_at": now,
            "last_active": now,
            "tags": kwargs.get("tags", []),
            "user_id": kwargs.get("user_id", "default"),
            "channel": kwargs.get("channel", "cli"),
            "summary": kwargs.get("summary", ""),
        })
        
        with self._index_lock:
            self._index[session_id] = meta
            self._save_index()
        
        self._session_path(session_id).touch()
        self.current_session_id = session_id
        return session_id

    def load_session(self, session_id: str) -> list[dict]:
        """Load a session and rebuild messages[] from JSONL."""
        self._check_index_hot_reload()
        
        path = self._session_path(session_id)
        if not path.exists():
            return []
        self.current_session_id = session_id
        return self._rebuild_history(path)

    def save_turn(self, role: str, content: Any) -> None:
        """Save a turn to the current session."""
        if not self.current_session_id:
            return
        self.append_transcript(self.current_session_id, {
            "type": role,
            "content": content,
            "ts": time.time(),
        })
    
    def save_tool_calls(self, tool_calls: list[dict]) -> None:
        if not self.current_session_id or not tool_calls:
            return
        
        # 确保存储完整格式，包含 id, type, function.name, function.arguments
        validated_calls = []
        for call in tool_calls:
            validated_calls.append({
                "id": call.get("id"),
                "type": call.get("type", "function"),
                "function": {
                    "name": call["function"]["name"],
                    "arguments": call["function"]["arguments"]  # JSON 字符串
                }
            })
        
        self.append_transcript(self.current_session_id, {
            "type": "tool_calls",
            "tool_calls": validated_calls,
            "ts": time.time(),
        })

    def save_tool_output(self, tool_call_id: str, content: str) -> None:
        """Save tool execution result."""
        if not self.current_session_id:
            return
        
        self.append_transcript(self.current_session_id, {
            "type": "tool_output",
            "tool_call_id": tool_call_id,
            "output": content,
            "ts": time.time(),
        })

    def append_transcript(self, session_id: str, record: dict) -> None:
        """Append a record to the session JSONL file（线程安全）。"""
        path = self._session_path(session_id)
        
        # 写入 JSONL
        with self._write_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        
        # 更新索引
        with self._index_lock:
            if session_id in self._index:
                self._index[session_id]["last_active"] = (
                    datetime.now(timezone.utc).isoformat()
                )
                self._index[session_id]["message_count"] += 1
                
                msg_type = record.get("type", "")
                msg_content = str(record.get("content", ""))
                
                # 更新 first_message（仅在第一条用户消息时）
                if (self._index[session_id]["message_count"] == 1 and msg_type == "user"):
                    self._index[session_id]["first_message"] = msg_content[:100]
                
                # 更新 last_message（仅用户消息）
                if msg_type == "user":
                    self._index[session_id]["last_message"] = msg_content[:100]
                
                self._save_index()

    def _rebuild_history(self, path: Path) -> list[dict]:
        """Rebuild API format messages[] from JSONL."""
        messages: list[dict] = []
        lines = path.read_text(encoding="utf-8").strip().split("\n")

        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue

            rtype = record.get("type")

            if rtype == "user":
                messages.append({
                    "role": "user",
                    "content": record["content"],
                })

            elif rtype == "assistant":
                messages.append({
                    "role": "assistant",
                    "content": record["content"],
                })

            elif rtype == "tool_calls":
                messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": record["tool_calls"],
                })

            elif rtype == "tool_output":
                messages.append({
                    "role": "tool",
                    "tool_call_id": record["tool_call_id"],
                    "content": record["output"],
                })

        return messages

    def list_sessions(self) -> list[tuple[str, dict]]:
        """List all sessions, sorted by last active（带热重载）。"""
        self._check_index_hot_reload()
        items = list(self._index.items())
        items.sort(key=lambda x: x[1].get("last_active", ""), reverse=True)
        return items
    
    def list_active_sessions(self) -> list[tuple[str, dict]]:
        """List active sessions only."""
        self._check_index_hot_reload()
        return [(sid, meta) for sid, meta in self._index.items() 
                if meta.get("status") == "active"]
    
    def list_archived_sessions(self) -> list[tuple[str, dict]]:
        """List archived sessions only."""
        self._check_index_hot_reload()
        return [(sid, meta) for sid, meta in self._index.items() 
                if meta.get("status") == "archived"]
    
    def search_sessions(self, query: str) -> list[tuple[str, dict]]:
        """Search sessions by label, summary, or tags."""
        self._check_index_hot_reload()
        
        query_lower = query.lower()
        results = []
        
        for sid, meta in self._index.items():
            if query_lower in meta.get("label", "").lower():
                results.append((sid, meta))
                continue
            if query_lower in meta.get("summary", "").lower():
                results.append((sid, meta))
                continue
            if any(query_lower in tag.lower() for tag in meta.get("tags", [])):
                results.append((sid, meta))
        
        return results
    
    def update_summary(self, session_id: str, summary: str) -> bool:
        """Update session summary."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        self._index[session_id]["summary"] = summary
        self._save_index()
        return True
    
    def update_tags(self, session_id: str, tags: list[str]) -> bool:
        """Replace session tags."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        self._index[session_id]["tags"] = tags
        self._save_index()
        return True
    
    def add_tag(self, session_id: str, tag: str) -> bool:
        """Add a single tag to session."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        tags = self._index[session_id]["tags"]
        if tag not in tags:
            tags.append(tag)
            self._save_index()
        return True
    
    def remove_tag(self, session_id: str, tag: str) -> bool:
        """Remove a tag from session."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        tags = self._index[session_id]["tags"]
        if tag in tags:
            tags.remove(tag)
            self._save_index()
        return True
    
    def archive_session(self, session_id: str) -> bool:
        """Archive a session."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        self._index[session_id]["status"] = "archived"
        self._save_index()
        return True
    
    def unarchive_session(self, session_id: str) -> bool:
        """Unarchive a session."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        self._index[session_id]["status"] = "active"
        self._save_index()
        return True
    
    def delete_session(self, session_id: str) -> bool:
        """Delete a session and its data."""
        self._check_index_hot_reload()
        if session_id not in self._index:
            return False
        
        session_path = self._session_path(session_id)
        if session_path.exists():
            session_path.unlink()
        
        with self._index_lock:
            del self._index[session_id]
            self._save_index()
        
        if self.current_session_id == session_id:
            self.current_session_id = None
        
        return True
    
    def get_session_meta(self, session_id: str) -> dict | None:
        """Get full metadata for a session."""
        self._check_index_hot_reload()
        return self._index.get(session_id)
    
    def export_session(self, session_id: str, format: str = "md") -> str:
        """Export session as Markdown or JSON."""
        self._check_index_hot_reload()
        
        if session_id not in self._index:
            return ""
        
        meta = self._index[session_id]
        messages = self.load_session(session_id)
        
        if format == "json":
            return json.dumps({
                "meta": meta,
                "messages": messages
            }, indent=2, ensure_ascii=False)
        
        # Markdown 格式
        lines = [
            f"# Session: {meta.get('label', session_id)}",
            "",
            f"**Created**: {meta.get('created_at', 'N/A')}",
            f"**Last Active**: {meta.get('last_active', 'N/A')}",
            f"**Messages**: {meta.get('message_count', 0)}",
        ]
        
        if meta.get("tags"):
            lines.append(f"**Tags**: {', '.join(meta['tags'])}")
        
        if meta.get("summary"):
            lines.append(f"**Summary**: {meta['summary']}")
        
        if meta.get("first_message"):
            lines.append(f"**First Message**: {meta['first_message']}")
        
        lines.append("")
        lines.append("---")
        lines.append("")
        
        # 添加消息
        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            
            if role == "user":
                lines.append(f"**User**: {content}")
            elif role == "assistant":
                lines.append(f"**Assistant**: {content}")
            elif role == "tool":
                lines.append(f"**Tool**: {content[:100]}...")
            
            lines.append("")
        
        return "\n".join(lines)
    
    def invalidate(self) -> None:
        """手动清除索引缓存，强制重新加载"""
        self._index_mtime = 0.0
        self._check_index_hot_reload()
        print(f"[Session] Index cache invalidated, reloaded {len(self._index)} sessions")
