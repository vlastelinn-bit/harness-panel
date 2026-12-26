---
name: smart-router
description: Manage and toggle the Smart Model Router & Safety Gate plugin (Pre-Flight complexity triage with optional free Groq/OpenRouter/Local-LLM classifier, compact tier+profile badge, overkill lock against heavy models on trivial tasks, 4 plugin profiles, and deterministic PreToolUse safety protection).
---

# Smart Model Router & Safety Gate (v2.1)

## CLI Toggle Commands

Run `python ~/.gemini/config/plugins/smart-router/scripts/toggle.py <command>`:
- `status` — inspect current flags (atomically initializes `~/.gemini/smart-router/state.json` if absent).
- `on` / `off` — toggle automatic complexity triage (`auto_routing`).
- `safety-on` / `safety-off` — toggle the deterministic `PreToolUse` Safety Gate.
- `badge-on` / `badge-off` — show or hide the compact 0-token chat header badge (`show_badge`).
- `all-on` / `all-off` — toggle both `auto_routing` and `safety_gate`.
- `lock-on` / `lock-off` — overkill lock: pauses before a heavy model runs on a `TRIVIAL` prompt (once per conversation, subagents exempt; user continues with `!go` / `continue` / `as is`).
- `preflight-on` / `preflight-off` — optional Level-2 classifier via local LLM (`127.0.0.1:8080`) or free Groq/OpenRouter within a strict timeout budget (fail-open, zero disk writes).
- `profile-economy` | `profile-standard` | `profile-ui` | `profile-marathon` — select active plugin preset advisory profile.

All controls and `?` tooltips are also available in the Control Panel (`http://127.0.0.1:47821`).
