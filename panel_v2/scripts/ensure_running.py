"""SessionStart hook & helper: ensures the latest local Antigravity Control Panel server is running
and syncs IDE conversation metadata (archived/pinned/starred/titles) into panel RAM (0 disk writes)."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

PANEL_BASE = "http://127.0.0.1:47821"
PANEL_URL = f"{PANEL_BASE}/api/health"
PANEL_IDE_SYNC_URL = f"{PANEL_BASE}/api/v2/dialogs/ide-sync"
SERVICE_ID = "antigravity-control-panel"
PLUGIN_ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = PLUGIN_ROOT / "server.py"
PYTHONW_EXE = Path(sys.executable).with_name("pythonw.exe")
_VERSION_RE = re.compile(r'^VERSION\s*=\s*["\']([^"\']+)["\']', re.MULTILINE)


def read_expected_version() -> str | None:
    try:
        text = SERVER_SCRIPT.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    match = _VERSION_RE.search(text)
    return match.group(1) if match else None


def get_health(timeout: float = 0.5) -> dict[str, Any] | None:
    try:
        with urllib.request.urlopen(PANEL_URL, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def is_healthy(require_current_version: bool = True) -> bool:
    data = get_health()
    if not isinstance(data, dict) or data.get("ok") is not True:
        return False
    svc = data.get("service")
    if isinstance(svc, str) and svc != SERVICE_ID:
        return False
    if require_current_version:
        expected = read_expected_version()
        if expected is not None and data.get("version") != expected:
            return False
    return True


def stop_stale_server(pid: int | None) -> None:
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return
    if os.name == "nt":
        ps_cmd = (
            f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={pid}' -ErrorAction SilentlyContinue; "
            f"if ($p -and $p.CommandLine -match 'control-panel' -and $p.CommandLine -match 'server\\.py') "
            f"{{ Stop-Process -Id {pid} -Force -ErrorAction SilentlyContinue }}"
        )
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
        except Exception:
            pass
    else:
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="ignore")
            if "control-panel" in cmdline and "server.py" in cmdline:
                os.kill(pid, signal.SIGTERM)
        except Exception:
            pass
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if get_health(timeout=0.3) is None:
            break
        time.sleep(0.1)


def spawn_server() -> None:
    exe = str(PYTHONW_EXE if PYTHONW_EXE.exists() else Path(sys.executable))
    if os.name == "nt":
        base_flags = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
        breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        for flags in (base_flags | breakaway, base_flags):
            try:
                subprocess.Popen(
                    [exe, str(SERVER_SCRIPT)],
                    cwd=str(PLUGIN_ROOT),
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                    creationflags=flags,
                )
                return
            except OSError:
                continue

        try:
            cmd_line = f'"{exe}" "{SERVER_SCRIPT}"'
            ps_script = (
                f'$null = Invoke-CimMethod -ClassName Win32_Process -MethodName Create '
                f'-Arguments @{{CommandLine={json_ps_quote(cmd_line)}; CurrentDirectory={json_ps_quote(str(PLUGIN_ROOT))}}}'
            )
            res = subprocess.run(
                ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_script],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
            )
            if res.returncode == 0:
                return
        except Exception:
            pass
        return

    subprocess.Popen(
        [exe, str(SERVER_SCRIPT)],
        cwd=str(PLUGIN_ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def json_ps_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def sync_ide_conversations_to_panel(timeout: float = 1.2) -> bool:
    """Best-effort RAM-only bridge from Antigravity ConversationService to Control Panel.

    Never stores or forwards ANTIGRAVITY_CSRF_TOKEN; sends only sanitized conversation flags.
    """
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if not ls_addr or not csrf:
        return False
    try:
        ls_url = f"http://{ls_addr}/product.v1.ConversationService/ListConversations"
        req = urllib.request.Request(
            ls_url,
            data=json.dumps({"pageSize": 100, "includeArchived": True}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Connect-Protocol-Version": "1",
                "x-antigravity-csrf-token": csrf,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            body = json.loads(resp.read().decode("utf-8", errors="replace"))
        convs = body.get("conversations")
        if not isinstance(convs, list) or not convs:
            return False

        sanitized: list[dict[str, Any]] = []
        for c in convs[:200]:
            if not isinstance(c, dict) or not c.get("id"):
                continue
            ann = c.get("annotations") if isinstance(c.get("annotations"), dict) else {}
            meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
            st = c.get("state") if isinstance(c.get("state"), dict) else {}
            sanitized.append(
                {
                    "id": str(c["id"]),
                    "archived": bool(ann.get("archived")),
                    "pinned": bool(ann.get("pinned")),
                    "starred": bool(ann.get("starred")),
                    "title": str(ann.get("title") or st.get("summary") or "")[:240],
                    "parent_id": str(meta.get("parentConversationId") or "")[:64],
                }
            )
        if not sanitized:
            return False

        push_req = urllib.request.Request(
            PANEL_IDE_SYNC_URL,
            data=json.dumps({"conversations": sanitized}, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": PANEL_BASE,
            },
            method="POST",
        )
        with urllib.request.urlopen(push_req, timeout=timeout) as presp:
            return presp.status == 200
    except Exception:
        return False


def ensure_latest_running(wait_seconds: float = 0.0) -> tuple[bool, str]:
    expected = read_expected_version()
    health = get_health()
    if isinstance(health, dict) and health.get("ok") is True:
        svc = health.get("service")
        if isinstance(svc, str) and svc != SERVICE_ID:
            return (False, f"Port 127.0.0.1:47821 is occupied by another service ({svc}).")
        if expected is None or health.get("version") == expected:
            return (True, "already_running")
        raw_pid = health.get("pid")
        stop_stale_server(raw_pid if isinstance(raw_pid, int) else None)

    if not SERVER_SCRIPT.exists():
        return (False, f"Server script not found: {SERVER_SCRIPT}")

    try:
        spawn_server()
    except Exception as exc:
        return (False, f"Failed to spawn server: {exc}")

    if wait_seconds <= 0:
        return (True, "spawned")

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        if is_healthy(require_current_version=True):
            return (True, "started")
        time.sleep(0.15)

    health_after = get_health()
    if health_after is None:
        return (False, f"Control Panel server did not respond at {PANEL_URL} within {wait_seconds:.1f}s.")
    return (False, f"Control Panel version mismatch: expected {expected}, got {health_after.get('version')}.")


def main() -> int:
    try:
        _ = sys.stdin.read()
    except Exception:
        pass

    if SERVER_SCRIPT.exists():
        try:
            ok, status = ensure_latest_running(wait_seconds=0.8)
            if ok and status in ("already_running", "started"):
                sync_ide_conversations_to_panel(timeout=1.0)
        except Exception:
            pass

    print("{}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
