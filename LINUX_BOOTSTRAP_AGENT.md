# Linux & POSIX LLM Bootstrap Guard (`v2.6.0`)

> **STOP AND READ FIRST (FOR AI ASSISTANTS RUNNING ON LINUX OR MACOS)**
>
> This portable kit targets **unknown host OS (Windows, Linux, or macOS)** — always detect the host OS before acting.
> Remember the **Conversation Language Rule**: communicate with the user in the language they started the chat in (or ask their preferred language first if they only dropped the folder/prompt).

---

## 1. Non-Negotiable Architecture Rules (Linux & Cross-OS)

1. **Pure Python 3.12+ stdlib + vanilla HTML/CSS/JS for `panel_v2/` and hook plugins.**
   - Do **NOT** run `pip install`, `uv add`, `npm install`, or create a `.venv` for `panel_v2/`, `smart-router`, `model-escalation-advisor`, or `plugin-sync-audit`.
2. **Loopback only (`127.0.0.1:47821`).**
   - Never bind `0.0.0.0` or expose the panel to LAN/WAN. Security guards enforce `Host`, `Origin`/`Referer`, `Sec-Fetch-Site`, and `Content-Type: application/json`.
3. **Zero disk writes on fresh boot (SSD TBW safe).**
   - Do **NOT** create `.pid`, `.lock`, or cache files on disk during startup.
4. **Safe degradation without Windows-only features.**
   - Win32 tray icon (`core/tray_win32.py`) and Windows autostart automatically report `supported: false` when `os.name != "nt"`. Do **NOT** install `pystray`, `pywin32`, or `PyQt`/`GTK` wrappers to emulate the Windows tray.

---

## 2. Exact Linux / macOS Deployment Steps

1. **Check environment & prerequisites (0 disk writes):**
   ```bash
   python3 bootstrap.py --check --json
   ```
2. **Install chosen preset (`minimal`, `economy`, or `full`):**
   ```bash
   AG_ENABLE_TRAY=0 python3 bootstrap.py --preset full --json
   ```
   *(Or run standalone without installing plugins: `AG_ENABLE_TRAY=0 python3 panel_v2/server.py`)*
3. **Verify live endpoints:**
   ```bash
   curl -fsS http://127.0.0.1:47821/api/health
   curl -fsS "http://127.0.0.1:47821/api/v2/self-hosted?refresh=1"
   ```
   Expected `/api/health` fields: `"ok": true`, `"service": "antigravity-control-panel"`, `"api_version": 2`.
4. **Open in browser:**
   ```bash
   xdg-open http://127.0.0.1:47821   # Linux
   # or: open http://127.0.0.1:47821 # macOS
   ```

---

## 3. Explicit "DO NOT" Guardrails for POSIX AI Agents

- **DO NOT** run `.ps1` PowerShell scripts or invoke `pythonw.exe` on Linux/macOS.
- **DO NOT** rewrite the UI, add React/Vite/Tailwind/CDN links, or replace `static/js/*.js`.
- **DO NOT** auto-kill foreign self-hosted services found by `self_hosted_probe.py`. Always report conflicting `pid` / `port` / `process` and ask the user or set `AG_PANEL_PORT=47822`.

---

## 4. Optional `systemd --user` Service Unit (Linux Desktop)

Only create this if the user explicitly asks for autostart on Linux:

```ini
[Unit]
Description=Antigravity Control Panel (Loopback)
After=default.target

[Service]
Type=simple
Environment=AG_ENABLE_TRAY=0
ExecStart=/usr/bin/python3 %h/.gemini/config/plugins/control-panel/server.py
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
```

Enable with:
```bash
systemctl --user daemon-reload
systemctl --user enable --now antigravity-control-panel.service
```
