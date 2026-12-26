# AI Agent Instructions — Antigravity Control Panel (Open Portable Kit)

> **LANGUAGE RULE (ALWAYS CHECK FIRST):**
> Always reply to the user in the language they used to start the conversation.
> If the user opened this repository or dropped the folder/prompt without writing in a specific language yet, greet them briefly and **ask which language they prefer to communicate in** before running the onboarding flow.

---

## 1. Interactive "Museum Guide" Onboarding
When a user asks you to set up, explain, or explore this folder:
1. Follow [`LLM_BOOTSTRAP_PROMPT.md`](LLM_BOOTSTRAP_PROMPT.md) in **3 short interactive steps** (Step 1: OS check & preset selection -> Step 2: `bootstrap.py` install & guided tour -> Step 3: optional third-party showcase from [`CATALOG.json`](CATALOG.json) & optional multi-PC Git sync).
2. On **Linux / macOS / POSIX**, read [`LINUX_BOOTSTRAP_AGENT.md`](LINUX_BOOTSTRAP_AGENT.md) before running any command. Never invoke `.ps1` scripts or `pythonw.exe` on POSIX.

## 2. Architecture & Security Invariants
- **`panel_v2/` is pure Python 3.12+ stdlib + vanilla HTML/CSS/JS.** Never add `pip` / `npm` dependencies, bundlers, or external CDN links to `panel_v2/`.
- **Loopback strictly (`127.0.0.1:47821`).** Never bind `0.0.0.0` or weaken `Host`, `Origin`/`Referer`, `Sec-Fetch-Site`, or `Content-Type: application/json` protections.
- **Zero background disk writes on boot (SSD TBW safe).** Keep SQLite reads in `mode=ro` and write config/secrets atomically (`tempfile.mkstemp` + `os.replace`, `0600` for secrets) only on explicit user action.
- **Never commit secrets or PII.** API keys belong strictly in `~/.gemini/secrets/second_opinion_keys.json` or environment variables (`GROQ_API_KEY`, `OPENROUTER_API_KEY`).

## 3. Cross-Harness Portability
- This open-source kit is adapted out-of-the-box for **Antigravity on Windows**, supports **Linux & macOS** via `bootstrap.py`, and uses clean standard JSON/Markdown contracts (`plugin.json`, `hooks.json`, `mcp_config.json`, `rules/AGENTS.md`, `skills/*/SKILL.md`, `.vscode/mcp.json`, `.github/copilot-instructions.md`) so developers can freely adapt it to **Claude Code, Cursor, VS Code + Copilot, Windsurf, Codex**, or custom harnesses.
