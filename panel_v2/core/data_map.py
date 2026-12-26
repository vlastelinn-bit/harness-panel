"""5-zone Data Storage Map and manual on-demand Antigravity disk footprint audit.

Zero background polling and zero disk writes to protect SSD TBW.
Audit results are cached strictly in process RAM.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from core import legacy_bridge as legacy

_LAST_DISK_AUDIT: dict[str, Any] | None = None


def clear_disk_audit_cache() -> None:
    global _LAST_DISK_AUDIT
    _LAST_DISK_AUDIT = None


def get_cached_disk_audit() -> dict[str, Any] | None:
    return _LAST_DISK_AUDIT


def get_data_map(
    *,
    oxypet: dict[str, Any] | None = None,
    sync_info: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
    git_exe: str | None = None,
) -> list[dict[str, Any]]:
    """Return the 5 storage/sync zones cleanly without heavy directory walks."""
    ghome = legacy.gemini_home()
    sec_dir = ghome / "secrets"
    local_dir = ghome / "local"
    brain_dir = ghome / "antigravity" / "brain"
    backups_dir = ghome / "backups"
    sync_dir = ghome / "sync-repo"

    clean_env = env if env is not None else legacy._clean_env_path()
    git_bin = git_exe if git_exe is not None else legacy._find_tool(
        "git", (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe"), clean_env
    )

    if sync_info is not None:
        sync_remote = str(sync_info.get("remote") or "")
        sync_commit = str(sync_info.get("commit") or "")
    else:
        sync_remote = ""
        sync_commit = ""
        if (sync_dir / ".git").exists() and git_bin:
            try:
                p_url = legacy._run_tool([git_bin, "-C", str(sync_dir), "remote", "get-url", "origin"], clean_env, timeout=3)
                if p_url.returncode == 0:
                    sync_remote = p_url.stdout.strip()
                p_sha = legacy._run_tool([git_bin, "-C", str(sync_dir), "rev-parse", "--short", "HEAD"], clean_env, timeout=3)
                if p_sha.returncode == 0:
                    sync_commit = p_sha.stdout.strip()
            except Exception:
                pass

    oxy = oxypet if oxypet is not None else legacy.get_oxypet_status(env=clean_env, git_exe=git_bin)
    onedrive_env = os.environ.get("OneDrive", "").strip()
    onedrive_path = Path(onedrive_env) if onedrive_env else (Path.home() / "OneDrive")

    return [
        {
            "zone": "local_secrets",
            "title": "Локальные секреты и настройки ПК",
            "storage": "Только этот ПК",
            "sync": "Никогда не уходит в Git / облако",
            "path": f"{sec_dir} + {local_dir}",
            "exists": sec_dir.is_dir() or local_dir.is_dir(),
            "tone": "warn",
        },
        {
            "zone": "local_runtime",
            "title": "Диалоги (brain) и локальные откаты (backups)",
            "storage": "Локальный диск ПК",
            "sync": "Только локально (очистка вручную)",
            "path": f"{brain_dir} + {backups_dir}",
            "exists": brain_dir.is_dir() or backups_dir.is_dir(),
            "tone": "accent",
        },
        {
            "zone": "git_sync_core",
            "title": "Ядро инфраструктуры, память и журналы",
            "storage": f"Git Cloud ({sync_remote or 'не привязан'})",
            "sync": f"Push перед выключением / Pull на старте ({sync_commit or 'нет коммита'})",
            "path": str(sync_dir),
            "exists": (sync_dir / ".git").exists(),
            "tone": "ok" if (sync_dir / ".git").exists() else "muted",
        },
        {
            "zone": "optional_projects",
            "title": "Опциональные проекты (OxyPet)",
            "storage": f"Git ({oxy.get('repo') or 'strict opt-in'})",
            "sync": (
                f"Установлен ({oxy.get('branch')} @ {oxy.get('commit') or '?'})"
                if oxy.get("installed")
                else "Не установлен (скачивается только вручную)"
            ),
            "path": oxy.get("path", ""),
            "exists": bool(oxy.get("installed")),
            "tone": "ok" if oxy.get("installed") else "muted",
        },
        {
            "zone": "cloud_and_account",
            "title": "OneDrive и учётка Google Antigravity",
            "storage": "Внешнее облако",
            "sync": "OneDrive (тяжёлые ассеты) + Google Account (история IDE)",
            "path": str(onedrive_path),
            "exists": onedrive_path.is_dir(),
            "tone": "accent",
        },
    ]


def _scan_dir_safe(root: Path, exclude_roots: set[Path] | None = None) -> tuple[int, int]:
    """Sum file bytes and count without following symlinks/junctions."""
    if not root.is_dir() or root.is_symlink():
        return 0, 0
    total_bytes = 0
    file_count = 0
    stack: list[Path] = [root]
    excluded = {p.resolve() for p in (exclude_roots or set())}
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            continue
                        p = Path(entry.path)
                        if entry.is_dir(follow_symlinks=False):
                            if hasattr(p, "is_junction") and p.is_junction():
                                continue
                            if excluded and p.resolve() in excluded:
                                continue
                            stack.append(p)
                        elif entry.is_file(follow_symlinks=False):
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                            file_count += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total_bytes, file_count


def run_disk_audit() -> dict[str, Any]:
    """Calculate Antigravity disk footprint on explicit user request and cache in RAM."""
    global _LAST_DISK_AUDIT
    ghome = legacy.gemini_home()

    buckets = [
        ("brain", "brain/ (артефакты и логи диалогов)", ghome / "antigravity" / "brain"),
        ("plugins", "plugins/ (установленные плагины)", ghome / "config" / "plugins"),
        ("backups", "backups/ (локальный Git-архив откатов)", ghome / "backups"),
        ("sync_repo", "sync-repo/ (зеркало облачного синка)", ghome / "sync-repo"),
        ("scratch", "scratch/ (песочница и прототипы)", ghome / "antigravity" / "scratch"),
        ("memory", "memory/ (context.db + журналы)", ghome / "memory"),
    ]

    exclude_for_other = {b[2] for b in buckets}
    raw_items: list[dict[str, Any]] = []
    grand_bytes = 0

    for bid, label, path in buckets:
        b_bytes, f_cnt = _scan_dir_safe(path)
        grand_bytes += b_bytes
        raw_items.append(
            {
                "id": bid,
                "name": label,
                "path": str(path),
                "exists": path.is_dir(),
                "bytes": b_bytes,
                "file_count": f_cnt,
            }
        )

    other_bytes, other_cnt = _scan_dir_safe(ghome, exclude_roots=exclude_for_other)
    grand_bytes += other_bytes
    raw_items.append(
        {
            "id": "other",
            "name": "other/ (прочие конфиги, локальные prefs и секреты)",
            "path": str(ghome),
            "exists": ghome.is_dir(),
            "bytes": other_bytes,
            "file_count": other_cnt,
        }
    )

    items: list[dict[str, Any]] = []
    for it in raw_items:
        pct = round((it["bytes"] / grand_bytes) * 100.0, 1) if grand_bytes > 0 else 0.0
        items.append(
            {
                "id": it["id"],
                "name": it["name"],
                "path": it["path"],
                "exists": it["exists"],
                "bytes": it["bytes"],
                "mb": round(it["bytes"] / (1024 * 1024), 2),
                "pct": pct,
                "file_count": it["file_count"],
            }
        )

    items.sort(key=lambda x: x["bytes"], reverse=True)
    result = {
        "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_bytes": grand_bytes,
        "total_mb": round(grand_bytes / (1024 * 1024), 2),
        "items": items,
    }
    _LAST_DISK_AUDIT = result
    return result
