# GitHub Copilot & IDE Agent Instructions — Open Portable Kit

## 0. Conversation Language Rule
- Always communicate with the user in the language they started the dialog in.
- If the user opened this folder or invoked a bootstrap prompt without indicating a language, first ask which language they prefer to communicate in.

## 1. Guided Setup & Architecture Guardrails
- For interactive onboarding, follow the 3-step curator flow in `LLM_BOOTSTRAP_PROMPT.md` using `python bootstrap.py --check --json` and `CATALOG.json`.
- Keep `panel_v2/` strictly **pure Python 3.12+ stdlib + vanilla HTML/CSS/JS** — do **NOT** add `pip` / `npm` dependencies, CDN links, or build bundlers to `panel_v2/`.
- Keep the server bound strictly to `127.0.0.1` (default port `47821`, or `AG_PANEL_PORT`). Never bind `0.0.0.0` or weaken `Host` / `Origin` / `Sec-Fetch-Site` / `Content-Type: application/json` checks.
- On **Linux/macOS/POSIX**, follow `LINUX_BOOTSTRAP_AGENT.md`: run with `AG_ENABLE_TRAY=0 python3 panel_v2/server.py` (Win32 tray & Windows autostart degrade gracefully).
- Keep background disk writes at zero (SSD TBW safe); read SQLite with `mode=ro` and write config/secrets only via atomic `mkstemp` + `os.replace` on explicit user action.

## 2. Bundled MCP Servers (`second-opinion-mcp` & `context-memory-mcp`)
- Use `ask_critic` (`second-opinion-mcp`) when asked for an independent review or proactively on complex architecture/bug decisions (**at most 1 review round per task**; verify claims against real code/tests). Automatic failover switches across Local LLM (`127.0.0.1:8080`), Groq, and OpenRouter.
- Use `context-memory-mcp` (`memory_list`, `memory_search`, `memory_get`, `memory_save`) to store compact project decisions and preferences in `~/.gemini/memory/context.db` — never store API keys or secrets in `context.db`.
