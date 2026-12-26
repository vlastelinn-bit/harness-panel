# Smart Model Router & Safety Gate

- Honor `[SMART-ROUTER: TIER=... | PROFILE=...]` system directives injected at turn start:
  - `TRIVIAL`: Reply briefly and directly without unnecessary tools, subagents, or over-engineering.
  - `DEEP`: Do not cut corners. If on a lightweight model, get ONE independent plan review via `ask_critic` (`second-opinion-mcp`) and/or tell the user in one concise line that switching to a heavier model is recommended. Use `Model="inherit"` or `"flash"` for subagents.
  - `CRITICAL`: STOP before running any mutating, remote, kernel, or destructive system command; perform risk & rollback planning (optionally one `ask_critic` review), ask clarifying questions, require backup, and wait for explicit approval.
- Chat mode badge (`show_badge`, default `true` in `~/.gemini/smart-router/state.json`): when enabled, `triage_hook.py` renders a compact 0-token UI header badge (`metadata.user_markdown`) showing the current tier (`TRIVIAL` / `STANDARD` / `DEEP` / `CRITICAL`) and active plugin profile (`economy` / `standard` / `ui` / `marathon`); do not repeat that badge line in prose.
- Pre-Flight overkill lock: if the hook paused a turn with `[SmartRouter] 🔒 ...`, and the user replies `!go` / `continue` / `as is` (or `как есть`), continue their previous request on the current model without re-asking.
- To check status or toggle flags from CLI, run `python ~/.gemini/config/plugins/smart-router/scripts/toggle.py <status|on|off|safety-on|safety-off|badge-on|badge-off|all-on|all-off|lock-on|lock-off|preflight-on|preflight-off|profile-economy|profile-standard|profile-ui|profile-marathon>` or use the local Control Panel (`http://127.0.0.1:47821`).
