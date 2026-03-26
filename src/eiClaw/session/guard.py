import json
from typing import Any

from openai import OpenAI

from eiClaw.config import get_config


# Default safe token limit
CONTEXT_SAFE_LIMIT = 60000


def _serialize_messages_for_summary(messages: list[dict]) -> str:
    """Flatten messages to plain text for LLM summarization."""
    parts: list[str] = []
    for msg in messages:
        role = msg["role"]
        content = msg.get("content", "")
        
        # DeepSeek: content is always string or None
        if isinstance(content, str):
            parts.append(f"[{role}]: {content}")
        elif content is None and msg.get("tool_calls"):
            # Assistant with tool calls
            for tc in msg["tool_calls"]:
                fn = tc.get("function", {})
                parts.append(
                    f"[{role} called {fn.get('name', '?')}]: "
                    f"{fn.get('arguments', '{}')}"
                )
        elif role == "tool":
            # Tool result
            preview = content[:500] if isinstance(content, str) else str(content)[:500]
            parts.append(f"[tool_result]: {preview}")
            
    return "\n".join(parts)


class ContextGuard:
    """Protect agent from context window overflow with three stages:
    
    Stage 1: Normal call
    Stage 2: Truncate large tool results
    Stage 3: Compress history via LLM summary
    """

    def __init__(self, max_tokens: int = CONTEXT_SAFE_LIMIT):
        self.max_tokens = max_tokens

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Rough token estimation (chars / 4)."""
        return len(text) // 4

    def estimate_messages_tokens(self, messages: list[dict]) -> int:
        """Estimate total tokens in messages."""
        total = 0
        for msg in messages:
            content = msg.get("content", "")
            role = msg.get("role", "")
            
            if isinstance(content, str):
                total += self.estimate_tokens(content)
            
            # Count tool_calls
            if role == "assistant" and msg.get("tool_calls"):
                for tc in msg["tool_calls"]:
                    fn = tc.get("function", {})
                    total += self.estimate_tokens(fn.get("name", ""))
                    total += self.estimate_tokens(fn.get("arguments", ""))
            
            # Count tool results
            elif role == "tool" and isinstance(content, str):
                total += self.estimate_tokens(content)
                
        return total

    def truncate_tool_result(self, result: str, max_fraction: float = 0.3) -> str:
        """Truncate large tool results, keeping head at newline boundaries."""
        max_chars = int(self.max_tokens * 4 * max_fraction)
        if len(result) <= max_chars:
            return result
        cut = result.rfind("\n", 0, max_chars)
        if cut <= 0:
            cut = max_chars
        head = result[:cut]
        return head + f"\n\n[... truncated ({len(result)} chars total, showing first {len(head)}) ...]"

    def compact_history(self, messages: list[dict],
                        api_client: OpenAI, model: str) -> list[dict]:
        """Compress first 50% of messages into LLM summary."""
        total = len(messages)
        if total <= 4:
            return messages

        keep_count = max(4, int(total * 0.2))
        compress_count = max(2, int(total * 0.5))
        compress_count = min(compress_count, total - keep_count)

        if compress_count < 2:
            return messages

        old_messages = messages[:compress_count]
        recent_messages = messages[compress_count:]

        old_text = _serialize_messages_for_summary(old_messages)

        summary_prompt = (
            "Summarize the following conversation concisely, "
            "preserving key facts and decisions. "
            "Output only the summary, no preamble.\n\n"
            f"{old_text}"
        )

        try:
            summary_resp = api_client.chat.completions.create(
                model=model,
                max_tokens=2048,
                messages=[
                    {"role": "system", "content": "You are a conversation summarizer. Be concise and factual."},
                    {"role": "user", "content": summary_prompt},
                ],
            )
            summary_text = summary_resp.choices[0].message.content or ""
        except Exception:
            # On failure, just return recent messages
            return recent_messages

        # DeepSeek format: simple string content
        compacted = [
            {
                "role": "user",
                "content": "[Previous conversation summary]\n" + summary_text,
            },
            {
                "role": "assistant",
                "content": "Understood, I have the context from our previous conversation.",
            },
        ]
        compacted.extend(recent_messages)
        return compacted

    def _truncate_large_tool_results(self, messages: list[dict]) -> list[dict]:
        """Truncate oversized tool results in messages."""
        result = []
        for msg in messages:
            role = msg.get("role", "")
            content = msg.get("content", "")
            
            if role == "tool" and isinstance(content, str):
                msg = dict(msg)
                msg["content"] = self.truncate_tool_result(content)
            
            result.append(msg)
            
        return result

    def guard_api_call(
        self,
        api_client: OpenAI,
        model: str,
        system: str,
        messages: list[dict],
        tools: list[dict] | None = None,
        max_retries: int = 2,
        max_tokens: int = 8096,
    ) -> Any:
        """Three-stage API call with overflow protection."""
        current_messages = messages

        for attempt in range(max_retries + 1):
            try:
                kwargs: dict[str, Any] = {
                    "model": model,
                    "max_tokens": max_tokens,
                    "messages": [{"role": "system", "content": system}] + list(current_messages),
                }
                if tools:
                    kwargs["tools"] = tools
                result = api_client.chat.completions.create(**kwargs)
                
                # Update original messages reference if modified
                if current_messages is not messages:
                    messages.clear()
                    messages.extend(current_messages)
                    
                return result

            except Exception as exc:
                error_str = str(exc).lower()
                is_overflow = ("context" in error_str or "token" in error_str or "length" in error_str)

                if not is_overflow or attempt >= max_retries:
                    raise

                if attempt == 0:
                    # Stage 2: Truncate tool results
                    current_messages = self._truncate_large_tool_results(current_messages)
                elif attempt == 1:
                    # Stage 3: Compress history
                    current_messages = self.compact_history(
                        current_messages, api_client, model
                    )

        raise RuntimeError("guard_api_call: exhausted retries")
