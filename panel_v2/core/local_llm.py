"""Local LLM ("Backdoor / Запасная дверь") lifecycle manager for Control Panel.

Pure Python 3.12 stdlib, zero external dependencies, loopback-only (127.0.0.1:8080).
Degrades safely when PolyStrata / local-llm is not installed on the current machine,
and performs zero disk writes on fresh boot.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

from core import self_hosted_probe

DEFAULT_PORT = 8080
DEFAULT_HOST = "127.0.0.1"
DEFAULT_IDLE_TIMEOUT_MIN = 15
ALLOWED_IDLE_TIMEOUTS = (0, 5, 10, 15, 30, 60)


def _gemini_home() -> Path:
    override = os.environ.get("AG_GEMINI_HOME", "").strip()
    return Path(override) if override else (Path.home() / ".gemini")


def _prefs_path() -> Path:
    return _gemini_home() / "control-panel" / "local_llm_prefs.json"


def _local_llm_root() -> Path:
    override = os.environ.get("AG_LOCAL_LLM_ROOT", "").strip()
    if override:
        return Path(override)
    if os.name == "nt":
        return Path(r"C:\Antigravity\local-llm")
    return Path.home() / "Antigravity" / "local-llm"


def _creation_flags() -> int:
    if os.name == "nt":
        return int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
    return 0


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".lllm_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _load_idle_timeout() -> int:
    p = _prefs_path()
    try:
        if p.is_file():
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("idle_timeout_minutes"), int):
                val = raw["idle_timeout_minutes"]
                if 0 <= val <= 240:
                    return val
    except Exception:
        pass
    return DEFAULT_IDLE_TIMEOUT_MIN


def _save_idle_timeout(minutes: int) -> int:
    val = max(0, min(240, int(minutes)))
    _atomic_write_json(_prefs_path(), {"idle_timeout_minutes": val})
    return val


def _discover_install() -> dict[str, Any]:
    root = _local_llm_root()
    poly_term = root / "PolyStrata" / "terminal"
    server_py = poly_term / "serve" / "server.py"
    if os.name == "nt":
        py_exe = poly_term / ".venv" / "Scripts" / "python.exe"
    else:
        py_exe = poly_term / ".venv" / "bin" / "python"

    config_path = poly_term / "strata-qwen36-ud-q3_k_m.json"
    if not config_path.is_file() and poly_term.is_dir():
        candidates = sorted(poly_term.glob("strata-*.json"))
        if candidates:
            config_path = candidates[0]

    installed = py_exe.is_file() and server_py.is_file() and config_path.is_file()
    model_name = "qwen3.6-35b-a3b-ud-q3_k_m"
    display_name = "Qwen3.6-35B-A3B UD-Q3_K_M"
    port = DEFAULT_PORT
    log_path = poly_term / "strata-qwen36-ud-q3_k_m.log"

    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8-sig"))
            if isinstance(cfg, dict):
                model_name = str(cfg.get("model_name") or model_name)
                display_name = str(cfg.get("display_name") or display_name)
                if isinstance(cfg.get("port"), int) and 1024 <= cfg["port"] <= 65535:
                    port = cfg["port"]
                if isinstance(cfg.get("log"), str) and cfg["log"].strip():
                    log_path = Path(cfg["log"].strip())
        except Exception:
            pass

    return {
        "installed": installed,
        "root": str(root),
        "terminal_dir": str(poly_term),
        "python_exe": str(py_exe),
        "server_py": str(server_py),
        "config_path": str(config_path),
        "log_path": str(log_path),
        "model_name": model_name,
        "display_name": display_name,
        "port": port,
        "url": f"http://{DEFAULT_HOST}:{port}",
    }


def probe_health(port: int = DEFAULT_PORT, timeout: float = 0.25) -> dict[str, Any] | None:
    url = f"http://{DEFAULT_HOST}:{port}/health"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            raw = resp.read(4096).decode("utf-8", errors="replace")
            data = json.loads(raw)
            return data if isinstance(data, dict) else {"ok": True}
    except Exception:
        return None


def _kill_pid_tree(pid: int) -> None:
    if pid <= 0:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=8,
                creationflags=_creation_flags(),
            )
        except Exception:
            pass
    else:
        try:
            os.kill(pid, 15)
        except OSError:
            pass


class LocalLLMManager:
    """Thread-safe controller for starting, stopping, and idle-unloading local PolyStrata."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[Any] | None = None
        self._started_at: float = 0.0
        self._last_activity_at: float = 0.0
        self._idle_timeout_minutes: int = _load_idle_timeout()
        self._last_error: str = ""
        self._stop_event = threading.Event()
        self._watchdog_thread: threading.Thread | None = None

    def _ensure_watchdog(self) -> None:
        if self._watchdog_thread is not None and self._watchdog_thread.is_alive():
            return
        self._stop_event.clear()
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True)
        self._watchdog_thread.start()

    def shutdown(self) -> None:
        self._stop_event.set()

    def _current_activity_ts(self, info: dict[str, Any]) -> float:
        ts = max(self._started_at, self._last_activity_at)
        log_p = Path(info["log_path"])
        try:
            if log_p.is_file():
                ts = max(ts, log_p.stat().st_mtime)
        except OSError:
            pass
        return ts

    def _watchdog_loop(self) -> None:
        while not self._stop_event.wait(15.0):
            try:
                with self._lock:
                    timeout_min = self._idle_timeout_minutes
                    proc = self._proc
                    if timeout_min <= 0:
                        continue
                    if proc is None or proc.poll() is not None:
                        continue
                    info = _discover_install()
                    last_ts = self._current_activity_ts(info)
                    if last_ts <= 0:
                        continue
                    idle_sec = time.time() - last_ts
                if idle_sec >= timeout_min * 60:
                    self.stop()
            except Exception:
                pass

    def get_status(self) -> dict[str, Any]:
        info = _discover_install()
        port = int(info["port"])
        health = probe_health(port=port, timeout=0.25)

        with self._lock:
            proc = self._proc
            proc_alive = proc is not None and proc.poll() is None
            if proc is not None and not proc_alive:
                self._proc = None
            pid = proc.pid if proc_alive and proc is not None else None
            timeout_min = self._idle_timeout_minutes
            last_err = self._last_error

            if health is not None:
                status = "online" if health.get("loaded", True) else "starting"
            elif proc_alive:
                status = "starting"
            else:
                status = "offline"

            idle_remaining: int | None = None
            if status == "online" and timeout_min > 0:
                last_ts = self._current_activity_ts(info)
                if last_ts > 0:
                    rem = int(round(timeout_min * 60 - (time.time() - last_ts)))
                    idle_remaining = max(0, rem)

        return {
            "installed": info["installed"],
            "status": status,
            "url": info["url"],
            "port": port,
            "model": info["model_name"],
            "display_name": info["display_name"],
            "root": info["root"],
            "pid": pid,
            "managed_by_panel": pid is not None,
            "idle_timeout_minutes": timeout_min,
            "idle_remaining_seconds": idle_remaining,
            "allowed_timeouts": list(ALLOWED_IDLE_TIMEOUTS),
            "last_error": last_err,
        }

    def set_idle_timeout(self, minutes: Any) -> dict[str, Any]:
        try:
            val = int(minutes)
        except (TypeError, ValueError) as exc:
            raise ValueError("idle_timeout_minutes must be an integer") from exc
        saved = _save_idle_timeout(val)
        with self._lock:
            self._idle_timeout_minutes = saved
            if saved > 0 and self._proc is not None and self._proc.poll() is None:
                self._last_activity_at = time.time()
                self._ensure_watchdog()
        return {"ok": True, "local_llm": self.get_status()}

    def start(self) -> dict[str, Any]:
        info = _discover_install()
        if not info["installed"]:
            return {
                "ok": False,
                "error": f"Local LLM not installed at {info['root']}",
                "local_llm": self.get_status(),
            }

        port = int(info["port"])
        existing = probe_health(port=port, timeout=0.3)
        if existing is not None:
            with self._lock:
                self._last_activity_at = time.time()
                self._last_error = ""
            return {"ok": True, "already_running": True, "local_llm": self.get_status()}

        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return {"ok": True, "already_starting": True, "local_llm": self.get_status()}
            try:
                cmd = [
                    info["python_exe"],
                    info["server_py"],
                    "--engine",
                    "strata",
                    "--config",
                    info["config_path"],
                    "--port",
                    str(port),
                ]
                proc = subprocess.Popen(
                    cmd,
                    cwd=info["terminal_dir"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=_creation_flags(),
                )
                self._proc = proc
                now = time.time()
                self._started_at = now
                self._last_activity_at = now
                self._last_error = ""
                if self._idle_timeout_minutes > 0:
                    self._ensure_watchdog()
            except Exception as exc:
                self._last_error = str(exc)
                return {"ok": False, "error": str(exc), "local_llm": self.get_status()}

        return {"ok": True, "started": True, "local_llm": self.get_status()}

    def stop(self) -> dict[str, Any]:
        info = _discover_install()
        port = int(info["port"])
        killed_pids: list[int] = []

        with self._lock:
            proc = self._proc
            self._proc = None
            self._started_at = 0.0
            self._last_activity_at = 0.0

        if proc is not None and proc.poll() is None:
            _kill_pid_tree(proc.pid)
            killed_pids.append(proc.pid)

        # Also safely stop an externally launched PolyStrata instance on the configured port.
        if probe_health(port=port, timeout=0.25) is not None:
            for srv in self_hosted_probe.list_listening_tcp_servers():
                if int(srv.get("port") or 0) != port:
                    continue
                pid = int(srv.get("pid") or 0)
                cmd = str(srv.get("cmdline") or "").lower()
                pname = str(srv.get("process") or "").lower()
                if pid > 0 and ("strata" in cmd or "polystrata" in cmd or "strata-poly" in pname):
                    _kill_pid_tree(pid)
                    killed_pids.append(pid)

        return {"ok": True, "stopped_pids": killed_pids, "local_llm": self.get_status()}
