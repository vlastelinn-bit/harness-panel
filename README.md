# Harness Panel — Open Portable AI Workstation Kit (`v2.6.0`)

[![CI & Zero-PII Gate](https://github.com/vlastelinn-bit/harness-panel/actions/workflows/ci.yml/badge.svg)](https://github.com/vlastelinn-bit/harness-panel/actions/workflows/ci.yml)
[![Latest Release](https://img.shields.io/github/v/release/vlastelinn-bit/harness-panel?color=2ea043&label=release)](https://github.com/vlastelinn-bit/harness-panel/releases)
[![Glama MCP Server](https://glama.ai/mcp/servers/vlastelinn-bit/harness-panel/badges/score.svg)](https://glama.ai/mcp/servers/vlastelinn-bit/harness-panel)
[![Python 3.12+ | Zero Deps](https://img.shields.io/badge/python-3.12%2B%20%7C%200%20deps-3776AB)](bootstrap.py)
[![Loopback Only](https://img.shields.io/badge/network-127.0.0.1%20loopback%20only-success)](SECURITY_AND_TRUST.md)
[![OS](https://img.shields.io/badge/OS-Windows%20%7C%20Linux%20%7C%20macOS-informational)](LINUX_BOOTSTRAP_AGENT.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Language:** **English** | [Русский (`README.ru.md`)](README.ru.md)

Stop burning expensive frontier LLM quotas on trivial questions, noisy logs, and unreviewed plans. **Harness Panel** is an open-source, zero-telemetry **local control center (`http://127.0.0.1:47821`) and token-economy plugin kit** for AI coding workstations.

![Harness Panel — Proxmox VE Shell (127.0.0.1 Loopback Dashboard)](docs/assets/hero-proxmox.png)

- **100% Pure Python 3.12+ stdlib + vanilla HTML/CSS/JS** for the Control Panel, installer, and hook engines — **zero `npm` packages**, **zero `pip` bloat**, **zero compiled binaries**, **zero external CDNs**.
- **1 Core → 3 Live UI Shells × 4 Color Themes × 3 UI Languages (`EN` / `RU` / `ZH`):** switch instantly between **Proxmox VE** (shown above), **MikroTik WebFig**, and **Linux Cockpit** layouts.
- **Open & Harness-Adaptable:** natively wired for **Antigravity on Windows**, cross-OS ready for **Linux & macOS** (`bootstrap.py` + [`LINUX_BOOTSTRAP_AGENT.md`](LINUX_BOOTSTRAP_AGENT.md)), and structured around standard MCP/Markdown contracts so anyone can adapt or fork it for **Claude Code, Cursor, VS Code + GitHub Copilot, Windsurf, Codex**, or custom harnesses.

---

## Why Developers Trust This Kit (10-Second Audit)

| Guarantee | How It Is Enforced |
| --- | --- |
| **Strict Loopback (`127.0.0.1`)** | Never binds `0.0.0.0`; protected by `Host`, `Origin`/`Referer`, `Sec-Fetch-Site`, `Content-Type: application/json`, and `CSP` guards ([`SECURITY.md`](SECURITY.md)). |
| **Zero Supply-Chain Bloat** | Core dashboard & hooks import **only Python 3.12 standard library** modules — nothing third-party runs silently on boot. |
| **Zero Unsafe Primitives** | Automated CI on **Ubuntu & Windows** verifies `0` occurrences of `eval` / `exec` / `pickle` dynamic execution across all modules (`58/58` unit tests). |
| **SSD TBW Friendly** | Zero `.pid`, `.lock`, or cache writes on boot; SQLite databases open in read-only `mode=ro`; settings save atomically only on user click. |

---

## Fastest Way to Start: Let Your AI Agent Guide You ("Museum Curator" Mode)

1. Open or drop this folder into your AI coding assistant.
2. Tell the agent:
   > **"Read `LLM_BOOTSTRAP_PROMPT.md` and guide me through setup."**
   *(Or copy-paste the universal prompt from [`LLM_BOOTSTRAP_PROMPT.md`](LLM_BOOTSTRAP_PROMPT.md).)*
3. Your AI agent will:
   - Match your language (or ask which language you prefer if you dropped the folder directly),
   - Check your OS & tools (`python bootstrap.py --check --json`) with zero disk writes,
   - Walk you through choosing a preset (`minimal`, `economy`, or `full`), install it idempotently, verify `http://127.0.0.1:47821/api/health`, give you a concise tour of token-saving modes and local memory, and optionally offer third-party plugins ([`CATALOG.md`](CATALOG.md)) or multi-PC Git sync.

---

## Manual 1-Command Quick Start (No AI Agent Required)

### Windows (PowerShell / CMD)
```powershell
# Inspect environment (0 disk writes)
python bootstrap.py --check

# Install full preset & auto-start Control Panel on http://127.0.0.1:47821
python bootstrap.py --preset full

# Or run standalone directly from this folder without installing plugins:
pythonw panel_v2\scripts\open_panel.py
```

### Linux / macOS
```bash
# Inspect environment (0 disk writes)
python3 bootstrap.py --check

# Install full preset & start Control Panel on http://127.0.0.1:47821
AG_ENABLE_TRAY=0 python3 bootstrap.py --preset full

# Or run standalone directly from this folder:
AG_ENABLE_TRAY=0 python3 panel_v2/server.py
```

To cleanly remove only kit-installed plugins later while keeping all your local memory, journals, and API keys untouched:
```bash
python bootstrap.py --reset
```

---

## What Is Bundled Out-of-the-Box (`panel_v2/` + `plugins/`)

All 6 modules below are developed in-house, scrubbed of any personal paths/PII, and bundled directly in this repository:

| Module | Presets | Role in Your Workstation |
| --- | --- | --- |
| **`control-panel`** (`panel_v2/`) | `minimal`, `economy`, `full` | Loopback web dashboard (`127.0.0.1:47821`) managing every toggle, `?` tooltip, local LLM probe, memory DB, journal viewer, and POST health diagnostics. |
| **`smart-router`** | `economy`, `full` | Pre-Flight task complexity triage (`TRIVIAL` / `STANDARD` / `DEEP` / `CRITICAL`), 0-token `TIER \| PROFILE` chat badge, **Overkill Lock** (stops heavy models from burning quota on trivial questions), 4 plugin presets (`economy`, `standard`, `ui`, `marathon`), and a deterministic `PreToolUse` Safety Gate. |
| **`model-escalation-advisor`** | `economy`, `full` | Fast `<1 ms` 0-token heuristic + SHA-256 cached sub-LLM analyzer (`Local LLM` / `Groq` / `OpenRouter`) recommending a stronger model when a lightweight model receives a complex engineering prompt. |
| **`second-opinion`** | `full` | Independent external AI critic MCP server (`ask_critic`) across free Groq, OpenRouter, and optional local OpenAI-compatible LLM (`http://127.0.0.1:8080`) with automatic HTTP `429` failover. |
| **`context-memory`** | `full` | Local SQLite + FTS5 long-term memory MCP server (`~/.gemini/memory/context.db`, WAL mode, 0 cloud cost) storing compact architecture facts and user preferences across sessions. |
| **`plugin-sync-audit`** | `full` | Non-destructive multi-PC sync audit for plugins, skills, and hooks via canonical `plugins_manifest.json` (SHA-256 + downgrade guard) and compact device-journal hashtags. |

---

## First-Echelon Quota Defense & Local Data Map

- **First Echelon for Routine Triage & Reviews:** Routine complexity classification, borderline prompt checks, and independent plan critiques run through **0-token heuristics first**, followed by your **local OpenAI-compatible LLM (`127.0.0.1:8080`)** and free-tier **Groq / OpenRouter** endpoints — preserving your primary frontier model limits for real engineering work.
- **4 Smart Router Profiles:**
  - `economy` — ultra-lean context for quick coding & Q&A.
  - `standard` — balanced daily development (`context-memory`, `second-opinion`, docs/testing workflows).
  - `ui` — frontend, browser DevTools, accessibility, and desktop UI work.
  - `marathon` — deep architecture, large-repo code graphs, and multi-step refactors.
- **Where Your Data Lives Locally (100% Private):**
  - `~/.gemini/memory/context.db` — structured long-term project facts & preferences (SQLite + FTS5).
  - `~/.gemini/memory/journals/journal-<HOSTNAME>.txt` — concise human-readable `"before -> after"` milestone notes (**1 device = 1 file** to avoid Git merge conflicts and spare SSD TBW).
  - `~/.gemini/secrets/second_opinion_keys.json` — local-only Groq / OpenRouter API keys (`0600`, never committed to Git).
  - `~/.gemini/sync-repo/` — optional Git sync staging directory initialized via `python bootstrap.py --init-sync-repo` for multi-PC workflows.

---

## Optional Third-Party Ecosystem (`CATALOG.md`)

Third-party community MCP servers and skill packs (`context-mode` for 97–99% CLI output compression, `markitdown`, `superpowers`, `chrome-devtools`, `context7`, `graphify`, `cli-anything`, `windows-desktop`) are cataloged in [`CATALOG.md`](CATALOG.md) and [`CATALOG.json`](CATALOG.json). Nothing third-party is downloaded silently — your AI agent explains what each tool does and asks your confirmation first.

---

## Browse & Test on Glama MCP Directory

You can explore Harness Panel's bundled MCP servers (`second-opinion-mcp` and `context-memory-mcp`) in the [Glama MCP Servers Directory](https://glama.ai/mcp/servers/vlastelinn-bit/harness-panel) ([all MCP servers](https://glama.ai/mcp/servers)):

- Browse exposed MCP tools (`ask_critic`, `critic_status`, `critic_test`, `memory_list`, `memory_search`, `memory_get`, `memory_save`, `memory_delete`, `memory_stats`) and inspect the repository's quality & security score.
- Test and inspect MCP tool schemas online using the [Glama MCP Inspector](https://glama.ai/mcp/inspector) before installing locally.

---

## Repository Structure

```text
.
├── AGENTS.md                    # Universal AI agent rules + language handshake
├── LLM_BOOTSTRAP_PROMPT.md      # 3-step "Museum Guide" onboarding prompt (EN, adapts to user language)
├── LINUX_BOOTSTRAP_AGENT.md     # Strict Linux/macOS POSIX deployment guardrails
├── CATALOG.md / CATALOG.json    # Bundled + recommended third-party plugin catalog
├── SECURITY_AND_TRUST.md        # Loopback, CSRF, SSD TBW, and zero-PII guarantees
├── README.md                    # English documentation (GitHub landing page)
├── README.ru.md                 # Russian documentation for human users
├── bootstrap.py                 # Pure Python 3.12+ cross-OS preset installer & reset tool
├── panel_v2/                    # Antigravity Control Panel v2.6.0 (server, 3 shells, tests)
├── plugins/                     # 5 bundled open-source plugins
│   ├── smart-router/
│   ├── model-escalation-advisor/
│   ├── second-opinion/
│   ├── context-memory/
│   └── plugin-sync-audit/
├── tests/                       # Installer unit tests (test_bootstrap.py)
├── .github/copilot-instructions.md
└── .vscode/mcp.json             # Ready-to-use MCP config for VS Code + Copilot / Cursor
```

---

## Running Verification & Privacy Tests

```bash
python -m unittest discover -s panel_v2/tests -v
python -m unittest discover -s plugins/smart-router/tests -v
python -m unittest discover -s plugins/model-escalation-advisor/tests -v
python -m unittest discover -s plugins/plugin-sync-audit/tests -v
python -m unittest discover -s tests -v
```
