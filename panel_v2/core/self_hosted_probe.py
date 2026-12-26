"""Cross-platform self-hosted server discovery and Antigravity Control Panel probing.

Pure Python 3.12 stdlib, zero external dependencies, zero disk writes.
Supports Windows (netstat + Win32_Process) and Linux/POSIX (ss/lsof + /proc).
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import platform
import re
import socket
import subprocess
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SERVICE_ID = "antigravity-control-panel"
KNOWN_PANEL_PORTS: tuple[int, ...] = tuple(range(47820, 47831))
_LOCAL_HOSTS = {"127.0.0.1", "::1", "0.0.0.0", "::", "*", "[::]", "[::1]"}
_PANEL_CMD_KEYWORDS = ("control-panel", "panel_v2", "server.py")
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_SS_PID_RE = re.compile(r"pid=(\d+)")


def _clean_env() -> dict[str, str]:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    return env


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def _split_host_port(addr: str) -> tuple[str, int] | None:
    raw = addr.strip()
    if not raw or raw.endswith(":*"):
        return None
    if raw.startswith("["):
        end_br = raw.find("]")
        if end_br <= 0 or end_br + 2 > len(raw) or raw[end_br + 1] != ":":
            return None
        host = raw[1:end_br]
        port_s = raw[end_br + 2 :]
    else:
        idx = raw.rfind(":")
        if idx <= 0:
            return None
        host = raw[:idx]
        port_s = raw[idx + 1 :]
    try:
        port = int(port_s)
    except ValueError:
        return None
    if port < 1 or port > 65535:
        return None
    return (host, port)


def _normalize_probe_host(host: str) -> str:
    h = host.strip("[]")
    if h in ("0.0.0.0", "*", "::", ""):
        return "127.0.0.1"
    return h


def probe_health_url(host: str, port: int, timeout: float = 0.25) -> dict[str, Any] | None:
    """Fetch /api/health from a local HTTP endpoint, returning parsed JSON dict or None."""
    target_host = _normalize_probe_host(host)
    url_host = f"[{target_host}]" if ":" in target_host else target_host
    url = f"http://{url_host}:{port}/api/health"
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            raw = resp.read(8192).decode("utf-8", errors="replace")
            data = json.loads(raw)
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def _probe_title_has_antigravity(host: str, port: int, timeout: float = 0.25) -> bool:
    target_host = _normalize_probe_host(host)
    url_host = f"[{target_host}]" if ":" in target_host else target_host
    url = f"http://{url_host}:{port}/"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            chunk = resp.read(4096).decode("utf-8", errors="ignore")
            m = _TITLE_RE.search(chunk)
            return bool(m and "antigravity" in m.group(1).lower())
    except Exception:
        return False


def classify_health_payload(
    payload: dict[str, Any] | None,
    *,
    host: str,
    port: int,
    timeout: float = 0.25,
) -> dict[str, Any]:
    """Identify whether a local /api/health payload belongs to an Antigravity Control Panel."""
    if not isinstance(payload, dict):
        return {
            "is_antigravity_panel": False,
            "version": None,
            "service": None,
            "pid": None,
        }

    raw_pid = payload.get("pid")
    pid = raw_pid if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) else None
    service = payload.get("service") if isinstance(payload.get("service"), str) else None

    if service == SERVICE_ID:
        ver = str(payload.get("version") or "unknown")
        return {
            "is_antigravity_panel": True,
            "version": ver,
            "service": service,
            "pid": pid,
        }

    if (
        payload.get("ok") is True
        and pid is not None
        and isinstance(payload.get("port"), int)
    ):
        has_panel_markers = (
            "device_id" in payload
            or "version" in payload
            or _probe_title_has_antigravity(host, port, timeout=timeout)
        )
        if has_panel_markers:
            ver = str(payload.get("version") or "1.x-legacy")
            return {
                "is_antigravity_panel": True,
                "version": ver,
                "service": service or "antigravity-legacy",
                "pid": pid,
            }

    return {
        "is_antigravity_panel": False,
        "version": str(payload.get("version")) if "version" in payload else None,
        "service": service,
        "pid": pid,
    }


def _query_windows_process_info(pids: set[int]) -> dict[int, tuple[str, str]]:
    if not pids:
        return {}
    pid_filter = " OR ".join(f"ProcessId={p}" for p in sorted(pids) if p > 0)
    if not pid_filter:
        return {}
    ps_cmd = (
        f"Get-CimInstance Win32_Process -Filter \"{pid_filter}\" -ErrorAction SilentlyContinue | "
        "ForEach-Object { @{pid=[int]$_.ProcessId; name=$_.Name; cmd=$_.CommandLine} } | "
        "ConvertTo-Json -Compress"
    )
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            env=_clean_env(),
            creationflags=_creation_flags(),
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        parsed = json.loads(proc.stdout)
        items = [parsed] if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
        result: dict[int, tuple[str, str]] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            pid_val = item.get("pid")
            if isinstance(pid_val, int):
                name = str(item.get("name") or "")
                cmd = str(item.get("cmd") or "")
                result[pid_val] = (name, cmd)
        return result
    except Exception:
        return {}


def _list_windows_listeners() -> list[dict[str, Any]]:
    try:
        proc = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            env=_clean_env(),
            creationflags=_creation_flags(),
        )
        if proc.returncode != 0:
            return []
    except Exception:
        return []

    raw_rows: list[tuple[str, int, int]] = []
    seen: set[tuple[str, int, int]] = set()
    pids: set[int] = set()
    for line in proc.stdout.splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0].upper() != "TCP" or parts[3].upper() != "LISTENING":
            continue
        parsed_ep = _split_host_port(parts[1])
        if parsed_ep is None:
            continue
        host, port = parsed_ep
        if port < 1024 or host not in _LOCAL_HOSTS:
            continue
        try:
            pid = int(parts[4])
        except ValueError:
            continue
        key = (host, port, pid)
        if key in seen:
            continue
        seen.add(key)
        raw_rows.append(key)
        if pid > 0:
            pids.add(pid)

    proc_map = _query_windows_process_info(pids)
    out: list[dict[str, Any]] = []
    for host, port, pid in sorted(raw_rows, key=lambda r: (r[1], r[0], r[2])):
        name, cmd = proc_map.get(pid, ("", ""))
        out.append(
            {
                "host": host,
                "port": port,
                "pid": pid,
                "process": name,
                "cmdline": cmd[:260],
            }
        )
    return out


def _read_proc_linux(pid: int) -> tuple[str, str]:
    if pid <= 0:
        return ("", "")
    comm = ""
    cmdline = ""
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        pass
    try:
        raw_cmd = Path(f"/proc/{pid}/cmdline").read_bytes()
        cmdline = raw_cmd.replace(b"\x00", b" ").decode("utf-8", errors="ignore").strip()
    except OSError:
        pass
    return (comm, cmdline)


def _list_posix_listeners() -> list[dict[str, Any]]:
    raw_rows: list[tuple[str, int, int, str]] = []
    seen: set[tuple[str, int, int]] = set()

    try:
        proc = subprocess.run(
            ["ss", "-ltnp"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            env=_clean_env(),
        )
        if proc.returncode == 0:
            for line in proc.stdout.splitlines()[1:]:
                parts = line.split()
                if len(parts) < 4:
                    continue
                parsed_ep = _split_host_port(parts[3])
                if parsed_ep is None:
                    continue
                host, port = parsed_ep
                if port < 1024 or host not in _LOCAL_HOSTS:
                    continue
                pid = 0
                m = _SS_PID_RE.search(line)
                if m:
                    pid = int(m.group(1))
                key = (host, port, pid)
                if key not in seen:
                    seen.add(key)
                    raw_rows.append((host, port, pid, ""))
    except Exception:
        pass

    if not raw_rows:
        try:
            proc = subprocess.run(
                ["lsof", "-iTCP", "-sTCP:LISTEN", "-nP"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
                env=_clean_env(),
            )
            if proc.returncode == 0:
                for line in proc.stdout.splitlines()[1:]:
                    parts = line.split()
                    if len(parts) < 9:
                        continue
                    proc_name = parts[0]
                    try:
                        pid = int(parts[1])
                    except ValueError:
                        pid = 0
                    ep_tok = parts[8]
                    if ep_tok.startswith("*:"):
                        ep_tok = "0.0.0.0:" + ep_tok[2:]
                    parsed_ep = _split_host_port(ep_tok)
                    if parsed_ep is None:
                        continue
                    host, port = parsed_ep
                    if port < 1024 or host not in _LOCAL_HOSTS:
                        continue
                    key = (host, port, pid)
                    if key not in seen:
                        seen.add(key)
                        raw_rows.append((host, port, pid, proc_name))
        except Exception:
            pass

    out: list[dict[str, Any]] = []
    for host, port, pid, hint_name in sorted(raw_rows, key=lambda r: (r[1], r[0], r[2])):
        comm, cmd = _read_proc_linux(pid)
        out.append(
            {
                "host": host,
                "port": port,
                "pid": pid,
                "process": comm or hint_name,
                "cmdline": cmd[:260],
            }
        )
    return out


def list_listening_tcp_servers() -> list[dict[str, Any]]:
    """Return deduplicated local TCP LISTEN sockets (port >= 1024)."""
    if os.name == "nt":
        return _list_windows_listeners()
    return _list_posix_listeners()


def _is_tcp_port_open(host: str, port: int, timeout: float = 0.2) -> bool:
    target = _normalize_probe_host(host)
    try:
        with socket.create_connection((target, port), timeout=timeout):
            return True
    except OSError:
        return False


def preflight_port_check(
    host: str,
    port: int,
    expected_version: str,
    *,
    timeout: float = 0.25,
) -> dict[str, Any]:
    """Check whether target host:port is free, occupied by this panel, another version, or foreign service."""
    if not _is_tcp_port_open(host, port, timeout=timeout):
        return {
            "status": "free",
            "host": host,
            "port": port,
            "expected_version": expected_version,
            "owner": None,
            "health": None,
        }

    health = probe_health_url(host, port, timeout=timeout)
    classified = classify_health_payload(health, host=host, port=port, timeout=timeout)

    owner: dict[str, Any] | None = None
    for srv in list_listening_tcp_servers():
        if srv["port"] == port:
            owner = srv
            break

    if classified["is_antigravity_panel"]:
        found_ver = classified["version"]
        status = (
            "same_panel_same_version"
            if found_ver == expected_version
            else "same_panel_other_version"
        )
    else:
        status = "foreign_service"

    return {
        "status": status,
        "host": host,
        "port": port,
        "expected_version": expected_version,
        "owner": owner,
        "health": health,
        "classified": classified,
    }


def _is_panel_probe_candidate(srv: dict[str, Any], current_port: int) -> bool:
    port = int(srv.get("port") or 0)
    if port <= 0 or port == current_port:
        return False
    if port in KNOWN_PANEL_PORTS:
        return True
    proc = str(srv.get("process") or "").lower()
    cmd = str(srv.get("cmdline") or "").lower()
    if "python" in proc and any(kw in cmd for kw in _PANEL_CMD_KEYWORDS):
        return True
    return False


def discover_self_hosted_servers(
    current_host: str,
    current_port: int,
    current_version: str,
    *,
    probe_timeout: float = 0.25,
) -> dict[str, Any]:
    """Inspect active local TCP listeners and probe candidate ports for other Antigravity panels."""
    listeners = list_listening_tcp_servers()
    own_pid = os.getpid()

    candidates = [srv for srv in listeners if _is_panel_probe_candidate(srv, current_port)]
    probe_results: dict[tuple[str, int, int], dict[str, Any]] = {}

    def _probe_one(srv: dict[str, Any]) -> tuple[tuple[str, int, int], dict[str, Any]]:
        payload = probe_health_url(srv["host"], srv["port"], timeout=probe_timeout)
        classified = classify_health_payload(
            payload, host=srv["host"], port=srv["port"], timeout=probe_timeout
        )
        return ((srv["host"], srv["port"], srv["pid"]), classified)

    if candidates:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(candidates))) as pool:
            for key, info in pool.map(_probe_one, candidates):
                probe_results[key] = info

    enriched: list[dict[str, Any]] = []
    other_panels: list[dict[str, Any]] = []
    port_conflict = False

    for srv in listeners:
        key = (srv["host"], srv["port"], srv["pid"])
        is_current = srv["port"] == current_port and (srv["pid"] == own_pid or srv["pid"] == 0)
        if srv["port"] == current_port and srv["pid"] not in (0, own_pid):
            port_conflict = True

        if is_current:
            is_ag = True
            panel_ver: str | None = current_version
        else:
            info = probe_results.get(key)
            is_ag = bool(info and info["is_antigravity_panel"])
            panel_ver = info["version"] if info else None

        version_mismatch = bool(is_ag and not is_current and panel_ver != current_version)
        row = {
            "host": srv["host"],
            "port": srv["port"],
            "pid": srv["pid"],
            "process": srv["process"],
            "cmdline": srv["cmdline"],
            "is_current_panel": is_current,
            "is_antigravity_panel": is_ag,
            "panel_version": panel_ver,
            "version_mismatch": version_mismatch,
        }
        enriched.append(row)
        if is_ag and not is_current:
            other_panels.append(row)

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.system(),
        "current_host": current_host,
        "current_port": current_port,
        "current_version": current_version,
        "port_conflict": port_conflict,
        "total_listeners": len(enriched),
        "servers": enriched[:50],
        "other_antigravity_panels": other_panels,
    }
