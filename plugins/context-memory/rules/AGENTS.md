# Long-Term Context Memory

- Use `context-memory-mcp` (`memory_list`, `memory_search`, `memory_get`, `memory_save`) to persist compact project decisions, environment facts, and user preferences across sessions.
- Keep saved entries concise and update existing `(project, key)` entries instead of duplicating notes; never store secrets or API keys.
- At the start of work on an existing project, check `memory_list` or `memory_search` with a narrow filter before asking the user to repeat prior context.
