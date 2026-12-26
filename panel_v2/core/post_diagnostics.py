"""Startup environment diagnostics for Antigravity Control Panel v2.

Read-only inspection of installed vs expected plugins, MCP servers, OS tools,
sync repository HEAD, Safety Gate, Second Opinion keys, self-hosted servers, and optional OxyPet.
"""

from __future__ import annotations

import platform
from typing import Any

from core import legacy_bridge as legacy


def _scan_expected_plugins() -> list[str]:
    sync_plugins = legacy.gemini_home() / "sync-repo" / "plugins"
    if not sync_plugins.is_dir():
        return []
    names: list[str] = []
    for entry in sorted(sync_plugins.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir() and (entry / "plugin.json").is_file():
            names.append(entry.name)
    return names


def _get_sync_repo_head(env: dict[str, str], git_exe: str) -> dict[str, Any]:
    repo = legacy.gemini_home() / "sync-repo"
    if not (repo / ".git").exists():
        return {"present": False, "commit": "", "branch": "", "remote": ""}
    commit = ""
    branch = ""
    remote = ""
    if git_exe:
        try:
            p_sha = legacy._run_tool([git_exe, "-C", str(repo), "rev-parse", "--short", "HEAD"], env, timeout=3)
            if p_sha.returncode == 0:
                commit = p_sha.stdout.strip()
            p_br = legacy._run_tool([git_exe, "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], env, timeout=3)
            if p_br.returncode == 0:
                branch = p_br.stdout.strip()
            p_url = legacy._run_tool([git_exe, "-C", str(repo), "remote", "get-url", "origin"], env, timeout=3)
            if p_url.returncode == 0:
                remote = p_url.stdout.strip()
        except Exception:
            pass
    return {"present": True, "commit": commit, "branch": branch, "remote": remote}


def run_post_check(
    *,
    installed_plugins: list[dict[str, Any]] | None = None,
    smart_router: dict[str, Any] | None = None,
    second_opinion: dict[str, Any] | None = None,
    oxypet: dict[str, Any] | None = None,
    sync_info: dict[str, Any] | None = None,
    self_hosted: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
    git_exe: str | None = None,
) -> dict[str, Any]:
    """Run lightweight environment diagnostics for the current PC."""
    installed = installed_plugins if installed_plugins is not None else legacy.scan_plugins()
    installed_names = sorted(p["dir"] for p in installed)
    expected_names = _scan_expected_plugins()
    if expected_names:
        missing_names = sorted(set(expected_names) - set(installed_names))
        plugins_expected = len(expected_names)
        plugins_synced_present = len(set(expected_names) & set(installed_names))
        plugins_local_extra = max(0, len(installed_names) - plugins_synced_present)
    else:
        missing_names = []
        plugins_expected = len(installed_names)
        plugins_synced_present = len(installed_names)
        plugins_local_extra = 0

    mcp_servers = sorted({srv for p in installed for srv in (p.get("mcp_servers") or [])})

    clean_env = env if env is not None else legacy._clean_env_path()
    git_bin = git_exe if git_exe is not None else legacy._find_tool(
        "git", (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe", "/usr/bin/git"), clean_env
    )
    gh_exe = legacy._find_tool("gh", (r"C:\Program Files\GitHub CLI\gh.exe", "/usr/bin/gh"), clean_env)
    node_exe = legacy._find_tool("node", (r"C:\Program Files\nodejs\node.exe", "/usr/bin/node"), clean_env)

    resolved_sync = sync_info if sync_info is not None else _get_sync_repo_head(clean_env, git_bin)
    sr = smart_router if smart_router is not None else legacy.load_smart_router()
    so = second_opinion if second_opinion is not None else legacy.load_second_opinion()
    oxy = oxypet if oxypet is not None else legacy.get_oxypet_status(env=clean_env, git_exe=git_bin)

    checks: list[dict[str, str]] = []

    if missing_names:
        checks.append(
            {
                "id": "plugins",
                "label": "Плагины на этом ПК",
                "status": "warn",
                "detail": f"{plugins_synced_present}/{plugins_expected} (отсутствуют: {', '.join(missing_names)})",
            }
        )
    elif expected_names and plugins_local_extra > 0:
        checks.append(
            {
                "id": "plugins",
                "label": "Плагины на этом ПК",
                "status": "ok",
                "detail": f"{plugins_synced_present}/{plugins_expected} sync (+{plugins_local_extra} лок.)",
            }
        )
    else:
        checks.append(
            {
                "id": "plugins",
                "label": "Плагины на этом ПК",
                "status": "ok" if installed_names else "warn",
                "detail": f"{len(installed_names)}/{plugins_expected} активны",
            }
        )

    mcp_preview = ", ".join(mcp_servers[:5])
    mcp_extra = f", +{len(mcp_servers) - 5}" if len(mcp_servers) > 5 else ""
    checks.append(
        {
            "id": "mcp",
            "label": "MCP-серверы",
            "status": "ok" if mcp_servers else "opt",
            "detail": f"{len(mcp_servers)} настроено ({mcp_preview}{mcp_extra})" if mcp_servers else "Нет MCP-серверов",
        }
    )

    tools_detail = f"Python {platform.python_version()} · Git {'OK' if git_bin else 'нет'} · GH {'OK' if gh_exe else 'нет'} · Node {'OK' if node_exe else 'нет'}"
    checks.append(
        {
            "id": "tools",
            "label": "Инструменты среды",
            "status": "ok" if git_bin else "warn",
            "detail": tools_detail,
        }
    )

    checks.append(
        {
            "id": "sync",
            "label": "Синк-репозиторий",
            "status": "ok" if resolved_sync["present"] else "opt",
            "detail": f"{resolved_sync['branch'] or 'main'} @ {resolved_sync['commit'] or '?'}" if resolved_sync["present"] else "Не подключён (опц.)",
        }
    )

    checks.append(
        {
            "id": "safety",
            "label": "Smart Router и Safety Gate",
            "status": "ok" if sr.get("safety_gate") else "warn",
            "detail": f"AutoRouter={'ON' if sr.get('auto_routing') else 'OFF'} · SafetyGate={'ON' if sr.get('safety_gate') else 'OFF'}",
        }
    )

    checks.append(
        {
            "id": "critic",
            "label": "Second Opinion (Groq + OpenRouter)",
            "status": "ok" if (so.get("groq_key_set") or so.get("openrouter_key_set")) else "opt",
            "detail": f"Groq={'OK' if so.get('groq_key_set') else 'нет'} · OpenRouter={'OK' if so.get('openrouter_key_set') else 'нет'}",
        }
    )

    if self_hosted is None:
        checks.append(
            {
                "id": "self_hosted",
                "label": "Self-hosted серверы и порты",
                "status": "opt",
                "detail": "Проверка локальных портов не выполнялась",
            }
        )
    else:
        other_panels = self_hosted.get("other_antigravity_panels") or []
        port_conflict = bool(self_hosted.get("port_conflict"))
        total_srv = int(self_hosted.get("total_listeners") or 0)
        cur_port = self_hosted.get("current_port") or 47821
        cur_ver = self_hosted.get("current_version") or "?"
        if other_panels:
            found_desc = ", ".join(
                f"v{p.get('panel_version') or '?'} на :{p.get('port')} (pid {p.get('pid')})"
                for p in other_panels[:3]
            )
            sh_status = "warn"
            sh_detail = f"Найдены другие панели Antigravity: {found_desc}"
        elif port_conflict:
            sh_status = "warn"
            sh_detail = f"Конфликт на :{cur_port} · локальных серверов: {total_srv}"
        else:
            sh_status = "ok"
            sh_detail = f"{total_srv} локальных · :{cur_port} наш (v{cur_ver}) · других панелей Antigravity нет"
        checks.append(
            {
                "id": "self_hosted",
                "label": "Self-hosted серверы и порты",
                "status": sh_status,
                "detail": sh_detail,
            }
        )

    has_warn = any(c["status"] == "warn" for c in checks)
    return {
        "post_status": "WARN" if has_warn else "PASS",
        "plugins_installed": len(installed_names),
        "plugins_expected": plugins_expected,
        "plugins_synced_present": plugins_synced_present,
        "plugins_local_extra": plugins_local_extra,
        "installed_names": installed_names,
        "missing_names": missing_names,
        "mcp_servers_count": len(mcp_servers),
        "mcp_servers": mcp_servers,
        "tools": {
            "python": platform.python_version(),
            "git": bool(git_bin),
            "gh": bool(gh_exe),
            "node": bool(node_exe),
        },
        "sync_repo": resolved_sync,
        "safety_gate_on": bool(sr.get("safety_gate")),
        "auto_routing_on": bool(sr.get("auto_routing")),
        "groq_key_set": bool(so.get("groq_key_set")),
        "openrouter_key_set": bool(so.get("openrouter_key_set")),
        "oxypet_installed": bool(oxy.get("installed")),
        "self_hosted": self_hosted,
        "checks": checks,
    }
