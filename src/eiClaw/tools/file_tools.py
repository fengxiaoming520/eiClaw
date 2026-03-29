


# Dangerous command patterns to block
import subprocess

from eiClaw.tools.registry import ToolRegistry


DANGEROUS_PATTERNS = ["rm -rf /", "mkfs", "> /dev/sd", "dd if="]


def tool_bash(registry: ToolRegistry, command: str, timeout: int = 30) -> str:
    """Execute a shell command and return output."""
    for pattern in DANGEROUS_PATTERNS:
        if pattern in command:
            return f"Error: Refused to run dangerous command containing '{pattern}'"

    try:
        result = subprocess.run(
            command,
            shell=True,
            capture_output=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
            cwd=str(registry.workdir),
        )
        output = ""
        if result.stdout:
            output += result.stdout
        if result.stderr:
            output += ("\n--- stderr ---\n" + result.stderr) if output else result.stderr
        if result.returncode != 0:
            output += f"\n[exit code: {result.returncode}]"
        return registry.truncate(output) if output else "[no output]"
    except subprocess.TimeoutExpired:
        return f"Error: Command timed out after {timeout}s"
    except Exception as exc:
        return f"Error: {exc}"


def tool_read_file(registry: ToolRegistry, file_path: str) -> str:
    """Read file contents."""
    try:
        target = registry.safe_path(file_path)
        if not target.exists():
            return f"Error: File not found: {file_path}"
        if not target.is_file():
            return f"Error: Not a file: {file_path}"
        content = target.read_text(encoding="utf-8")
        return registry.truncate(content)
    except ValueError as exc:
        return str(exc)
    except Exception as exc:
        return f"Error: {exc}"


def tool_write_file(registry: ToolRegistry, file_path: str, content: str) -> str:
    """Write content to a file, creating parent directories if needed."""
    try:
        target = registry.safe_path(file_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return f"Successfully wrote {len(content)} chars to {file_path}"
    except ValueError as exc:
        return str(exc)
    except Exception as exc:
        return f"Error: {exc}"


def tool_edit_file(registry: ToolRegistry, file_path: str, old_string: str, new_string: str) -> str:
    """Replace exact string in file. old_string must appear exactly once."""
    try:
        target = registry.safe_path(file_path)
        if not target.exists():
            return f"Error: File not found: {file_path}"

        content = target.read_text(encoding="utf-8")
        count = content.count(old_string)

        if count == 0:
            return "Error: old_string not found in file. Make sure it matches exactly."
        if count > 1:
            return f"Error: old_string found {count} times. It must be unique. Provide more context."

        new_content = content.replace(old_string, new_string, 1)
        target.write_text(new_content, encoding="utf-8")
        return f"Successfully edited {file_path}"
    except ValueError as exc:
        return str(exc)
    except Exception as exc:
        return f"Error: {exc}"


def register_file_tools(registry: ToolRegistry) -> None:
    """Register file operation tools."""
    registry.register(
        "bash",
        lambda **kwargs: tool_bash(registry, **kwargs),
        "Run a shell command and return its output.",
        {
            "type":"object",
            "properties":{
                "command":{
                    "type":"string",
                    "description":"The shell command to run. Avoid dangerous commands like 'rm -rf /'."
                },
                "timeout":{
                    "type":"integer",
                    "description":"Maximum time in seconds to allow the command to run. Default is 30 seconds.",
                }
            },
            "required":["command"], 
        }
    )

    registry.register(
        "read_file",
        lambda **kwargs: tool_read_file(registry, **kwargs),
        "Read the contents of a file.",
        {
            "type": "object", 
            "properties": {
                "file_path": {
                    "type": "string", 
                    "description": "The relative path to the file to read."
                }, 
            }, 
            "required": ["file_path"]
        },
    )

    registry.register(
        "write_file",
        lambda **kwargs: tool_write_file(registry, **kwargs),
        "Write content to a file. Creates parent directories if needed.",
        {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "The relative path to the file to write."},
                "content": {"type": "string", "description": "The content to write to the file."},
            },
            "required": ["file_path", "content"]
        },
    )

    registry.register(
        "edit_file",
        lambda **kwargs: tool_edit_file(registry, **kwargs),
        "Replace an exact string in a file with a new string.",
        {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "The relative path to the file to edit."},
                "old_string": {"type": "string", "description": (
                    "The exact string in the file to replace. Must be unique."
                )},
                "new_string": {"type": "string", "description": (
                    "The new string to replace old_string with."
                )},
            },
            "required": ["file_path", "old_string", "new_string"]
        },
    )

