"""Portable bridge for existing Antigravity Control Panel modules.

All paths resolve dynamically from AG_GEMINI_HOME (default: ~/.gemini) and
AG_WINDOWS_MCP_CONFIG (default: ~/.windows-mcp/config.toml), with safe degradation
when optional plugins or scripts are not installed.
Zero hardcoded usernames, hostnames, or private repository URLs.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core import plugin_sync_audit
from core.state_prefs import get_device_id

SMART_ROUTER_DEFAULTS: dict[str, Any] = {
    "auto_routing": True,
    "safety_gate": True,
    "pro_escalation": True,
    "show_badge": True,
    "trivial_max_chars": 90,
    "deep_min_chars": 450,
    "guard_ssh": True,
    "guard_kernel": True,
    "guard_services": True,
    "guard_db": True,
    "guard_git": True,
    "guard_registry": True,
    # v2: Pre-Flight filter + overkill lock + plugin profile
    "preflight_ai": False,
    "overkill_lock": True,
    "plugin_profile": "standard",
    "preflight_groq_model": "openai/gpt-oss-20b",
    "preflight_openrouter_model": "openrouter/free",
}
SMART_ROUTER_ENUMS: dict[str, tuple[str, ...]] = {
    "plugin_profile": ("economy", "standard", "ui", "marathon"),
}
SMART_ROUTER_MODEL_KEYS = ("preflight_groq_model", "preflight_openrouter_model")
_MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/\-]{1,100}$")
SMART_ROUTER_HEAVY_PLUGINS = (
    "ponytail",
    "superpowers",
    "chrome-devtools-plugin",
    "windows-desktop",
    "graphify",
    "context7",
    "context-mode",
    "markitdown",
)
SMART_ROUTER_PROFILES: dict[str, tuple[str, ...]] = {
    "economy": ("ponytail",),
    "standard": ("ponytail", "context7", "graphify", "context-mode", "markitdown"),
    "ui": ("ponytail", "chrome-devtools-plugin", "windows-desktop", "context7", "context-mode"),
    "marathon": ("superpowers", "chrome-devtools-plugin", "windows-desktop", "graphify", "context7", "context-mode", "markitdown"),
}
SMART_ROUTER_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "trivial_max_chars": (40, 200),
    "deep_min_chars": (200, 1000),
}

MODEL_ESCALATION_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "sub_llm_enabled": True,
    "pause_before_run": False,
    "timeout_seconds": 2.5,
    "cache_ttl_seconds": 86400,
    "groq_model": "openai/gpt-oss-20b",
    "openrouter_model": "openrouter/free",
}

WINDOWS_MCP_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "policy": "relaxed",
    "idle_timeout_seconds": 10.0,
}

SECOND_OPINION_DEFAULTS: dict[str, Any] = {
    "enabled": True,
    "primary_provider": "groq",
    "auto_failover": True,
    "groq_model": "openai/gpt-oss-120b",
    "openrouter_model": "openrouter/free",
    "timeout_seconds": 45,
    "local_llm_fallback": True,
    "local_llm_url": "http://127.0.0.1:8080",
    "local_llm_model": "qwen3.6-35b-a3b-ud-q3_k_m",
    "local_probe_timeout_seconds": 0.4,
}


def gemini_home() -> Path:
    override = os.environ.get("AG_GEMINI_HOME", "").strip()
    return Path(override) if override else (Path.home() / ".gemini")


def plugins_dir() -> Path:
    return gemini_home() / "config" / "plugins"


def memory_db() -> Path:
    return gemini_home() / "memory" / "context.db"


def journals_dir() -> Path:
    return gemini_home() / "memory" / "journals"


def backup_script() -> Path:
    return gemini_home() / "infra" / "backup.ps1"


def sync_script() -> Path:
    return gemini_home() / "sync-repo" / "sync.ps1"


def infra_repo() -> Path:
    return gemini_home() / "backups" / "infra-repo"


def smart_router_state_path() -> Path:
    return gemini_home() / "smart-router" / "state.json"


def model_escalation_state_path() -> Path:
    return gemini_home() / "model-escalation-advisor" / "state.json"


def model_escalation_cache_path() -> Path:
    override = os.environ.get("AG_ESCALATION_CACHE_PATH", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "ag_model_escalation_cache.json"


def windows_mcp_config() -> Path:
    override = os.environ.get("AG_WINDOWS_MCP_CONFIG", "").strip()
    return Path(override) if override else (Path.home() / ".windows-mcp" / "config.toml")


def second_opinion_config() -> Path:
    return gemini_home() / "second-opinion" / "config.json"


def second_opinion_secrets() -> Path:
    return gemini_home() / "secrets" / "second_opinion_keys.json"


def optional_projects_config() -> Path:
    return gemini_home() / "local" / "optional_projects.json"


def oxypet_dir() -> Path:
    override = os.environ.get("AG_OXYPET_DIR", "").strip()
    return Path(override) if override else (gemini_home() / "antigravity" / "scratch" / "oxypet")


def _atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    """Atomically write UTF-8 text via temp file + os.replace, with brief Windows retry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".ag_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if mode is not None and os.name != "nt":
            os.chmod(tmp_name, mode)
        last_err: OSError | None = None
        for attempt in range(3):
            try:
                os.replace(tmp_name, path)
                last_err = None
                break
            except PermissionError as exc:
                last_err = exc
                time.sleep(0.02 * (attempt + 1))
        if last_err is not None:
            raise last_err
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_env_path() -> dict[str, str]:
    env = os.environ.copy()
    machine = ""
    user = ""
    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
            ) as k:
                machine = str(winreg.QueryValueEx(k, "Path")[0])
        except Exception:
            pass
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Environment") as k:
                user = str(winreg.QueryValueEx(k, "Path")[0])
        except Exception:
            pass
    sep = ";" if os.name == "nt" else ":"
    parts = [p for p in (machine, user, env.get("PATH", "")) if p]
    if parts:
        env["PATH"] = sep.join(parts)
    return env


