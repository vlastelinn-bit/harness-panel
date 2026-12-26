# LLM Bootstrap Prompt & Guided Tour (`v2.6.0`)

Feed this folder to your AI coding assistant (Antigravity, Claude Code, Cursor, VS Code + Copilot, Windsurf, or Codex) and paste the prompt block below — or simply tell the agent: **"Read `LLM_BOOTSTRAP_PROMPT.md` and guide me through setup."**

---

## Copy-Paste Bootstrap Prompt (Universal English Prompt)

```text
Read LLM_BOOTSTRAP_PROMPT.md, AGENTS.md, and CATALOG.json in this folder and act as my interactive setup curator ("Museum Guide" mode):

0. LANGUAGE HANDSHAKE (MANDATORY FIRST CHECK):
   - Converse with me in the same language I used to start our chat.
   - If I only pasted this English prompt or dropped the folder without writing in a specific language first, greet me in 2 short lines and ask which language I prefer to use (e.g., English, Русский, etc.) before continuing.

1. STEP 1 — FLOOR MAP, OS CHECK & BUNDLED PRESET CHOICE:
   - Detect my OS first. If Linux/macOS/POSIX, read LINUX_BOOTSTRAP_AGENT.md and strictly follow its POSIX rules (never run .ps1 scripts or pythonw.exe; keep panel_v2 pure Python 3.12+ stdlib with zero pip/npm installs).
   - Run `python bootstrap.py --check --json` (or `python3` on Linux/macOS) with zero disk writes.
   - Briefly introduce this project as an open-source, PII-free workstation kit: natively tailored for Antigravity on Windows, cross-OS ready for Linux/macOS, and openly structured so anyone can adapt or fork it for their own AI harness and share their port.
   - Present the 6 bundled open-source plugins grouped into 3 presets (`minimal`, `economy`, `full`), explain in 1 concise line what each plugin does, and ask which preset (or custom combination) I want to install. Wait for my answer.

2. STEP 2 — INSTALL & GUIDED WORKSTATION TOUR:
   - Run `python bootstrap.py --preset <my_choice> --json` and verify `http://127.0.0.1:47821/api/health`.
   - Give me a clear, scannable "Museum Curator Tour" highlighting what improves my daily experience most:
     a) Token & Quota Defense (First Echelon): how `smart-router`, `model-escalation-advisor`, and `second-opinion` shield expensive model limits using 0-token local heuristics first, optional local LLM (`http://127.0.0.1:8080`) + free Groq/OpenRouter APIs as the first line of triage/review, and the Overkill Lock that pauses before burning a heavy model on a trivial prompt.
     b) The 4 Smart Router Profiles (`economy`, `standard`, `ui`, `marathon`) and the 0-token chat header badge (`TIER | PROFILE`).
     c) Where my data lives locally (zero cloud telemetry):
        - Project facts & preferences -> `~/.gemini/memory/context.db` (SQLite + FTS5)
        - Concise "before -> after" milestones -> `~/.gemini/memory/journals/journal-<HOSTNAME>.txt` (1 device = 1 file, SSD TBW friendly)
        - API keys -> `~/.gemini/secrets/second_opinion_keys.json` (local-only, never committed to Git)
     d) Control Panel (`http://127.0.0.1:47821`): 3 UI shells (`Proxmox VE`, `MikroTik WebFig`, `Linux Cockpit`), 4 themes, `?` tooltips on every setting, and EN/RU/ZH language switcher.

3. STEP 3 — OPTIONAL THIRD-PARTY ECOSYSTEM & MULTI-PC GIT SYNC:
   - Read `recommended_third_party` from `CATALOG.json` (`context-mode`, `markitdown`, `superpowers`, `chrome-devtools`, `context7`, `graphify`, `cli-anything`, `windows-desktop`). Explain briefly what each tool unlocks for its feature area, note prerequisites (`node`/`uv`/`git`), and ask which ones (if any) I want you to download and configure. Never install third-party packages without my explicit "yes".
   - Ask if I work across 2+ machines. If yes, offer to initialize a secret-safe local Git sync repository at `~/.gemini/sync-repo` (`python bootstrap.py --init-sync-repo`) and connect it to my own private Git remote with `plugin-sync-audit`.
```

---

## Pacing & UX Rules for the AI Agent

1. **Never dump a wall of text.** Execute Steps 1 → 2 → 3 interactively, pausing between steps so the user stays in control.
2. **Idempotent & reversible.** Always install bundled plugins via `bootstrap.py` (which safely injects `sys.executable` and absolute script paths into `hooks.json` and `mcp_config.json`, preserves existing journals/databases, and supports `--reset`).
3. **Zero dependency bloat on `panel_v2/`.** Never install external Python or Node packages into `panel_v2/`. MCP servers (`second-opinion`, `context-memory`) run via `uv run --script server.py` (or an isolated `.venv-mcp` with `pip install mcp` only if `uv` is unavailable and the user approves).
