---
name: context-memory
description: Use the local SQLite + FTS5 context-memory MCP server to store and retrieve compact long-term facts, architecture decisions, environment setup, and user preferences across sessions cheaply and reliably.
---

# Local Context Memory (SQLite + FTS5)

Database location: `~/.gemini/memory/context.db` (WAL mode, zero cloud cost, zero background daemon; override via `CONTEXT_MEMORY_DB`).

## Token-Efficient Usage Pattern

1. **Pull only what you need**:
   - Call `memory_list(project="<project>")` first for a compact index (keys + 120-char previews).
   - Call `memory_search(query="...", project="...", limit=5)` for targeted full-text lookup.
   - Call `memory_get(key, project)` only when full text is needed.
2. **Store distilled signal, never raw logs**:
   - Reuse stable keys (e.g. `arch-overview`, `env-setup`, `user-prefs`) so updates overwrite cleanly.
   - Remove obsolete facts with `memory_delete`.
3. **Never store secrets**:
   - Never write passwords, API keys, tokens, or credentials into `context.db`.
