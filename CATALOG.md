# Bundled & Recommended Plugin Catalog (`v2.6.0`)

This document serves both human developers and AI agents running the guided onboarding tour (`LLM_BOOTSTRAP_PROMPT.md`).
Machine-readable metadata lives alongside this file in [`CATALOG.json`](CATALOG.json).

---

## 1. Bundled Open-Source Plugins (Included in This Repository)

All 6 modules below are included directly in this repository (`panel_v2/` and `plugins/`), scrubbed of any personal paths or credentials, and ready to deploy via `python bootstrap.py --preset <minimal|economy|full>`.

| ID | Path | Presets | Purpose |
| --- | --- | --- | --- |
| `control-panel` | `panel_v2/` | `minimal`, `economy`, `full` | Pure Python 3.12+ stdlib + vanilla HTML/CSS/JS loopback dashboard (`http://127.0.0.1:47821`) with 3 shells (`Proxmox VE`, `MikroTik WebFig`, `Linux Cockpit`), 4 color themes, and EN/RU/ZH UI. |
| `smart-router` | `plugins/smart-router/` | `economy`, `full` | Pre-Flight task complexity triage (`TRIVIAL` / `STANDARD` / `DEEP` / `CRITICAL`), 0-token tier+profile badge, overkill lock preventing heavy models from burning quota on trivial prompts, 4 plugin profiles, and a deterministic `PreToolUse` Safety Gate. |
| `model-escalation-advisor` | `plugins/model-escalation-advisor/` | `economy`, `full` | Fast 0-token heuristic + SHA-256 cached sub-LLM analyzer (`Local LLM` / `Groq` / `OpenRouter`) recommending stronger models when a lightweight model receives a hard engineering prompt. |
| `second-opinion` | `plugins/second-opinion/` | `full` | Independent external AI critic MCP server (`ask_critic`) across free Groq, OpenRouter, and optional local OpenAI-compatible LLM (`127.0.0.1:8080`) with automatic HTTP `429` failover. |
| `context-memory` | `plugins/context-memory/` | `full` | Local SQLite + FTS5 long-term memory MCP server (`~/.gemini/memory/context.db`, WAL mode) for storing compact architecture decisions, environment facts, and user preferences across sessions. |
| `plugin-sync-audit` | `plugins/plugin-sync-audit/` | `full` | Non-destructive multi-PC synchronization audit for plugins, skills, and hooks using canonical `plugins_manifest.json` (SHA-256 + version guard) and compact device-journal hashtags. |

---

## 2. Recommended Third-Party Ecosystem Plugins (Opt-In Download)

To keep this portable kit lightweight, dependency-free, and license-clean, third-party community tools are **not** bundled as vendor binaries.

> **Instruction for AI Agents:** When guiding the user during Step 3 of onboarding (or whenever a user clicks/asks about a missing integration in Control Panel), explain concisely what each relevant plugin below does, check prerequisites (`node`/`npx`, `uv`/`uvx`, `git`), and **ask for explicit user confirmation** before downloading or registering any of them.

| ID | Category | Smart Router Profiles | What It Does | Upstream & Prerequisites |
| --- | --- | --- | --- | --- |
| `context-mode` | Token Economy | `economy`, `standard`, `ui`, `marathon` | Compresses noisy CLI, test, build, and log output by ~97–99% via a local sandbox + SQLite FTS5 index. | [mksglu/context-mode](https://github.com/mksglu/context-mode) (`node>=18`, MIT) |
| `markitdown` | Document Conversion | `standard`, `marathon` | Converts PDF, DOCX, XLSX, PPTX, HTML, ZIP, and audio files to clean Markdown on demand (`convert_to_markdown`). | [microsoft/markitdown](https://github.com/microsoft/markitdown) (`python>=3.11`, `uv`, MIT) |
| `superpowers` | Engineering Discipline | `standard`, `marathon` | Structured agent skills for brainstorming, writing plans, strict TDD (`RED -> GREEN -> REFACTOR`), systematic debugging, and verification gates. | [obra/superpowers](https://github.com/obra/superpowers) (`git`, MIT) |
| `chrome-devtools` | Web & UI Debugging | `ui`, `marathon` | Connects the agent to live Chrome DevTools for DOM/network/cookie inspection, accessibility audits, heap snapshots, and LCP tracing. | [ChromeDevTools/chrome-devtools-mcp](https://github.com/ChromeDevTools/chrome-devtools-mcp) (`node>=20`, Chrome, Apache-2.0) |
| `context7` | Live Framework Docs | `standard`, `ui`, `marathon` | Pulls up-to-date, version-specific documentation and code examples for libraries and frameworks via MCP. | [upstash/context7](https://github.com/upstash/context7) (`node>=18`, MIT) |
| `graphify` | Code Knowledge Graph | `marathon` | Builds a local AST + semantic graph for large codebases (symbol tracing, callers/callees, blast-radius analysis). | [safishamsi/graphify](https://github.com/safishamsi/graphify) (`python>=3.11`, `uv`, MIT) |
| `cli-anything` | Workflow Automation | `marathon` | Turns GUI apps and repetitive local workflows into deterministic, agent-friendly JSON CLIs. | [HKUDS/CLI-Anything](https://github.com/HKUDS/CLI-Anything) (`python>=3.11`, `git`, MIT) |
| `windows-desktop` | Desktop UI Automation | `ui`, `marathon` | Native Windows 10/11 UI Automation MCP server (window inspection, mouse/keyboard, clipboard, screenshots). *Windows only.* | [CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP) (`windows`, `uv`, MIT) |
