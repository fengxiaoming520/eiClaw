"""
Memory tools: memory_write, memory_search.
"""

from .registry import ToolRegistry


def tool_memory_write(registry: ToolRegistry, content: str, category: str = "general") -> str:
    """Save content to long-term memory."""
    from eiClaw.memory.store import get_memory_store

    store = get_memory_store()
    return store.write_memory(content, category)


def tool_memory_search(registry: ToolRegistry, query: str, top_k: int = 5) -> str:
    """Search long-term memory for relevant information."""
    from eiClaw.memory.store import get_memory_store

    store = get_memory_store()
    results = store.hybrid_search(query, top_k)
    if not results:
        return "No relevant memories found."
    return "\n".join(f"[{r['path']}] (score: {r['score']}) {r['snippet']}" for r in results)


def register_memory_tools(registry: ToolRegistry) -> None:
    """Register memory tools."""
    registry.register(
        "memory_write",
        lambda **kwargs: tool_memory_write(registry, **kwargs),
        "Save an important fact or observation to long-term memory.",
        {
            "type": "object",
            "properties": {
                "content": {"type": "string", "description": "The fact or observation to remember."},
                "category": {"type": "string", "description": "Category: preference, fact, context, etc."},
            },
            "required": ["content"],
        },
    )

    registry.register(
        "memory_search",
        lambda **kwargs: tool_memory_search(registry, **kwargs),
        "Search stored memories for relevant information.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query."},
                "top_k": {"type": "integer", "description": "Max results. Default: 5."},
            },
            "required": ["query"],
        },
    )
