"""Cross-OS Open Portable Kit Bootstrap & Preset Installer (pure Python 3.12+ stdlib).

Installs and configures Antigravity Control Panel v2 and its bundled plugins across
Windows, Linux, and macOS without external dependencies or hardcoded personal paths.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

KIT_VERSION = "2.6.0"
RECEIPT_FILENAME = "open_portable_kit_receipt.json"

PLUGIN_SOURCES: dict[str, str] = {
    "control-panel": "panel_v2",
    "smart-router": "plugins/smart-router",
    "model-escalation-advisor": "plugins/model-escalation-advisor",
    "second-opinion": "plugins/second-opinion",
    "context-memory": "plugins/context-memory",
    "plugin-sync-audit": "plugins/plugin-sync-audit",
}

PRESETS: dict[str, list[str]] = {
    "minimal": ["control-panel"],
    "economy": ["control-panel", "smart-router", "model-escalation-advisor"],
    "full": [
        "control-panel",
        "smart-router",
        "model-escalation-advisor",
        "second-opinion",
        "context-memory",
        "plugin-sync-audit",
    ],
}

SKIP_DIRS = frozenset({".git", "__pycache__", ".venv", ".venv-mcp", ".pytest_cache", "node_modules"})
SKIP_SUFFIXES = (".pyc", ".pyo", ".tmp", ".bak")

SYNC_GITIGNORE = """# Never commit API keys, secrets, tokens, or virtual environments
secrets/
second_opinion_keys.json
*secret*
*keys*.json
*.key
*.pem
.env
.env.*
__pycache__/
*.py[cod]
.venv/
.venv-mcp/
.pytest_cache/
"""


def resolve_gemini_home(override: Path | None = None) -> Path:
    if override is not None:
        return override
    env = os.environ.get("AG_GEMINI_HOME", "").strip()
    return Path(env).expanduser() if env else (Path.home() / ".gemini")


def detect_os_name() -> str:
    sys_name = platform.system().lower()
    if sys_name.startswith("win") or os.name == "nt":
        return "windows"
    if sys_name == "darwin":
        return "macos"
    return "linux"


def detect_environment(*, gemini_home: Path | None = None) -> dict[str, Any]:
    """Inspect host OS, Python 3.12+, and optional CLI tools with zero disk writes."""
    g_home = resolve_gemini_home(gemini_home)
    vi = sys.version_info
    tools = {
        name: shutil.which(name)
        for name in ("git", "uv", "uvx", "node", "npx")
    }
    return {
        "os": detect_os_name(),
        "platform": platform.platform(),
        "hostname": _safe_hostname(),
        "python_version": f"{vi.major}.{vi.minor}.{vi.micro}",
        "python_executable": sys.executable,
        "python_ok": (vi.major, vi.minor) >= (3, 12),
        "gemini_home": str(g_home),
        "tools": {k: {"available": bool(v), "path": v or ""} for k, v in tools.items()},
        "presets": PRESETS,
    }


def _safe_hostname() -> str:
    raw = os.environ.get("AG_DEVICE_ID", "").strip() or socket.gethostname() or "WORKSTATION"
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-")
    return cleaned or "WORKSTATION"


def _atomic_write_json(path: Path, data: dict[str, Any], *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        if mode is not None and os.name != "nt":
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            try:
                os.remove(tmp_name)
            except OSError:
                pass
        raise


def _copy_plugin_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if item.suffix.lower() in SKIP_SUFFIXES:
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(item, target)


def _rewrite_hooks_json(plugin_dir: Path, python_exe: str) -> None:
    hooks_file = plugin_dir / "hooks.json"
    if not hooks_file.is_file():
        return
    data = json.loads(hooks_file.read_text(encoding="utf-8"))

    def patch_cmd(obj: Any) -> Any:
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k == "command" and isinstance(v, str):
                    m = re.match(r"^\s*python(?:3)?\s+scripts[\\/]([A-Za-z0-9_.-]+\.py)\s*$", v)
                    if m:
                        script_abs = plugin_dir / "scripts" / m.group(1)
                        out[k] = f'"{python_exe}" "{script_abs}"'
                        continue
                out[k] = patch_cmd(v)
            return out
        if isinstance(obj, list):
            return [patch_cmd(x) for x in obj]
        return obj

    _atomic_write_json(hooks_file, patch_cmd(data))


def _rewrite_mcp_config(plugin_dir: Path) -> None:
    mcp_file = plugin_dir / "mcp_config.json"
    if not mcp_file.is_file():
        return
    data = json.loads(mcp_file.read_text(encoding="utf-8"))
    uv_bin = shutil.which("uv") or "uv"
    servers = data.get("mcpServers")
    if isinstance(servers, dict):
        for srv in servers.values():
            if not isinstance(srv, dict):
                continue
            if srv.get("command") == "uv":
                srv["command"] = uv_bin
            args = srv.get("args")
            if isinstance(args, list):
                srv["args"] = [
                    str(plugin_dir / "server.py") if a == "server.py" else a
                    for a in args
                ]
    _atomic_write_json(mcp_file, data)


def install_preset(
    preset: str,
    *,
    kit_root: Path | None = None,
    gemini_home: Path | None = None,
    python_exe: str | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Idempotently install a kit preset (`minimal`, `economy`, or `full`)."""
    if preset not in PRESETS:
        raise ValueError(f"Unknown preset '{preset}'. Choose from: {', '.join(PRESETS)}")

    root = (kit_root or Path(__file__).resolve().parent).resolve()
    g_home = resolve_gemini_home(gemini_home)
    py_exe = python_exe or sys.executable
    selected = list(PRESETS[preset])

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "preset": preset,
            "gemini_home": str(g_home),
            "plugins": selected,
        }

    plugins_target_root = g_home / "config" / "plugins"
    journals_dir = g_home / "memory" / "journals"
    secrets_dir = g_home / "secrets"

    plugins_target_root.mkdir(parents=True, exist_ok=True)
    journals_dir.mkdir(parents=True, exist_ok=True)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(secrets_dir, 0o700)
        except OSError:
            pass

    installed: list[str] = []
    for pid in selected:
        src_dir = root / PLUGIN_SOURCES[pid]
        if not src_dir.is_dir():
            raise FileNotFoundError(f"Missing plugin source directory: {src_dir}")
        dst_dir = plugins_target_root / pid
        _copy_plugin_tree(src_dir, dst_dir)
        _rewrite_hooks_json(dst_dir, py_exe)
        _rewrite_mcp_config(dst_dir)
        installed.append(pid)

    # Create initial device journal only if none exists for this device
    journal_path = journals_dir / f"journal-{_safe_hostname()}.txt"
    if not journal_path.exists():
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        journal_path.write_text(
            f"# Device Journal ({_safe_hostname()})\n"
            f"[{ts}] Initialized Open Portable Kit v{KIT_VERSION} (preset={preset}). "
            f"#used(control-panel, initial setup)\n",
            encoding="utf-8",
        )

    receipt_path = g_home / RECEIPT_FILENAME
    existing_installed: set[str] = set()
    if receipt_path.is_file():
        try:
            prev = json.loads(receipt_path.read_text(encoding="utf-8"))
            existing_installed.update(prev.get("managed_plugins", []))
        except Exception:
            pass
    managed = sorted(existing_installed | set(installed))

    _atomic_write_json(
        receipt_path,
        {
            "kit_version": KIT_VERSION,
            "preset": preset,
            "installed_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "python_executable": py_exe,
            "managed_plugins": managed,
        },
    )

    return {
        "ok": True,
        "dry_run": False,
        "preset": preset,
        "gemini_home": str(g_home),
        "installed": installed,
        "journal_path": str(journal_path),
        "receipt_path": str(receipt_path),
    }


