from pathlib import Path
from typing import Any, Callable, Optional

from eiClaw.config import get_config


class ToolRegistry:
    def __init__(self) -> None:
        self._handlers: dict[str, Callable[..., str]] = {}
        self._schemas: list[dict[str, Any]] = []
        self._workdir: Optional[Path] = None

    @property
    def workdir(self) -> Path:
        """Get the working directory for file operations."""
        if self._workdir is None:
            config = get_config()
            self._workdir = config.workspace_dir
        return self._workdir
    
    @workdir.setter
    def workdir(self, path: Path) -> None:
        """Set the working directory."""
        self._workdir = path.resolve()
    
    def register(
        self,
        name: str,
        handler: Callable[..., str],
        description: str,
        parameters: dict[str, Any],
    ) -> None:
        """Register a tool with its handler and schema."""
        self._handlers[name] = handler
        self._schemas.append({
            "type": "function",
            "function":{
                "name": name,
                "description": description,
                "parameters": parameters,
            }
        })
    
    def get_schemas(self) -> list[dict[str, Any]]:
        """Get all tool schemas for LLM API."""
        return self._schemas

    def get_handler(self, name: str) -> Optional[Callable[..., str]]:
        """Get a handler by tool name."""
        return self._handlers.get(name)
    
    def process_tool_call(self, name: str, input_data: dict[str, Any]) -> str:
        """Process a tool call by name with input data."""
        handler = self._handlers.get(name)
        if handler is None:
            return f"Error: Unknown tool '{name}'"
        try:
            return handler(**input_data)
        except TypeError as exc:
            return f"Error: Invalid arguments for {name}: {exc}"
        except Exception as exc:
            return f"Error: {name} failed: {exc}"
    
    def safe_path(self, raw: str) -> Path:
        """Resolve a path safely, preventing directory traversal."""
        target = (self.workdir / raw).resolve()
        if not str(target).startswith(str(self.workdir)):
            raise ValueError(f"Path traversal blocked: {raw} resolves outside workdir")
        return target
    
    def truncate(self, text: str, limit: Optional[int] = None) -> str:
        """Truncate text to prevent oversized output."""
        if limit is None:
            config = get_config()
            limit = config.max_tool_output
        if len(text) <= limit:
            return text
        return text[:limit] + f"\n... [truncated, {len(text)} total chars]"


# Global registry
_registry: Optional[ToolRegistry] = None


def get_registry() -> ToolRegistry:
    """Get the global tool registry."""
    global _registry
    if _registry is None:
        _registry = ToolRegistry()
    return _registry


def register_builtin_tools(registry: Optional[ToolRegistry] = None) -> None:
    """Register the built-in tools."""
    if registry is None:
        registry = get_registry()
    from .file_tools import register_file_tools
    from .memory_tools import register_memory_tools
    from .web_fetch import register_web_fetch_tools
    register_file_tools(registry)
    register_memory_tools(registry)
    register_web_fetch_tools(registry)


