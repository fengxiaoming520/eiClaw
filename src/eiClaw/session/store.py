import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from eiClaw.config import get_config


class SessionStore:
    """Manage agent session persistence with JSONL storage."""

    def __init__(self, agent_id: str = "default", workspace_dir: Optional[Path] = None):
        if workspace_dir is None:
            config = get_config()
            workspace_dir = config.workspace_dir

        self.agent_id = agent_id
        self.base_dir = workspace_dir / ".sessions" / "agents" / agent_id / "sessions"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.base_dir.parent / "sessions.json"
        self._index: dict[str, dict] = self._load_index()
        self.current_session_id: str | None = None

    def _load_index(self) -> dict[str, dict]:
        if self.index_path.exists():
            try:
                return json.loads(self.index_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return {}
        return {}
 
    def _save_index(self) -> None:
        self.index_path.write_text(
            json.dumps(self._index, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def _session_path(self, session_id: str) -> Path:
        return self.base_dir / f"{session_id}.jsonl"

    def create_session(self, label: str = "") -> str:
        """Create a new session."""
        session_id = uuid.uuid4().hex[:12]
        now = datetime.now(timezone.utc).isoformat()
        self._index[session_id] = {
            "label": label,
            "created_at": now,
            "last_active": now,
            "message_count": 0,
        }
        self._save_index()
        self._session_path(session_id).touch()
        self.current_session_id = session_id
        return session_id

    def load_session(self, session_id: str) -> list[dict]:
        """Load a session and rebuild messages[] from JSONL."""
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
        """Append a record to the session JSONL file."""
        path = self._session_path(session_id)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        if session_id in self._index:
            self._index[session_id]["last_active"] = (
                datetime.now(timezone.utc).isoformat()
            )
            self._index[session_id]["message_count"] += 1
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
                # 直接重建为 API 格式，包含完整 tool_calls
                messages.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": record["tool_calls"],  # 包含 id, type, function(name, arguments)
                })

            elif rtype == "tool_output":
                messages.append({
                    "role": "tool",
                    "tool_call_id": record["tool_call_id"],
                    "content": record["output"],
                })

        return messages

    def list_sessions(self) -> list[tuple[str, dict]]:
        """List all sessions, sorted by last active."""
        items = list(self._index.items())
        items.sort(key=lambda x: x[1].get("last_active", ""), reverse=True)
        return items
    
    def delete_session(self, session_id: str) -> bool:
        if session_id not in self._index:
            return False
        
        session_path = self._session_path(session_id)
        if session_path.exists():
            session_path.unlink()
        
        del self._index[session_id]
        self._save_index()
        
        if self.current_session_id == session_id:
            self.current_session_id = None
        
        return True