def reset_installation(*, gemini_home: Path | None = None) -> dict[str, Any]:
    """Remove only plugins installed by Open Portable Kit, preserving secrets, memory DB, and journals."""
    g_home = resolve_gemini_home(gemini_home)
    receipt_path = g_home / RECEIPT_FILENAME
    plugins_root = g_home / "config" / "plugins"

    managed: list[str] = list(PLUGIN_SOURCES.keys())
    if receipt_path.is_file():
        try:
            data = json.loads(receipt_path.read_text(encoding="utf-8"))
            if isinstance(data.get("managed_plugins"), list):
                managed = [str(x) for x in data["managed_plugins"] if str(x) in PLUGIN_SOURCES]
        except Exception:
            pass

    removed: list[str] = []
    for pid in managed:
        target = plugins_root / pid
        if target.is_dir():
            shutil.rmtree(target)
            removed.append(pid)

    if receipt_path.exists():
        receipt_path.unlink()

    return {
        "ok": True,
        "gemini_home": str(g_home),
        "removed_plugins": removed,
        "preserved": ["memory/context.db", "memory/journals/", "secrets/"],
    }


def init_local_sync_repo(*, gemini_home: Path | None = None) -> dict[str, Any]:
    """Initialize a secret-safe local Git sync repository at ~/.gemini/sync-repo."""
    g_home = resolve_gemini_home(gemini_home)
    sync_dir = g_home / "sync-repo"
    sync_dir.mkdir(parents=True, exist_ok=True)
    gitignore = sync_dir / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(SYNC_GITIGNORE, encoding="utf-8")

    git_bin = shutil.which("git")
    if not git_bin:
        return {
            "ok": True,
            "status": "no_git",
            "sync_dir": str(sync_dir),
            "detail": "Created sync-repo and .gitignore, but git executable was not found in PATH.",
        }

    if (sync_dir / ".git").exists():
        return {
            "ok": True,
            "status": "already_initialized",
            "sync_dir": str(sync_dir),
        }

    proc = subprocess.run(
        [git_bin, "init", str(sync_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
    )
    return {
        "ok": proc.returncode == 0,
        "status": "initialized" if proc.returncode == 0 else "git_error",
        "sync_dir": str(sync_dir),
        "detail": (proc.stdout or proc.stderr).strip(),
    }


def check_panel_health(*, port: int = 47821, timeout: float = 1.5) -> dict[str, Any]:
    url = f"http://127.0.0.1:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {"running": True, "url": f"http://127.0.0.1:{port}", "health": payload}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"running": False, "url": f"http://127.0.0.1:{port}", "error": str(exc)}


def start_panel_background(*, gemini_home: Path | None = None, port: int = 47821) -> dict[str, Any]:
    g_home = resolve_gemini_home(gemini_home)
    installed_ensure = g_home / "config" / "plugins" / "control-panel" / "scripts" / "ensure_running.py"
    local_ensure = Path(__file__).resolve().parent / "panel_v2" / "scripts" / "ensure_running.py"
    target = installed_ensure if installed_ensure.is_file() else local_ensure
    if not target.is_file():
        return {"ok": False, "error": f"ensure_running.py not found at {target}"}

    env = os.environ.copy()
    env["AG_PANEL_PORT"] = str(port)
    if os.name != "nt":
        env["AG_ENABLE_TRAY"] = "0"
    subprocess.run(
        [sys.executable, str(target)],
        env=env,
        capture_output=True,
        text=True,
        timeout=8,
    )
    return check_panel_health(port=port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Open Portable Kit cross-OS installer for Antigravity Control Panel v2 & bundled plugins."
    )
    parser.add_argument("--check", action="store_true", help="Inspect OS, Python 3.12+, and optional CLI tools (0 disk writes).")
    parser.add_argument("--preset", choices=tuple(PRESETS.keys()), help="Install preset: minimal, economy, or full.")
    parser.add_argument("--dry-run", action="store_true", help="Preview preset installation with zero disk writes.")
    parser.add_argument("--no-start", action="store_true", help="Do not auto-start the Control Panel after installing a preset.")
    parser.add_argument("--init-sync-repo", action="store_true", help="Initialize a local Git sync repo at ~/.gemini/sync-repo.")
    parser.add_argument("--reset", action="store_true", help="Remove kit-managed plugins while preserving user data & secrets.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("AG_PANEL_PORT", "47821")), help="Loopback port (default: 47821).")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")
    args = parser.parse_args(argv)

    result: dict[str, Any]
    if args.reset:
        result = reset_installation()
    elif args.preset:
        result = install_preset(args.preset, dry_run=args.dry_run)
        if not args.dry_run and not args.no_start:
            result["panel"] = start_panel_background(port=args.port)
        if args.init_sync_repo and not args.dry_run:
            result["sync_repo"] = init_local_sync_repo()
    elif args.init_sync_repo:
        result = init_local_sync_repo()
    else:
        result = detect_environment()
        result["panel"] = check_panel_health(port=args.port)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        for k, v in result.items():
            print(f"{k}: {json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