def _find_tool(name: str, fallbacks: tuple[str, ...], env: dict[str, str]) -> str:
    found = shutil.which(name, path=env.get("PATH", ""))
    if found and Path(found).is_file():
        return found
    for item in fallbacks:
        if Path(item).is_file():
            return item
    return ""


def _run_tool(cmd: list[str], env: dict[str, str], timeout: int = 60) -> subprocess.CompletedProcess[str]:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=flags,
        timeout=timeout,
    )


# ---------------------------------------------------------------------------
# Smart Router & Safety Gate
# ---------------------------------------------------------------------------
def _normalize_smart_router(raw: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(SMART_ROUTER_DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for k, v in SMART_ROUTER_DEFAULTS.items():
        if isinstance(v, bool) and isinstance(raw.get(k), bool):
            out[k] = raw[k]
    for k, (lo, hi) in SMART_ROUTER_INT_BOUNDS.items():
        if k in raw:
            try:
                out[k] = max(lo, min(hi, int(raw[k])))
            except (TypeError, ValueError):
                pass
    for k, allowed in SMART_ROUTER_ENUMS.items():
        if raw.get(k) in allowed:
            out[k] = raw[k]
    for k in SMART_ROUTER_MODEL_KEYS:
        v = raw.get(k)
        if isinstance(v, str) and _MODEL_ID_RE.match(v.strip()):
            out[k] = v.strip()
    return out


def _smart_router_plugin_status(profile: str) -> list[dict[str, Any]]:
    """Read-only view of heavy plugins: installed / enabled / wanted by the selected profile."""
    cfg_plugins: dict[str, Any] = {}
    try:
        data = json.loads((gemini_home() / "config" / "config.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("plugins"), dict):
            cfg_plugins = data["plugins"]
    except Exception:
        pass
    wanted = set(SMART_ROUTER_PROFILES.get(profile, SMART_ROUTER_PROFILES["standard"]))
    rows: list[dict[str, Any]] = []
    for name in SMART_ROUTER_HEAVY_PLUGINS:
        installed = (plugins_dir() / name).is_dir()
        entry = cfg_plugins.get(name)
        enabled = installed and not (isinstance(entry, dict) and entry.get("enabled") is False)
        rows.append({"name": name, "installed": installed, "enabled": enabled, "wanted": name in wanted})
    return rows


def load_smart_router() -> dict[str, Any]:
    installed = (plugins_dir() / "smart-router").is_dir() or smart_router_state_path().is_file()
    raw: dict[str, Any] | None = None
    sp = smart_router_state_path()
    if sp.is_file():
        try:
            parsed = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                raw = parsed
        except Exception:
            pass
    res = _normalize_smart_router(raw)
    res["installed"] = installed
    res["plugins"] = _smart_router_plugin_status(res["plugin_profile"])
    return res


def save_smart_router(patch: dict[str, Any]) -> dict[str, Any]:
    if not (plugins_dir() / "smart-router").is_dir() and not smart_router_state_path().is_file():
        raise RuntimeError("Плагин smart-router не установлен на этом ПК")
    merged = load_smart_router()
    merged.update(patch or {})
    clean = _normalize_smart_router(merged)
    sp = smart_router_state_path()
    _atomic_write_text(sp, json.dumps(clean, indent=2, ensure_ascii=False) + "\n")
    clean["installed"] = True
    clean["plugins"] = _smart_router_plugin_status(clean["plugin_profile"])
    return clean


# ---------------------------------------------------------------------------
# Model Escalation Advisor
# ---------------------------------------------------------------------------
def _normalize_model_escalation(raw: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(MODEL_ESCALATION_DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for bkey in ("enabled", "sub_llm_enabled", "pause_before_run"):
        if isinstance(raw.get(bkey), bool):
            out[bkey] = raw[bkey]
    if "timeout_seconds" in raw:
        try:
            out["timeout_seconds"] = round(max(0.8, min(6.0, float(raw["timeout_seconds"]))), 2)
        except (TypeError, ValueError):
            pass
    if "cache_ttl_seconds" in raw:
        try:
            out["cache_ttl_seconds"] = max(60, min(604800, int(raw["cache_ttl_seconds"])))
        except (TypeError, ValueError):
            pass
    for mk in ("groq_model", "openrouter_model"):
        v = raw.get(mk)
        if isinstance(v, str) and _MODEL_ID_RE.match(v.strip()):
            out[mk] = v.strip()
    return out


def _model_escalation_cache_entries() -> int:
    cp = model_escalation_cache_path()
    if not cp.is_file():
        return 0
    try:
        raw = json.loads(cp.read_text(encoding="utf-8"))
        entries = raw.get("entries") if isinstance(raw, dict) else {}
        return len(entries) if isinstance(entries, dict) else 0
    except Exception:
        return 0


def load_model_escalation() -> dict[str, Any]:
    installed = (plugins_dir() / "model-escalation-advisor").is_dir() or model_escalation_state_path().is_file()
    raw: dict[str, Any] | None = None
    sp = model_escalation_state_path()
    if sp.is_file():
        try:
            parsed = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                raw = parsed
        except Exception:
            pass
    res = _normalize_model_escalation(raw)
    res["installed"] = installed
    res["cache_entries"] = _model_escalation_cache_entries()
    return res


def save_model_escalation(patch: dict[str, Any]) -> dict[str, Any]:
    if patch.get("clear_cache") is True:
        cp = model_escalation_cache_path()
        if cp.is_file():
            try:
                cp.unlink()
            except OSError:
                pass
        if len(patch) == 1:
            return load_model_escalation()
    merged = load_model_escalation()
    merged.update(patch or {})
    clean = _normalize_model_escalation(merged)
    _atomic_write_text(model_escalation_state_path(), json.dumps(clean, indent=2, ensure_ascii=False) + "\n")
    clean["installed"] = True
    clean["cache_entries"] = _model_escalation_cache_entries()
    return clean


# ---------------------------------------------------------------------------
# Windows-MCP
# ---------------------------------------------------------------------------
def load_windows_mcp() -> dict[str, Any]:
    cfg = dict(WINDOWS_MCP_DEFAULTS)
    cfg_path = windows_mcp_config()
    installed = (plugins_dir() / "windows-desktop").is_dir() or cfg_path.is_file()
    if cfg_path.is_file():
        try:
            import tomllib

            parsed = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
            ctrl = parsed.get("control")
            if isinstance(ctrl, dict):
                if isinstance(ctrl.get("enabled"), bool):
                    cfg["enabled"] = ctrl["enabled"]
                if ctrl.get("policy") in ("relaxed", "balanced", "strict"):
                    cfg["policy"] = ctrl["policy"]
                if isinstance(ctrl.get("idle_timeout_seconds"), (int, float)):
                    cfg["idle_timeout_seconds"] = max(3.0, min(60.0, float(ctrl["idle_timeout_seconds"])))
        except Exception:
            pass
    cfg["installed"] = installed
    return cfg


def save_windows_mcp(payload: dict[str, Any]) -> dict[str, Any]:
    current = load_windows_mcp()
    if isinstance(payload.get("enabled"), bool):
        current["enabled"] = payload["enabled"]
    if payload.get("policy") in ("relaxed", "balanced", "strict"):
        current["policy"] = payload["policy"]
    if "idle_timeout_seconds" in payload:
        try:
            val = float(payload["idle_timeout_seconds"])
            current["idle_timeout_seconds"] = round(max(3.0, min(60.0, val)), 1)
        except (TypeError, ValueError):
            pass

    section_lines = [
        "[control]",
        f"enabled = {'true' if current['enabled'] else 'false'}",
        f'policy = "{current["policy"]}"',
        f"idle_timeout_seconds = {current['idle_timeout_seconds']}",
        "",
    ]
    new_block = "\n".join(section_lines)

    cfg_path = windows_mcp_config()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    if cfg_path.is_file():
        raw = cfg_path.read_text(encoding="utf-8")
        pattern = re.compile(r"(?ms)^\[control\]\s*\n.*?(?=^\[|\Z)")
        if pattern.search(raw):
            updated = pattern.sub(new_block, raw, count=1)
        else:
            sep = "\n\n" if raw.strip() else ""
            updated = raw.rstrip() + sep + new_block
    else:
        updated = new_block

    _atomic_write_text(cfg_path, updated)
    current["installed"] = True
    return current


# ---------------------------------------------------------------------------
# Second Opinion (Groq + OpenRouter)
# ---------------------------------------------------------------------------
def load_second_opinion() -> dict[str, Any]:
    cfg = dict(SECOND_OPINION_DEFAULTS)
    cfg_path = second_opinion_config()
    installed = (plugins_dir() / "second-opinion" / "server.py").is_file()
    if cfg_path.is_file():
        try:
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                cfg.update(raw)
        except Exception:
            pass
    keys = {
        "groq": bool(os.environ.get("GROQ_API_KEY", "").strip()),
        "openrouter": bool(os.environ.get("OPENROUTER_API_KEY", "").strip()),
    }
    sec_path = second_opinion_secrets()
    if sec_path.is_file():
        try:
            sraw = json.loads(sec_path.read_text(encoding="utf-8"))
            if isinstance(sraw, dict):
                if str(sraw.get("groq", "") or "").strip():
                    keys["groq"] = True
                if str(sraw.get("openrouter", "") or "").strip():
                    keys["openrouter"] = True
        except Exception:
            pass
    cfg["groq_key_set"] = keys["groq"]
    cfg["openrouter_key_set"] = keys["openrouter"]
    cfg["installed"] = installed
    return cfg


def save_second_opinion(body: dict[str, Any]) -> dict[str, Any]:
    cur = load_second_opinion()
    cfg = {k: cur.get(k, v) for k, v in SECOND_OPINION_DEFAULTS.items()}
    if isinstance(body.get("enabled"), bool):
        cfg["enabled"] = body["enabled"]
    if body.get("primary_provider") in ("groq", "openrouter"):
        cfg["primary_provider"] = body["primary_provider"]
    if isinstance(body.get("auto_failover"), bool):
        cfg["auto_failover"] = body["auto_failover"]
    if isinstance(body.get("local_llm_fallback"), bool):
        cfg["local_llm_fallback"] = body["local_llm_fallback"]
    for mk in ("groq_model", "openrouter_model"):
        if isinstance(body.get(mk), str) and body[mk].strip():
            cfg[mk] = body[mk].strip()[:120]
    cfg_path = second_opinion_config()
    _atomic_write_text(cfg_path, json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")

    key_updates: dict[str, str] = {}
    for field_name, prov in (("groq_api_key", "groq"), ("openrouter_api_key", "openrouter")):
        if field_name in body and isinstance(body[field_name], str):
            val = body[field_name].strip()
            if val:
                key_updates[prov] = val
    if key_updates:
        sec_path = second_opinion_secrets()
        existing: dict[str, str] = {}
        if sec_path.is_file():
            try:
                raw = json.loads(sec_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    existing = {str(k): str(v) for k, v in raw.items()}
            except Exception:
                pass
        existing.update(key_updates)
        _atomic_write_text(sec_path, json.dumps(existing, indent=2) + "\n", mode=0o600)

    return load_second_opinion()


def test_second_opinion(provider: str = "auto") -> dict[str, Any]:
    srv_path = plugins_dir() / "second-opinion" / "server.py"
    if not srv_path.is_file():
        return {"ok": False, "error": "Плагин second-opinion не найден"}
    spec = importlib.util.spec_from_file_location("second_opinion_mod", str(srv_path))
    if spec is None or spec.loader is None:
        return {"ok": False, "error": "Не удалось загрузить second-opinion/server.py"}
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.run_critic_query(prompt="Reply with exactly one word: OK", role="general", provider=provider)


# ---------------------------------------------------------------------------
# Plugins & Optional OxyPet
# ---------------------------------------------------------------------------
def scan_plugins() -> list[dict[str, Any]]:
    plugins: list[dict[str, Any]] = []
    pdir = plugins_dir()
    if not pdir.is_dir():
        return plugins
    for entry in sorted(pdir.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir() or entry.name.startswith((".", "_")):
            continue
        manifest_path = entry / "plugin.json"
        has_manifest = manifest_path.is_file()
        has_hooks = (entry / "hooks.json").is_file()
        has_rules = (entry / "rules").is_dir()
        has_skills = (entry / "skills").is_dir()
        has_mcp = (entry / "mcp_config.json").is_file()
        has_server = (entry / "server.py").is_file()
        if not (has_manifest or has_hooks or has_rules or has_skills or has_mcp or has_server):
            continue
        manifest: dict[str, Any] = {}
        if has_manifest:
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                manifest = {}

        skills_dir = entry / "skills"
        skills: list[str] = []
        if skills_dir.is_dir():
            skills = sorted(
                d.name for d in skills_dir.iterdir() if d.is_dir() and (d / "SKILL.md").is_file()
            )

        mcp_servers: list[str] = []
        mcp_path = entry / "mcp_config.json"
        if mcp_path.is_file():
            try:
                mcp_json = json.loads(mcp_path.read_text(encoding="utf-8"))
                servers = mcp_json.get("mcpServers") or {}
                if isinstance(servers, dict):
                    mcp_servers = sorted(servers.keys())
            except Exception:
                pass

        plugins.append(
            {
                "dir": entry.name,
                "name": manifest.get("name", entry.name),
                "displayName": manifest.get("displayName", manifest.get("name", entry.name)),
                "version": manifest.get("version", ""),
                "description": manifest.get("description", ""),
                "has_hooks": has_hooks,
                "has_rules": has_rules,
                "mcp_servers": mcp_servers,
                "skills": skills,
                "customization_uri": f"customization://{entry.name}",
            }
        )
    return plugins


def _resolve_oxypet_repo_and_branch() -> tuple[str, str]:
    repo = os.environ.get("AG_OXYPET_REPO", "").strip()
    branch = os.environ.get("AG_OXYPET_BRANCH", "").strip() or "main"
    opt_cfg = optional_projects_config()
    if not repo and opt_cfg.is_file():
        try:
            data = json.loads(opt_cfg.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                repo = str(data.get("oxypet_repo", "") or "").strip()
                branch = str(data.get("oxypet_branch", "") or branch).strip() or "main"
        except Exception:
            pass
    return repo, branch


def get_oxypet_status(env: dict[str, str] | None = None, git_exe: str | None = None) -> dict[str, Any]:
    target = oxypet_dir()
    installed = target.is_dir() and (target / ".git").exists()
    repo, default_branch = _resolve_oxypet_repo_and_branch()
    branch = ""
    commit = ""
    if installed:
        clean_env = env if env is not None else _clean_env_path()
        git_bin = git_exe if git_exe is not None else _find_tool(
            "git", (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe", "/usr/bin/git"), clean_env
        )
        if git_bin:
            try:
                p_br = _run_tool([git_bin, "-C", str(target), "rev-parse", "--abbrev-ref", "HEAD"], clean_env, timeout=3)
                if p_br.returncode == 0:
                    branch = p_br.stdout.strip()
                p_sha = _run_tool([git_bin, "-C", str(target), "rev-parse", "--short", "HEAD"], clean_env, timeout=3)
                if p_sha.returncode == 0:
                    commit = p_sha.stdout.strip()
                if not repo:
                    p_rem = _run_tool([git_bin, "-C", str(target), "remote", "get-url", "origin"], clean_env, timeout=3)
                    if p_rem.returncode == 0:
                        repo = p_rem.stdout.strip()
            except Exception:
                pass
    return {
        "installed": installed,
        "path": str(target),
        "repo": repo,
        "branch": branch or default_branch,
        "commit": commit,
    }


def pull_oxypet_files() -> dict[str, Any]:
    target = oxypet_dir()
    repo, branch = _resolve_oxypet_repo_and_branch()
    env = _clean_env_path()
    git_exe = _find_tool("git", (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe", "/usr/bin/git"), env)
    if not git_exe:
        raise RuntimeError("Git не найден на этом ПК. Установите Git.")
    gh_exe = _find_tool("gh", (r"C:\Program Files\GitHub CLI\gh.exe", "/usr/bin/gh"), env)

    if (target / ".git").exists():
        dirty = _run_tool([git_exe, "-C", str(target), "status", "--porcelain"], env, timeout=10)
        if dirty.returncode == 0 and dirty.stdout.strip():
            raise RuntimeError("В папке OxyPet есть незакоммиченные изменения — обновление отменено.")
        outputs: list[str] = []
        for args in (
            [git_exe, "-C", str(target), "fetch", "origin"],
            [git_exe, "-C", str(target), "checkout", branch],
            [git_exe, "-C", str(target), "pull", "--ff-only", "origin", branch],
        ):
            proc = _run_tool(args, env, timeout=90)
            txt = (proc.stdout + "\n" + proc.stderr).strip()
            if txt:
                outputs.append(txt)
            if proc.returncode != 0:
                raise RuntimeError(txt or f"Ошибка git (код {proc.returncode})")
        return {"ok": True, "action": "pull", "output": "\n".join(outputs), "oxypet": get_oxypet_status()}

    if target.exists() and any(target.iterdir()):
        raise RuntimeError("Папка OxyPet уже существует и не является Git-репозиторием.")

    if not repo:
        raise RuntimeError(
            "Репозиторий OxyPet не задан: укажите AG_OXYPET_REPO или oxypet_repo в ~/.gemini/local/optional_projects.json"
        )

    target.parent.mkdir(parents=True, exist_ok=True)
    if gh_exe and "/" in repo and not repo.startswith(("http://", "https://", "git@")):
        cmd = [gh_exe, "repo", "clone", repo, str(target), "--", "-b", branch]
    else:
        clone_url = repo if repo.startswith(("http://", "https://", "git@")) else f"https://github.com/{repo}.git"
        cmd = [git_exe, "clone", "-b", branch, clone_url, str(target)]
    proc = _run_tool(cmd, env, timeout=120)
    out = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        raise RuntimeError(out or f"Ошибка клонирования OxyPet (код {proc.returncode})")
    return {"ok": True, "action": "clone", "output": out, "oxypet": get_oxypet_status()}


# ---------------------------------------------------------------------------
# SQLite + FTS5 Long-Term Memory (strict ?mode=ro on reads!)
# ---------------------------------------------------------------------------
def _connect_memory_rw() -> sqlite3.Connection:
    db = memory_db()
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db), timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT NOT NULL DEFAULT 'global',
            key TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'fact',
            tags TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            importance INTEGER NOT NULL DEFAULT 3 CHECK (importance BETWEEN 1 AND 5),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(project, key)
        );
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            key, project, category, tags, content,
            content='memories', content_rowid='id',
            tokenize='unicode61 remove_diacritics 2'
        );
        CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
            INSERT INTO memories_fts(rowid, key, project, category, tags, content)
            VALUES (new.id, new.key, new.project, new.category, new.tags, new.content);
        END;
        CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, key, project, category, tags, content)
            VALUES ('delete', old.id, old.key, old.project, old.category, old.tags, old.content);
        END;
        CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
            INSERT INTO memories_fts(memories_fts, rowid, key, project, category, tags, content)
            VALUES ('delete', old.id, old.key, old.project, old.category, old.tags, old.content);
            INSERT INTO memories_fts(rowid, key, project, category, tags, content)
            VALUES (new.id, new.key, new.project, new.category, new.tags, new.content);
        END;
        """
    )
    return conn


def _connect_memory_ro() -> sqlite3.Connection | None:
    db = memory_db()
    if not db.is_file():
        return None
    uri = f"file:{db.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA query_only = ON;")
    return conn


def get_memory_stats() -> dict[str, Any]:
    db = memory_db()
    conn = _connect_memory_ro()
    if conn is None:
        return {"db_path": str(db), "size_kb": 0.0, "total_entries": 0, "by_project": {}, "by_category": {}}
    try:
        with conn:
            total = int(conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0])
            by_project = {
                r["project"]: r["cnt"]
                for r in conn.execute("SELECT project, COUNT(*) AS cnt FROM memories GROUP BY project ORDER BY cnt DESC")
            }
            by_category = {
                r["category"]: r["cnt"]
                for r in conn.execute("SELECT category, COUNT(*) AS cnt FROM memories GROUP BY category ORDER BY cnt DESC")
            }
        return {
            "db_path": str(db),
            "size_kb": round(db.stat().st_size / 1024, 1),
            "total_entries": total,
            "by_project": by_project,
            "by_category": by_category,
        }
    except sqlite3.OperationalError:
        return {"db_path": str(db), "size_kb": round(db.stat().st_size / 1024, 1), "total_entries": 0, "by_project": {}, "by_category": {}}
    finally:
        conn.close()


def query_memory(q: str = "", project: str = "", limit: int = 50) -> list[dict[str, Any]]:
    conn = _connect_memory_ro()
    if conn is None:
        return []
    lim = max(1, min(100, int(limit)))
    proj = (project or "").strip().lower()
    query = (q or "").strip()

    try:
        with conn:
            filters: list[str] = []
            params: list[Any] = []
            if proj:
                filters.append("m.project = ?")
                params.append(proj)
            where_extra = (" AND " + " AND ".join(filters)) if filters else ""

            rows: list[sqlite3.Row] = []
            if query:
                tokens = [t.replace('"', "") for t in re.findall(r"[^\W_]+", query, flags=re.UNICODE) if t]
                if tokens:
                    for fts_q in (
                        " AND ".join(f'"{t}"*' for t in tokens),
                        " OR ".join(f'"{t}"*' for t in tokens) if len(tokens) > 1 else "",
                    ):
                        if not fts_q:
                            continue
                        try:
                            rows = conn.execute(
                                f"""
                                SELECT m.project, m.key, m.category, m.tags, m.importance, m.updated_at, m.content
                                FROM memories_fts
                                JOIN memories m ON m.id = memories_fts.rowid
                                WHERE memories_fts MATCH ? {where_extra}
                                ORDER BY bm25(memories_fts) ASC, m.importance DESC, m.updated_at DESC
                                LIMIT ?
                                """,
                                [fts_q, *params, lim],
                            ).fetchall()
                            if rows:
                                break
                        except sqlite3.OperationalError:
                            pass
                if not rows:
                    like = f"%{query}%"
                    rows = conn.execute(
                        f"""
                        SELECT m.project, m.key, m.category, m.tags, m.importance, m.updated_at, m.content
                        FROM memories m
                        WHERE (m.key LIKE ? OR m.tags LIKE ? OR m.content LIKE ?) {where_extra}
                        ORDER BY m.importance DESC, m.updated_at DESC
                        LIMIT ?
                        """,
                        [like, like, like, *params, lim],
                    ).fetchall()
            else:
                where_clause = "WHERE m.project = ?" if proj else ""
                rows = conn.execute(
                    f"""
                    SELECT m.project, m.key, m.category, m.tags, m.importance, m.updated_at, m.content
                    FROM memories m
                    {where_clause}
                    ORDER BY m.importance DESC, m.updated_at DESC
                    LIMIT ?
                    """,
                    [*params, lim],
                ).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.OperationalError:
        return []
    finally:
        conn.close()


def upsert_memory(payload: dict[str, Any]) -> dict[str, Any]:
    key = str(payload.get("key", "")).strip()
    content = str(payload.get("content", "")).strip()
    if not key or not content:
        raise ValueError("Поля 'Ключ' и 'Содержимое' обязательны")
    proj = str(payload.get("project", "global")).strip().lower() or "global"
    cat = str(payload.get("category", "fact")).strip().lower() or "fact"
    tags = ", ".join(t.strip().lower() for t in str(payload.get("tags", "")).split(",") if t.strip())
    try:
        imp = max(1, min(5, int(payload.get("importance", 3))))
    except (TypeError, ValueError):
        imp = 3
    now = _utc_now()
    conn = _connect_memory_rw()
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO memories (project, key, category, tags, content, importance, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(project, key) DO UPDATE SET
                    category = excluded.category,
                    tags = excluded.tags,
                    content = excluded.content,
                    importance = excluded.importance,
                    updated_at = excluded.updated_at
                """,
                (proj, key, cat, tags, content, imp, now, now),
            )
    finally:
        conn.close()
    return {"ok": True, "project": proj, "key": key, "updated_at": now}


def delete_memory(project: str, key: str) -> bool:
    if not memory_db().is_file():
        return False
    proj = (project or "global").strip().lower()
    clean_key = (key or "").strip()
    if not clean_key:
        return False
    conn = _connect_memory_rw()
    try:
        with conn:
            cur = conn.execute("DELETE FROM memories WHERE project = ? AND key = ?", (proj, clean_key))
            return cur.rowcount > 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Backups, Cloud Sync, Journals & Manual SSD Monitor
# ---------------------------------------------------------------------------
def list_backups(env: dict[str, str] | None = None, git_exe: str | None = None) -> list[dict[str, str]]:
    repo = infra_repo()
    if not (repo / ".git").exists():
        return []
    clean_env = env if env is not None else _clean_env_path()
    git_bin = (
        git_exe
        if git_exe is not None
        else _find_tool("git", (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe", "/usr/bin/git"), clean_env)
    )
    if not git_bin:
        return []
    try:
        proc = _run_tool([git_bin, "-C", str(repo), "log", "--format=%h|%ci|%s", "-n", "15"], clean_env, timeout=5)
        if proc.returncode != 0:
            return []
        items: list[dict[str, str]] = []
        for line in proc.stdout.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3:
                items.append({"hash": parts[0], "date": parts[1], "message": parts[2]})
        return items
    except Exception:
        return []


def run_infra_backup(label: str) -> dict[str, Any]:
    script = backup_script()
    if not script.is_file():
        raise FileNotFoundError(f"Скрипт бэкапа не найден: {script}")
    safe_label = re.sub(r"[^a-zA-Z0-9._-]", "-", (label or "panel").strip()) or "panel"
    proc = _run_tool(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Action", "snapshot-infra", "-Name", safe_label],
        _clean_env_path(),
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"Exit {proc.returncode}")
    return {"ok": True, "output": proc.stdout.strip(), "backups": list_backups()}


def run_cloud_sync(action: str) -> dict[str, Any]:
    if action not in ("push", "pull", "status"):
        raise ValueError("Допустимые действия синхронизации: push, pull, status")
    script = sync_script()
    if not script.is_file():
        raise FileNotFoundError(f"Скрипт синхронизации не найден: {script}")
    proc = _run_tool(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script), "-Action", action],
        _clean_env_path(),
        timeout=60,
    )
    out = (proc.stdout + "\n" + proc.stderr).strip()
    if proc.returncode != 0:
        if "not logged into" in out.lower() or "gh auth login" in out.lower():
            raise RuntimeError("GitHub CLI не авторизован. Выполните: gh auth login")
        raise RuntimeError(out or f"Ошибка синхронизации (код {proc.returncode})")
    return {"ok": True, "action": action, "output": out}


def read_journals() -> dict[str, Any]:
    jdir = journals_dir()
    dev = get_device_id()
    current_file = f"journal-{dev}.txt"
    files: list[dict[str, Any]] = []
    if jdir.is_dir():
        for p in sorted(jdir.glob("journal-*.txt"), key=lambda x: x.name.lower()):
            if not p.is_file():
                continue
            device_name = p.stem[len("journal-"):] if p.stem.startswith("journal-") else p.stem
            files.append(
                {
                    "filename": p.name,
                    "device": device_name,
                    "is_current": p.name.lower() == current_file.lower(),
                    "size_kb": round(p.stat().st_size / 1024, 1),
                    "content": p.read_text(encoding="utf-8", errors="replace"),
                }
            )
    return {
        "dir": str(jdir),
        "current_device": dev,
        "current_file": current_file,
        "files": files,
    }


def append_journal(title: str, summary: str) -> dict[str, Any]:
    clean_summary = (summary or "").strip()
    if not clean_summary:
        raise ValueError("Текст записи в журнал не может быть пустым")
    clean_title = (title or "").strip() or "Заметка"
    jdir = journals_dir()
    dev = get_device_id()
    target = jdir / f"journal-{dev}.txt"
    jdir.mkdir(parents=True, exist_ok=True)
    if not target.is_file():
        target.write_text(
            f"# Журнал изменений — {dev}\n"
            "# Формат: краткие человекопонятные вехи (что было -> что сделали -> что стало).\n",
            encoding="utf-8",
        )
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    with target.open("a", encoding="utf-8") as fh:
        fh.write(f"\n[{stamp}] {clean_title}\n- {clean_summary}\n")
    return read_journals()


def get_top_disk_writers(limit: int = 10) -> list[dict[str, Any]]:
    if os.name != "nt":
        return []
    lim = max(1, min(25, int(limit)))
    ps_cmd = (
        f"Get-CimInstance Win32_Process | Sort-Object WriteTransferCount -Descending "
        f"| Select-Object -First {lim} Name, ProcessId, "
        f"@{{N='WriteMB';E={{[math]::Round($_.WriteTransferCount/1MB,1)}}}} "
        f"| ConvertTo-Json -Compress"
    )
    proc = _run_tool(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd], os.environ.copy(), timeout=10)
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    parsed = json.loads(proc.stdout.strip())
    if isinstance(parsed, dict):
        parsed = [parsed]
    return parsed if isinstance(parsed, list) else []


def get_journals_summary() -> dict[str, Any]:
    """Count journal-*.txt files without reading their contents."""
    jdir = journals_dir()
    dev = get_device_id()
    current_file = f"journal-{dev}.txt"
    count = 0
    if jdir.is_dir():
        count = sum(1 for p in jdir.glob("journal-*.txt") if p.is_file())
    return {"count": count, "current_file": current_file}


def get_legacy_state(
    *,
    plugins: list[dict[str, Any]] | None = None,
    oxypet: dict[str, Any] | None = None,
    smart_router: dict[str, Any] | None = None,
    model_escalation: dict[str, Any] | None = None,
    second_opinion: dict[str, Any] | None = None,
    plugin_sync: dict[str, Any] | None = None,
    backups: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    return {
        "smart_router": smart_router if smart_router is not None else load_smart_router(),
        "model_escalation": model_escalation if model_escalation is not None else load_model_escalation(),
        "windows_mcp": load_windows_mcp(),
        "second_opinion": second_opinion if second_opinion is not None else load_second_opinion(),
        "plugin_sync_audit": plugin_sync if plugin_sync is not None else plugin_sync_audit.run_audit(pull_cloud=False),
        "oxypet": oxypet if oxypet is not None else get_oxypet_status(),
        "plugins": plugins if plugins is not None else scan_plugins(),
        "memory_stats": get_memory_stats(),
        "backups": backups if backups is not None else list_backups(),
    }
