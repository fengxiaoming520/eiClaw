# Memory System

## Architecture

```
Session (当日对话) → Daily (每日记忆) → @*.md (长期知识)
```

## Two Layers

### Layer 1: Atomic Memory (@*.md)
- Location: `workspace/memory/@*.md`
- Purpose: Long-term knowledge organized by domain
- Files: `@identity.md`, `@tech-context.md`, `@preferences.md`, `@memory.md`
- Management: Manual editing + incremental distillation

### Layer 2: Daily Memory (daily/*.jsonl)
- Location: `workspace/memory/daily/YYYY-MM-DD.jsonl`
- Purpose: Daily records with all conversations + user memories
- Entry types:
  - `conversation`: Auto-saved dialogue (automatic)
  - `memory`: Manual memories (user triggered with `/remember`)
  - `summary`: Daily summaries (LLM generated)

## Data Flow

1. **Session → Daily**: Every conversation is auto-saved to daily JSONL
2. **User Memory**: User can manually save with `/remember <content>`
3. **Daily → @*.md**: Daily content is distilled to @*.md files via `/distill`

## Commands

| Command | Description |
|---------|-------------|
| `/memory` | Show memory statistics |
| `/remember <content>` | Manually save a memory |
| `/distill [date]` | Distill daily to @*.md (LLM powered) |

## Distillation Process

The `/distill` command:
1. Loads all entries from daily JSONL
2. Calls LLM to categorize and extract key information
3. Appends distilled content to appropriate @*.md files
4. Saves summary back to daily

Categories:
- `identity`: User identity, role, work-related info
- `preference`: User preferences, habits, style
- `tech`: Technical details, code, project info
- `memory`: Other notable information

## Search

Hybrid search combining TF-IDF and vector similarity.
