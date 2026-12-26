"""Canonical 2-PC Plugin, Skill & Hook Sync Audit Engine (pure Python 3.12 stdlib).

Implements:
- Canonical `plugins_manifest.json` generation & verification (version + deterministic SHA-256).
- Cross-PC / cross-OS text normalization (CRLF->LF + user-home/tool-path canonicalization) so
  machine-specific paths rewritten by `setup-pc.ps1` never cause false hash drift.
- Strict whitelist parser for compact token-saving hashtags in device journals & manifest:
    #used(...)
    #unused(...)
    #added_with(...)
    #replaced_by(...)
    #removed(..., pull=yes|no)
- 5-step non-destructive audit workflow:
    1) stage pull from `sync-repo` (`sync-repo` only, no premature plugin overwrite)
    2) read cloud manifest + `journal-<HOSTNAME>.txt` + local plugins/skills/hooks
    3) diff + hashtag correlation
    4) compact summary
    5) user-confirmed `apply` or `keep` gated by `expected_manifest_version` (+ SHA-256 integrity).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
ALLOWED_HASHTAGS: frozenset[str] = frozenset(
    {"used", "unused", "added_with", "replaced_by", "removed"}
)
IGNORED_DIRS: frozenset[str] = frozenset(
    {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache", ".mypy_cache"}
)
IGNORED_SUFFIXES: tuple[str, ...] = (".pyc", ".pyo", ".tmp", ".bak")
TEXT_EXTENSIONS: frozenset[str] = frozenset(
    {".py", ".js", ".ts", ".json", ".md", ".txt", ".css", ".html", ".svg", ".ps1", ".sh", ".toml", ".yaml", ".yml"}
)

# Regexes to canonicalize machine-specific paths rewritten by setup-pc.ps1 across PCs
_RE_WIN_PYTHONW = re.compile(
    r"[A-Za-z]:\\+Users\\+[^\\\"\s]+\\+AppData\\+Local\\+Programs\\+Python\\+Python\d+\\+pythonw\.exe",
    re.IGNORECASE,
)
_RE_WIN_PYTHON = re.compile(
    r"[A-Za-z]:\\+Users\\+[^\\\"\s]+\\+AppData\\+Local\\+Programs\\+Python\\+Python\d+\\+python\.exe",
    re.IGNORECASE,
)
_RE_WIN_UVX = re.compile(
    r"[A-Za-z]:\\+Users\\+[^\\\"\s]+\\+(?:AppData\\+Local\\+Microsoft\\+WinGet\\+Packages\\+[^\\\"\s]+|\.local\\+bin)\\+uvx\.exe",
    re.IGNORECASE,
)
_RE_WIN_UV = re.compile(
    r"[A-Za-z]:\\+Users\\+[^\\\"\s]+\\+(?:AppData\\+Local\\+Microsoft\\+WinGet\\+Packages\\+[^\\\"\s]+|\.local\\+bin)\\+uv\.exe",
    re.IGNORECASE,
)
_RE_WIN_GEMINI = re.compile(r"[A-Za-z]:\\+Users\\+[^\\\"\s]+\\+\.gemini", re.IGNORECASE)
_RE_POSIX_GEMINI = re.compile(r"/(?:home|Users)/[^/\"\s]+/\.gemini")

# Candidate `#tag(...)` scanner (single-line, non-nested parentheses up to 240 chars)
_RAW_TAG_RE = re.compile(r"#([a-zA-Z_][a-zA-Z0-9_]*)\(([^()\r\n]{1,240})\)")
_ARROW_RE = re.compile(r"\s*(?:->|=>|→)\s*")
_APPLY_LOCK = threading.Lock()


class ManifestVersionMismatchError(ValueError):
    """Raised when cloud manifest version differs from user-confirmed expected_manifest_version."""


def gemini_home(override_home: Path | None = None) -> Path:
    if override_home is not None:
        return override_home
    env = os.environ.get("AG_GEMINI_HOME", "").strip()
    return Path(env) if env else (Path.home() / ".gemini")


def get_device_id() -> str:
    env_dev = os.environ.get("AG_DEVICE_ID", "").strip()
    if env_dev:
        return re.sub(r"[^A-Za-z0-9._-]", "_", env_dev)[:64] or "local-pc"
    raw = os.environ.get("COMPUTERNAME") or platform.node() or "local-pc"
    return re.sub(r"[^A-Za-z0-9._-]", "_", raw.strip())[:64] or "local-pc"


def sync_repo_dir(home: Path | None = None) -> Path:
    override = os.environ.get("AG_SYNC_REPO_DIR", "").strip()
    if override and home is None:
        return Path(override)
    return gemini_home(home) / "sync-repo"


def cloud_manifest_path(home: Path | None = None) -> Path:
    return sync_repo_dir(home) / "plugins_manifest.json"


def local_audit_state_path(home: Path | None = None) -> Path:
    return gemini_home(home) / "local" / "plugin_sync_audit_state.json"


def backup_root_dir(home: Path | None = None) -> Path:
    return gemini_home(home) / "backups" / "plugin-sync-audit"


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".psa_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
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


# ---------------------------------------------------------------------------
# Deterministic Cross-PC Hashing
# ---------------------------------------------------------------------------
def canonicalize_text_for_hash(text: str) -> str:
    norm = text.replace("\r\n", "\n").replace("\r", "\n")
    norm = _RE_WIN_PYTHONW.sub("<PYTHONW_EXE>", norm)
    norm = _RE_WIN_PYTHON.sub("<PYTHON_EXE>", norm)
    norm = _RE_WIN_UVX.sub("<UVX_EXE>", norm)
    norm = _RE_WIN_UV.sub("<UV_EXE>", norm)
    norm = _RE_WIN_GEMINI.sub("~/.gemini", norm)
    norm = _RE_POSIX_GEMINI.sub("~/.gemini", norm)
    return norm


def hash_file(path: Path) -> str:
    raw = path.read_bytes()
    if path.suffix.lower() in TEXT_EXTENSIONS:
        try:
            decoded = raw.decode("utf-8")
            norm = canonicalize_text_for_hash(decoded)
            return hashlib.sha256(norm.encode("utf-8")).hexdigest()
        except UnicodeDecodeError:
            pass
    return hashlib.sha256(raw).hexdigest()


def hash_tree(root: Path) -> str:
    if not root.exists():
        return ""
    if root.is_file():
        return hash_file(root)
    entries: list[str] = []
    for item in sorted(root.rglob("*"), key=lambda p: p.relative_to(root).as_posix()):
        rel_parts = item.relative_to(root).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        if not item.is_file():
            continue
        if item.name.startswith(".ag_") or item.name.startswith(".sr_") or item.name.startswith(".psa_"):
            continue
        if item.suffix.lower() in IGNORED_SUFFIXES:
            continue
        rel_posix = item.relative_to(root).as_posix()
        entries.append(f"{rel_posix}:{hash_file(item)}")
    digest_input = "\n".join(entries).encode("utf-8")
    return hashlib.sha256(digest_input).hexdigest()


def compute_bundle_sha256(manifest_body: dict[str, Any]) -> str:
    canonical_slice = {
        "schema_version": int(manifest_body.get("schema_version", SCHEMA_VERSION)),
        "plugins": manifest_body.get("plugins") or {},
        "standalone_skills": manifest_body.get("standalone_skills") or {},
        "standalone_hooks": manifest_body.get("standalone_hooks") or {},
    }
    encoded = json.dumps(canonical_slice, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# ---------------------------------------------------------------------------
# Strict Hashtag Whitelist Parser
# ---------------------------------------------------------------------------
def _clean_token(val: str) -> str:
    return val.strip().strip("\"'`")


def parse_hashtags_text(text: str, *, source: str = "") -> dict[str, Any]:
    """Extract only whitelisted compact hashtags from text. Unknown `#foo(...)` tags are rejected."""
    accepted: list[dict[str, Any]] = []
    rejected_count = 0

    for match in _RAW_TAG_RE.finditer(text or ""):
        tag_name = match.group(1).strip().lower()
        raw_args = match.group(2).strip()
        if tag_name not in ALLOWED_HASHTAGS:
            rejected_count += 1
            continue

        parts = [p.strip() for p in raw_args.split(",") if p.strip()]
        if not parts:
            continue

        if tag_name == "replaced_by":
            first = parts[0]
            if _ARROW_RE.search(first):
                pair = _ARROW_RE.split(first, maxsplit=1)
                old_name = _clean_token(pair[0])
                new_name = _clean_token(pair[1]) if len(pair) > 1 else ""
                reason = ", ".join(parts[1:]).strip()
            elif len(parts) >= 2:
                old_name = _clean_token(parts[0])
                new_name = _clean_token(parts[1])
                reason = ", ".join(parts[2:]).strip()
            else:
                continue
            if not old_name or not new_name:
                continue
            canonical = f"#replaced_by({old_name} -> {new_name}" + (f", {reason})" if reason else ")")
            accepted.append(
                {
                    "tag": "replaced_by",
                    "target": old_name,
                    "replacement": new_name,
                    "pull": "",
                    "reason": reason[:140],
                    "raw": canonical,
                    "source": source,
                }
            )
            continue

        if tag_name == "removed":
            target = _clean_token(parts[0])
            if not target:
                continue
            pull_val = "no"
            reason_parts: list[str] = []
            for seg in parts[1:]:
                kv = seg.split("=", 1)
                if len(kv) == 2 and kv[0].strip().lower() == "pull":
                    pv = _clean_token(kv[1]).lower()
                    pull_val = "yes" if pv == "yes" else "no"
                elif len(kv) == 2 and kv[0].strip().lower() == "reason":
                    reason_parts.append(_clean_token(kv[1]))
                else:
                    reason_parts.append(seg.strip())
            reason = ", ".join(r for r in reason_parts if r)[:140]
            canonical = (
                f"#removed({target}, {reason}, pull={pull_val})"
                if reason
                else f"#removed({target}, pull={pull_val})"
            )
            accepted.append(
                {
                    "tag": "removed",
                    "target": target,
                    "replacement": "",
                    "pull": pull_val,
                    "reason": reason,
                    "raw": canonical,
                    "source": source,
                }
            )
            continue

        # used | unused | added_with
        target = _clean_token(parts[0])
        if not target:
            continue
        reason = ", ".join(parts[1:]).strip()[:140]
        canonical = f"#{tag_name}({target}" + (f", {reason})" if reason else ")")
        accepted.append(
            {
                "tag": tag_name,
                "target": target,
                "replacement": "",
                "pull": "",
                "reason": reason,
                "raw": canonical,
                "source": source,
            }
        )

    return {"tags": accepted, "ignored_unknown_count": rejected_count}


def collect_journal_hashtags(home: Path | None = None) -> dict[str, Any]:
    jdir = gemini_home(home) / "memory" / "journals"
    all_tags: list[dict[str, Any]] = []
    ignored_total = 0
    seen_raw: set[str] = set()
    files_scanned: list[str] = []

    if jdir.is_dir():
        for p in sorted(jdir.glob("journal-*.txt"), key=lambda x: x.name.lower()):
            if not p.is_file():
                continue
            files_scanned.append(p.name)
            txt = p.read_text(encoding="utf-8", errors="replace")
            parsed = parse_hashtags_text(txt, source=p.name)
            ignored_total += parsed["ignored_unknown_count"]
            for item in parsed["tags"]:
                if item["raw"] not in seen_raw:
                    seen_raw.add(item["raw"])
                    all_tags.append(item)

    return {
        "tags": all_tags,
        "ignored_unknown_count": ignored_total,
        "journals_scanned": files_scanned,
    }


# ---------------------------------------------------------------------------
# Inventory Scanner (Plugins, Skills, Hooks)
# ---------------------------------------------------------------------------
def _scan_one_plugin(entry: Path, *, in_sync_bundle: bool) -> dict[str, Any]:
    manifest_path = entry / "plugin.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            manifest = {}
    except Exception:
        manifest = {}

    skills: dict[str, dict[str, str]] = {}
    skills_dir = entry / "skills"
    if skills_dir.is_dir():
        for sdir in sorted(skills_dir.iterdir(), key=lambda p: p.name.lower()):
            if sdir.is_dir() and (sdir / "SKILL.md").is_file():
                skills[sdir.name] = {"sha256": hash_tree(sdir)}

    hooks_path = entry / "hooks.json"
    hook_names: list[str] = []
    hooks_sha = ""
    if hooks_path.is_file():
        hooks_sha = hash_file(hooks_path)
        try:
            hdata = json.loads(hooks_path.read_text(encoding="utf-8"))
            if isinstance(hdata, dict):
                hook_names = sorted(str(k) for k in hdata.keys())
        except Exception:
            pass

    rules_dir = entry / "rules"
    rules_sha = hash_tree(rules_dir) if rules_dir.is_dir() else ""

    mcp_servers: list[str] = []
    mcp_path = entry / "mcp_config.json"
    if mcp_path.is_file():
        try:
            mdata = json.loads(mcp_path.read_text(encoding="utf-8"))
            if isinstance(mdata, dict) and isinstance(mdata.get("mcpServers"), dict):
                mcp_servers = sorted(str(k) for k in mdata["mcpServers"].keys())
        except Exception:
            pass

    return {
        "name": str(manifest.get("name") or entry.name),
        "displayName": str(manifest.get("displayName") or manifest.get("name") or entry.name),
        "version": str(manifest.get("version") or "0.0.0"),
        "sha256": hash_tree(entry),
        "in_sync_bundle": bool(in_sync_bundle),
        "skills": skills,
        "hooks": {
            "present": hooks_path.is_file(),
            "sha256": hooks_sha,
            "names": hook_names,
        },
        "has_rules": rules_dir.is_dir(),
        "rules_sha256": rules_sha,
        "mcp_servers": mcp_servers,
    }


def scan_local_inventory(home: Path | None = None) -> dict[str, Any]:
    base = gemini_home(home)
    pdir = base / "config" / "plugins"
    srepo_plugins = sync_repo_dir(home) / "plugins"

    plugins: dict[str, dict[str, Any]] = {}
    if pdir.is_dir():
        for entry in sorted(pdir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir() or not (entry / "plugin.json").is_file():
                continue
            in_bundle = (srepo_plugins / entry.name / "plugin.json").is_file()
            plugins[entry.name] = _scan_one_plugin(entry, in_sync_bundle=in_bundle)

    standalone_skills: dict[str, dict[str, str]] = {}
    sdir = base / "config" / "skills"
    if sdir.is_dir():
        for entry in sorted(sdir.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_dir() and (entry / "SKILL.md").is_file():
                standalone_skills[entry.name] = {"sha256": hash_tree(entry)}

    hooks_file = base / "config" / "hooks.json"
    standalone_hook_names: list[str] = []
    standalone_hooks_sha = ""
    if hooks_file.is_file():
        standalone_hooks_sha = hash_file(hooks_file)
        try:
            hraw = json.loads(hooks_file.read_text(encoding="utf-8"))
            if isinstance(hraw, dict):
                standalone_hook_names = sorted(str(k) for k in hraw.keys())
        except Exception:
            pass

    return {
        "plugins": plugins,
        "standalone_skills": standalone_skills,
        "standalone_hooks": {
            "present": hooks_file.is_file(),
            "sha256": standalone_hooks_sha,
            "names": standalone_hook_names,
        },
    }


def _next_manifest_version(prev_version: str | None) -> str:
    today = datetime.now(timezone.utc).strftime("%Y.%m.%d")
    if prev_version and prev_version.startswith(today + "."):
        tail = prev_version[len(today) + 1 :]
        try:
            return f"{today}.{int(tail) + 1}"
        except ValueError:
            pass
    return f"{today}.1"


def build_manifest(
    home: Path | None = None,
    *,
    explicit_version: str = "",
    extra_tags: list[str] | None = None,
    include_device: bool = True,
    write_to_sync_repo: bool = True,
) -> dict[str, Any]:
    """Build (and optionally save) canonical `plugins_manifest.json`."""
    inv = scan_local_inventory(home)
    mpath = cloud_manifest_path(home)
    prev: dict[str, Any] = {}
    if mpath.is_file():
        try:
            loaded = json.loads(mpath.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                prev = loaded
        except Exception:
            prev = {}

    ledger_seen: list[str] = []
    for raw_tag in (prev.get("tag_ledger") or []):
        parsed = parse_hashtags_text(str(raw_tag), source="manifest")
        for t in parsed["tags"]:
            if t["raw"] not in ledger_seen:
                ledger_seen.append(t["raw"])
    for raw_tag in (extra_tags or []):
        parsed = parse_hashtags_text(str(raw_tag), source="cli")
        for t in parsed["tags"]:
            if t["raw"] not in ledger_seen:
                ledger_seen.append(t["raw"])

    body: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "manifest_version": "",
        "generated_at": _utc_now(),
        "source_device": get_device_id() if include_device else "portable",
        "bundle_sha256": "",
        "plugins": inv["plugins"],
        "standalone_skills": inv["standalone_skills"],
        "standalone_hooks": inv["standalone_hooks"],
        "tag_ledger": ledger_seen,
    }
    new_sha = compute_bundle_sha256(body)
    body["bundle_sha256"] = new_sha

    if explicit_version.strip():
        body["manifest_version"] = explicit_version.strip()
    elif prev.get("bundle_sha256") == new_sha and isinstance(prev.get("manifest_version"), str) and prev["manifest_version"]:
        body["manifest_version"] = prev["manifest_version"]
    else:
        body["manifest_version"] = _next_manifest_version(str(prev.get("manifest_version") or ""))

    if write_to_sync_repo:
        _atomic_write_json(mpath, body)
    return body


# ---------------------------------------------------------------------------
# Step 1: Non-destructive Cloud Staging Pull (`sync-repo` only)
# ---------------------------------------------------------------------------
def _find_git_exe() -> str:
    found = shutil.which("git")
    if found:
        return found
    for fb in (r"C:\Program Files\Git\cmd\git.exe", r"C:\Program Files\Git\bin\git.exe", "/usr/bin/git"):
        if Path(fb).is_file():
            return fb
    return ""


def pull_cloud_staging(home: Path | None = None, *, timeout: int = 30) -> dict[str, Any]:
    """Pull latest `sync-repo` into `sync-repo` WITHOUT running `setup-pc.ps1` yet."""
    sdir = sync_repo_dir(home)
    if not (sdir / ".git").exists():
        return {"status": "no_repo", "detail": "sync-repo git directory not initialized"}
    git_exe = _find_git_exe()
    if not git_exe:
        return {"status": "no_git", "detail": "git executable not found"}

    flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)) if os.name == "nt" else 0
    try:
        rem = subprocess.run(
            [git_exe, "-C", str(sdir), "remote"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=flags,
        )
        if rem.returncode != 0 or "origin" not in rem.stdout.split():
            return {"status": "local_only_repo", "detail": "origin remote not configured"}

        dirty = subprocess.run(
            [git_exe, "-C", str(sdir), "status", "--porcelain"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=flags,
        )
        if dirty.returncode == 0 and dirty.stdout.strip():
            # Fetch only so we don't clobber uncommitted local staging exports
            fproc = subprocess.run(
                [git_exe, "-C", str(sdir), "fetch", "origin", "main"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=flags,
            )
            return {
                "status": "dirty_staging_cached" if fproc.returncode == 0 else "offline_cached",
                "detail": "sync-repo has local uncommitted changes; using current staging manifest",
            }

        proc = subprocess.run(
            [git_exe, "-C", str(sdir), "pull", "--rebase", "origin", "main"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=flags,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode != 0:
            return {"status": "offline_cached", "detail": out[:240] or f"git pull exit {proc.returncode}"}
        low = out.lower()
        st = "up_to_date" if ("already up to date" in low or "up-to-date" in low) else "pulled"
        return {"status": st, "detail": out[:240]}
    except Exception as exc:
        return {"status": "offline_cached", "detail": str(exc)[:240]}


# ---------------------------------------------------------------------------
# Steps 2-4: Read Manifest + Journals + Local, Compute Diff & Compact Summary
# ---------------------------------------------------------------------------
def load_local_audit_state(home: Path | None = None) -> dict[str, Any]:
    sp = local_audit_state_path(home)
    if sp.is_file():
        try:
            raw = json.loads(sp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except Exception:
            pass
    return {}


def _load_or_synthesize_cloud_manifest(home: Path | None = None) -> tuple[dict[str, Any] | None, bool]:
    """Load `sync-repo/plugins_manifest.json`, or synthesize an unversioned preview from `sync-repo/plugins`."""
    mpath = cloud_manifest_path(home)
    if mpath.is_file():
        raw = json.loads(mpath.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return raw, True

    splugins = sync_repo_dir(home) / "plugins"
    if not splugins.is_dir():
        return None, False

    plugins: dict[str, dict[str, Any]] = {}
    for entry in sorted(splugins.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_dir() and (entry / "plugin.json").is_file():
            plugins[entry.name] = _scan_one_plugin(entry, in_sync_bundle=True)
    if not plugins:
        return None, False
    synth: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "manifest_version": "uninitialized",
        "generated_at": "",
        "source_device": "sync-repo",
        "plugins": plugins,
        "standalone_skills": {},
        "standalone_hooks": {"present": False, "sha256": "", "names": []},
        "tag_ledger": [],
    }
    synth["bundle_sha256"] = compute_bundle_sha256(synth)
    return synth, False


def _index_hashtags(all_tags: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    by_target: dict[str, list[dict[str, Any]]] = {}
    for t in all_tags:
        tgt = t.get("target") or ""
        if tgt:
            by_target.setdefault(tgt, []).append(t)
        repl = t.get("replacement") or ""
        if repl:
            by_target.setdefault(repl, []).append(t)
    return by_target


def _parse_version_tuple(ver: str) -> tuple[int, ...]:
    nums = [int(x) for x in re.findall(r"\d+", str(ver or "0"))]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums) if nums else (0,)


def _describe_plugin_subdiff(local_p: dict[str, Any], cloud_p: dict[str, Any]) -> list[str]:
    notes: list[str] = []
    lv = str(local_p.get("version") or "0.0.0")
    cv = str(cloud_p.get("version") or "0.0.0")
    if lv != cv:
        notes.append(f"v{lv} -> v{cv}")
    lskills = local_p.get("skills") or {}
    cskills = cloud_p.get("skills") or {}
    if lskills != cskills:
        changed_sk = sorted(
            k for k in (set(lskills) | set(cskills)) if lskills.get(k) != cskills.get(k)
        )
        notes.append(f"skills({', '.join(changed_sk)})")
    lhooks = (local_p.get("hooks") or {}).get("sha256") or ""
    chooks = (cloud_p.get("hooks") or {}).get("sha256") or ""
    if lhooks != chooks:
        notes.append("hooks.json")
    if (local_p.get("rules_sha256") or "") != (cloud_p.get("rules_sha256") or ""):
        notes.append("rules")
    if not notes:
        notes.append("code/files sha256")
    return notes


def run_audit(home: Path | None = None, *, pull_cloud: bool = False) -> dict[str, Any]:
    """Execute steps 1-4 of plugin-sync-audit (zero plugin mutations; 0 disk writes when pull_cloud=False)."""
    pull_info = pull_cloud_staging(home) if pull_cloud else {"status": "skipped", "detail": ""}
    cloud_manifest, manifest_file_exists = _load_or_synthesize_cloud_manifest(home)
    local_inv = scan_local_inventory(home)
    journal_info = collect_journal_hashtags(home)
    audit_state = load_local_audit_state(home)

    combined_tags: list[dict[str, Any]] = list(journal_info["tags"])
    seen_raw = {t["raw"] for t in combined_tags}
    ignored_unknown = journal_info["ignored_unknown_count"]

    if cloud_manifest:
        for raw_t in (cloud_manifest.get("tag_ledger") or []):
            parsed = parse_hashtags_text(str(raw_t), source="plugins_manifest.json")
            ignored_unknown += parsed["ignored_unknown_count"]
            for t in parsed["tags"]:
                if t["raw"] not in seen_raw:
                    seen_raw.add(t["raw"])
                    combined_tags.append(t)

    tags_by_target = _index_hashtags(combined_tags)

    if cloud_manifest is None:
        return {
            "installed": (gemini_home(home) / "config" / "plugins" / "plugin-sync-audit").is_dir(),
            "manifest_present": False,
            "sync_status": "no_manifest",
            "cloud_pull": pull_info,
            "manifest_version": "",
            "bundle_sha256": "",
            "integrity_ok": True,
            "accepted_manifest_version": str(audit_state.get("accepted_manifest_version") or ""),
            "deferred_manifest_version": str(audit_state.get("deferred_manifest_version") or ""),
            "counts": {"added": 0, "removed": 0, "replaced": 0, "updated": 0, "local_newer": 0, "local_only": 0, "unchanged": len(local_inv["plugins"])},
            "changes": [],
            "hashtags": combined_tags,
            "ignored_unknown_tags": ignored_unknown,
            "journals_scanned": journal_info["journals_scanned"],
            "summary_lines": ["plugins_manifest.json ещё не создан в sync-repo (выполните build-manifest или Push)."],
        }

    expected_sha = compute_bundle_sha256(cloud_manifest)
    declared_sha = str(cloud_manifest.get("bundle_sha256") or "")
    integrity_ok = (not declared_sha) or (declared_sha == expected_sha)
    manifest_ver = str(cloud_manifest.get("manifest_version") or "0.0.0")

    cloud_plugins: dict[str, dict[str, Any]] = cloud_manifest.get("plugins") or {}
    local_plugins: dict[str, dict[str, Any]] = local_inv["plugins"]

    changes: list[dict[str, Any]] = []
    counts = {"added": 0, "removed": 0, "replaced": 0, "updated": 0, "local_newer": 0, "local_only": 0, "unchanged": 0}

    all_names = sorted(set(cloud_plugins) | set(local_plugins))
    for name in all_names:
        cp = cloud_plugins.get(name)
        lp = local_plugins.get(name)
        item_tags = tags_by_target.get(name, [])
        raw_tag_list = [t["raw"] for t in item_tags]
        tag_reasons = [f"#{t['tag']}: {t['reason']}" for t in item_tags if t.get("reason")]

        if cp is not None and lp is None:
            in_bundle = bool(cp.get("in_sync_bundle")) or (sync_repo_dir(home) / "plugins" / name / "plugin.json").is_file()
            repl_from = next((t["target"] for t in item_tags if t["tag"] == "replaced_by" and t["replacement"] == name), "")
            kind = "replaced" if repl_from else "added"
            counts[kind] += 1
            reason = "; ".join(tag_reasons) or (
                f"заменяет {repl_from}" if repl_from else ("в сборке sync-repo" if in_bundle else "внешний/Marketplace плагин")
            )
            changes.append(
                {
                    "kind": kind,
                    "scope": "plugin",
                    "name": name,
                    "replaced_from": repl_from,
                    "replaced_by": "",
                    "local_version": "",
                    "cloud_version": str(cp.get("version") or "0.0.0"),
                    "local_sha256": "",
                    "cloud_sha256": str(cp.get("sha256") or "")[:12],
                    "in_sync_bundle": in_bundle,
                    "pull_action": "install" if in_bundle else "manual_marketplace",
                    "hashtags": raw_tag_list,
                    "reason": reason,
                }
            )
            continue

        if lp is not None and cp is None:
            rem_tag = next((t for t in reversed(item_tags) if t["tag"] == "removed" and t["target"] == name), None)
            repl_tag = next((t for t in reversed(item_tags) if t["tag"] == "replaced_by" and t["target"] == name), None)
            if repl_tag:
                counts["replaced"] += 1
                pull_yes = bool(rem_tag and rem_tag.get("pull") == "yes")
                changes.append(
                    {
                        "kind": "replaced",
                        "scope": "plugin",
                        "name": name,
                        "replaced_from": "",
                        "replaced_by": repl_tag["replacement"],
                        "local_version": str(lp.get("version") or "0.0.0"),
                        "cloud_version": "",
                        "local_sha256": str(lp.get("sha256") or "")[:12],
                        "cloud_sha256": "",
                        "in_sync_bundle": False,
                        "pull_action": "remove" if pull_yes else "keep_local",
                        "hashtags": raw_tag_list,
                        "reason": repl_tag.get("reason") or f"заменён на {repl_tag['replacement']}",
                    }
                )
            elif rem_tag:
                counts["removed"] += 1
                pull_yes = rem_tag.get("pull") == "yes"
                changes.append(
                    {
                        "kind": "removed",
                        "scope": "plugin",
                        "name": name,
                        "replaced_from": "",
                        "replaced_by": "",
                        "local_version": str(lp.get("version") or "0.0.0"),
                        "cloud_version": "",
                        "local_sha256": str(lp.get("sha256") or "")[:12],
                        "cloud_sha256": "",
                        "in_sync_bundle": False,
                        "pull_action": "remove" if pull_yes else "keep_local",
                        "hashtags": raw_tag_list,
                        "reason": (rem_tag.get("reason") or "удалён в манифесте") + f" (pull={rem_tag.get('pull', 'no')})",
                    }
                )
            else:
                counts["local_only"] += 1
                changes.append(
                    {
                        "kind": "local_only",
                        "scope": "plugin",
                        "name": name,
                        "replaced_from": "",
                        "replaced_by": "",
                        "local_version": str(lp.get("version") or "0.0.0"),
                        "cloud_version": "",
                        "local_sha256": str(lp.get("sha256") or "")[:12],
                        "cloud_sha256": "",
                        "in_sync_bundle": False,
                        "pull_action": "keep_local",
                        "hashtags": raw_tag_list,
                        "reason": "; ".join(tag_reasons) or "локальный плагин (нет в облачном манифесте)",
                    }
                )
            continue

        # Present in both cloud and local
        assert cp is not None and lp is not None
        if str(cp.get("sha256") or "") != str(lp.get("sha256") or "") or str(cp.get("version") or "") != str(lp.get("version") or ""):
            in_bundle = bool(cp.get("in_sync_bundle")) or (sync_repo_dir(home) / "plugins" / name / "plugin.json").is_file()
            lv_str = str(lp.get("version") or "0.0.0")
            cv_str = str(cp.get("version") or "0.0.0")
            is_local_newer = _parse_version_tuple(lv_str) > _parse_version_tuple(cv_str)
            sub = _describe_plugin_subdiff(lp, cp)
            reason_parts = list(sub)
            if is_local_newer:
                reason_parts.append("локальная версия новее манифеста (защита от отката)")
            if tag_reasons:
                reason_parts.extend(tag_reasons)
            kind_val = "local_newer" if is_local_newer else "updated"
            counts[kind_val] += 1
            changes.append(
                {
                    "kind": kind_val,
                    "scope": "plugin",
                    "name": name,
                    "replaced_from": "",
                    "replaced_by": "",
                    "local_version": lv_str,
                    "cloud_version": cv_str,
                    "local_sha256": str(lp.get("sha256") or "")[:12],
                    "cloud_sha256": str(cp.get("sha256") or "")[:12],
                    "in_sync_bundle": in_bundle,
                    "pull_action": "keep_local" if is_local_newer else ("update" if in_bundle else "manual_marketplace"),
                    "hashtags": raw_tag_list,
                    "reason": "; ".join(reason_parts),
                }
            )
        else:
            counts["unchanged"] += 1

    # Standalone skills diff
    c_skills = cloud_manifest.get("standalone_skills") or {}
    l_skills = local_inv["standalone_skills"]
    for sk in sorted(set(c_skills) | set(l_skills)):
        cs = c_skills.get(sk)
        ls = l_skills.get(sk)
        stags = [t["raw"] for t in tags_by_target.get(sk, [])]
        if cs and not ls:
            counts["added"] += 1
            changes.append(
                {
                    "kind": "added",
                    "scope": "skill",
                    "name": sk,
                    "replaced_from": "",
                    "replaced_by": "",
                    "local_version": "",
                    "cloud_version": "SKILL",
                    "local_sha256": "",
                    "cloud_sha256": str(cs.get("sha256") or "")[:12],
                    "in_sync_bundle": (sync_repo_dir(home) / "skills" / sk / "SKILL.md").is_file(),
                    "pull_action": "install" if (sync_repo_dir(home) / "skills" / sk / "SKILL.md").is_file() else "keep_local",
                    "hashtags": stags,
                    "reason": "standalone skill добавлен в манифест",
                }
            )
        elif ls and cs and cs.get("sha256") != ls.get("sha256"):
            counts["updated"] += 1
            changes.append(
                {
                    "kind": "updated",
                    "scope": "skill",
                    "name": sk,
                    "replaced_from": "",
                    "replaced_by": "",
                    "local_version": "SKILL",
                    "cloud_version": "SKILL",
                    "local_sha256": str(ls.get("sha256") or "")[:12],
                    "cloud_sha256": str(cs.get("sha256") or "")[:12],
                    "in_sync_bundle": (sync_repo_dir(home) / "skills" / sk / "SKILL.md").is_file(),
                    "pull_action": "update" if (sync_repo_dir(home) / "skills" / sk / "SKILL.md").is_file() else "keep_local",
                    "hashtags": stags,
                    "reason": "SKILL.md sha256 изменён",
                }
            )

    # Standalone hooks diff
    c_hooks = cloud_manifest.get("standalone_hooks") or {}
    l_hooks = local_inv["standalone_hooks"]
    if (c_hooks.get("sha256") or "") != (l_hooks.get("sha256") or ""):
        if c_hooks.get("present") and not l_hooks.get("present"):
            counts["added"] += 1
            hkind = "added"
        elif not c_hooks.get("present") and l_hooks.get("present"):
            counts["local_only"] += 1
            hkind = "local_only"
        else:
            counts["updated"] += 1
            hkind = "updated"
        changes.append(
            {
                "kind": hkind,
                "scope": "hook",
                "name": "config/hooks.json",
                "replaced_from": "",
                "replaced_by": "",
                "local_version": ",".join(l_hooks.get("names") or []),
                "cloud_version": ",".join(c_hooks.get("names") or []),
                "local_sha256": str(l_hooks.get("sha256") or "")[:12],
                "cloud_sha256": str(c_hooks.get("sha256") or "")[:12],
                "in_sync_bundle": (sync_repo_dir(home) / "hooks.json").is_file(),
                "pull_action": "update" if (sync_repo_dir(home) / "hooks.json").is_file() else "keep_local",
                "hashtags": [],
                "reason": "global hooks.json отличается",
            }
        )

    actionable_count = counts["added"] + counts["removed"] + counts["replaced"] + counts["updated"]
    if not integrity_ok:
        sync_status = "integrity_error"
    elif counts["local_newer"] > 0:
        sync_status = "local_newer"
    elif actionable_count == 0:
        sync_status = "in_sync"
    elif (
        audit_state.get("decision") == "kept_local"
        and str(audit_state.get("deferred_manifest_version") or "") == manifest_ver
    ):
        sync_status = "kept_local"
    else:
        sync_status = "out_of_sync"

    summary_lines: list[str] = [
        f"Manifest v{manifest_ver} (sha256:{expected_sha[:12]}) · status={sync_status} · unchanged={counts['unchanged']}"
    ]
    for ch in changes[:20]:
        tags_str = (" " + " ".join(ch["hashtags"])) if ch["hashtags"] else ""
        ver_str = ""
        if ch["local_version"] and ch["cloud_version"] and ch["local_version"] != ch["cloud_version"]:
            ver_str = f" ({ch['local_version']} -> {ch['cloud_version']})"
        elif ch["cloud_version"]:
            ver_str = f" (v{ch['cloud_version']})"
        elif ch["local_version"]:
            ver_str = f" (v{ch['local_version']})"
        summary_lines.append(
            f"- [{ch['kind'].upper()}] {ch['scope']}:{ch['name']}{ver_str} — {ch['reason']}{tags_str}"
        )

    return {
        "installed": (gemini_home(home) / "config" / "plugins" / "plugin-sync-audit").is_dir(),
        "manifest_present": manifest_file_exists,
        "sync_status": sync_status,
        "cloud_pull": pull_info,
        "manifest_version": manifest_ver,
        "bundle_sha256": expected_sha,
        "integrity_ok": integrity_ok,
        "source_device": str(cloud_manifest.get("source_device") or ""),
        "generated_at": str(cloud_manifest.get("generated_at") or ""),
        "accepted_manifest_version": str(audit_state.get("accepted_manifest_version") or ""),
        "deferred_manifest_version": str(audit_state.get("deferred_manifest_version") or ""),
        "last_decision": str(audit_state.get("decision") or ""),
        "last_decision_at": str(audit_state.get("updated_at") or ""),
        "counts": counts,
        "changes": changes,
        "hashtags": combined_tags,
        "ignored_unknown_tags": ignored_unknown,
        "journals_scanned": journal_info["journals_scanned"],
        "summary_lines": summary_lines,
    }


# ---------------------------------------------------------------------------
# Step 5: User-Confirmed Apply or Keep (with Manifest Version Guard)
# ---------------------------------------------------------------------------
def _should_ignore_name(name: str) -> bool:
    return name in IGNORED_DIRS or name.endswith(IGNORED_SUFFIXES)


def _overlay_copy_tree(src: Path, dst: Path) -> None:
    """In-place file-by-file overlay copy that never leaves dst empty when Windows directory handles are locked."""
    dst.mkdir(parents=True, exist_ok=True)
    expected_rel_files: set[str] = set()
    expected_rel_dirs: set[str] = set()

    for item in sorted(src.rglob("*"), key=lambda p: p.relative_to(src).as_posix()):
        rel = item.relative_to(src)
        if any(_should_ignore_name(part) for part in rel.parts):
            continue
        target = dst / rel
        if item.is_dir():
            expected_rel_dirs.add(rel.as_posix())
            target.mkdir(parents=True, exist_ok=True)
        elif item.is_file():
            expected_rel_files.add(rel.as_posix())
            target.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix=".psa_cp_", suffix=".tmp", dir=str(target.parent))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(item.read_bytes())
                try:
                    os.replace(tmp_name, target)
                except PermissionError:
                    os.unlink(tmp_name)
                    shutil.copy2(item, target)
            except Exception:
                try:
                    if os.path.exists(tmp_name):
                        os.unlink(tmp_name)
                except OSError:
                    pass
                raise

    for existing in sorted(dst.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        rel = existing.relative_to(dst)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        rel_key = rel.as_posix()
        try:
            if existing.is_file() and rel_key not in expected_rel_files:
                existing.unlink()
            elif existing.is_dir() and rel_key not in expected_rel_dirs and not any(existing.iterdir()):
                existing.rmdir()
        except OSError:
            pass


def _copy_clean_tree(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)

    def _ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if _should_ignore_name(n)}

    if not dst.exists():
        shutil.copytree(src, dst, ignore=_ignore)
        return

    stage_dir = Path(tempfile.mkdtemp(prefix=f".psa_stage_{dst.name}_", dir=str(dst.parent)))
    staged_copy = stage_dir / dst.name
    old_dir = dst.parent / f".psa_old_{dst.name}_{os.getpid()}_{int(time.time() * 1000)}"
    try:
        shutil.copytree(src, staged_copy, ignore=_ignore)
        swapped = False
        try:
            os.replace(dst, old_dir)
            try:
                os.replace(staged_copy, dst)
                swapped = True
            except OSError:
                os.replace(old_dir, dst)
        except OSError:
            swapped = False

        if swapped:
            shutil.rmtree(old_dir, ignore_errors=True)
        else:
            _overlay_copy_tree(staged_copy, dst)
    finally:
        if dst.exists() and old_dir.exists():
            shutil.rmtree(old_dir, ignore_errors=True)
        shutil.rmtree(stage_dir, ignore_errors=True)


def _adapt_local_windows_paths(plugin_dir: Path, home: Path) -> None:
    """Rewrite user-specific Windows paths inside copied plugin files to match the current PC."""
    if os.name != "nt":
        return
    py_exe = sys.executable
    pyw_candidate = Path(py_exe).with_name("pythonw.exe")
    pyw_exe = str(pyw_candidate if pyw_candidate.is_file() else Path(py_exe))
    uv_exe = shutil.which("uv") or ""
    uvx_exe = shutil.which("uvx") or ""
    gemini_str = str(home)

    for rel in ("hooks.json", "rules/AGENTS.md", "mcp_config.json", "scripts/ensure_running.py"):
        fp = plugin_dir / rel
        if not fp.is_file():
            continue
        raw = fp.read_text(encoding="utf-8")
        updated = raw
        if fp.suffix.lower() == ".json":
            py_j = py_exe.replace("\\", "\\\\")
            gem_j = gemini_str.replace("\\", "\\\\")
            updated = _RE_WIN_PYTHON.sub(lambda _: py_j, updated)
            updated = _RE_WIN_GEMINI.sub(lambda _: gem_j, updated)
            if uv_exe:
                uv_j = uv_exe.replace("\\", "\\\\")
                updated = _RE_WIN_UV.sub(lambda _: uv_j, updated)
            if uvx_exe:
                uvx_j = uvx_exe.replace("\\", "\\\\")
                updated = _RE_WIN_UVX.sub(lambda _: uvx_j, updated)
        else:
            updated = _RE_WIN_PYTHONW.sub(lambda _: pyw_exe, updated)
            updated = _RE_WIN_PYTHON.sub(lambda _: py_exe, updated)
            updated = _RE_WIN_GEMINI.sub(lambda _: gemini_str, updated)
        if updated != raw:
            fp.write_text(updated, encoding="utf-8")

    skills_root = plugin_dir / "skills"
    if skills_root.is_dir():
        for sk_md in skills_root.rglob("SKILL.md"):
            raw = sk_md.read_text(encoding="utf-8")
            updated = _RE_WIN_PYTHON.sub(lambda _: py_exe, raw)
            updated = _RE_WIN_GEMINI.sub(lambda _: gemini_str, updated)
            if updated != raw:
                sk_md.write_text(updated, encoding="utf-8")


def _verify_expected_manifest(
    home: Path | None,
    expected_manifest_version: str,
    expected_bundle_sha256: str = "",
) -> tuple[dict[str, Any], str]:
    exp_ver = (expected_manifest_version or "").strip()
    if not exp_ver:
        raise ValueError("expected_manifest_version обязателен перед применением сборки")

    cloud_manifest, exists = _load_or_synthesize_cloud_manifest(home)
    if cloud_manifest is None or not exists:
        raise FileNotFoundError("Облачный манифест plugins_manifest.json не найден в sync-repo")

    actual_ver = str(cloud_manifest.get("manifest_version") or "")
    if actual_ver != exp_ver:
        raise ManifestVersionMismatchError(
            f"Версия манифеста изменилась: ожидалась '{exp_ver}', в sync-repo сейчас '{actual_ver}'. Повторите проверку."
        )

    calc_sha = compute_bundle_sha256(cloud_manifest)
    declared_sha = str(cloud_manifest.get("bundle_sha256") or "")
    if declared_sha and declared_sha != calc_sha:
        raise ManifestVersionMismatchError(
            "Контрольная сумма SHA-256 манифеста plugins_manifest.json не совпадает с содержимым (нарушена целостность)."
        )
    if expected_bundle_sha256.strip() and calc_sha != expected_bundle_sha256.strip():
        raise ManifestVersionMismatchError(
            "SHA-256 сборки изменился с момента проверки. Нажмите «Проверить» ещё раз."
        )
    return cloud_manifest, calc_sha


def apply_manifest_update(
    expected_manifest_version: str,
    *,
    expected_bundle_sha256: str = "",
    allow_downgrade: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    """Apply confirmed assembly update from `sync-repo` after verifying manifest version & SHA-256."""
    with _APPLY_LOCK:
        return _apply_manifest_update_locked(
            expected_manifest_version,
            expected_bundle_sha256=expected_bundle_sha256,
            allow_downgrade=allow_downgrade,
            home=home,
        )


def _apply_manifest_update_locked(
    expected_manifest_version: str,
    *,
    expected_bundle_sha256: str = "",
    allow_downgrade: bool = False,
    home: Path | None = None,
) -> dict[str, Any]:
    base = gemini_home(home)
    _, calc_sha = _verify_expected_manifest(home, expected_manifest_version, expected_bundle_sha256)
    audit = run_audit(home, pull_cloud=False)

    srepo = sync_repo_dir(home)
    pdest_root = base / "config" / "plugins"
    pdest_root.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    bdir = backup_root_dir(home) / stamp
    applied: list[str] = []
    removed: list[str] = []
    skipped_manual: list[str] = []
    skipped_downgrade: list[str] = []

    for ch in audit["changes"]:
        scope = ch["scope"]
        name = ch["name"]
        action = ch["pull_action"]

        if scope == "plugin":
            src = srepo / "plugins" / name
            dst = pdest_root / name
            if ch["kind"] == "local_newer" and not allow_downgrade:
                skipped_downgrade.append(name)
                continue
            effective_action = "update" if (ch["kind"] == "local_newer" and allow_downgrade and ch.get("in_sync_bundle")) else action
            if effective_action in ("install", "update"):
                if not (src / "plugin.json").is_file():
                    skipped_manual.append(name)
                    continue
                if dst.is_dir():
                    _copy_clean_tree(dst, bdir / "plugins" / name)
                _copy_clean_tree(src, dst)
                _adapt_local_windows_paths(dst, base)
                applied.append(name)
            elif effective_action == "remove":
                if dst.is_dir():
                    _copy_clean_tree(dst, bdir / "removed_plugins" / name)
                    shutil.rmtree(dst, ignore_errors=True)
                    removed.append(name)
            elif effective_action == "manual_marketplace":
                skipped_manual.append(name)

        elif scope == "skill" and action in ("install", "update"):
            src = srepo / "skills" / name
            dst = base / "config" / "skills" / name
            if (src / "SKILL.md").is_file():
                if dst.is_dir():
                    _copy_clean_tree(dst, bdir / "skills" / name)
                _copy_clean_tree(src, dst)
                applied.append(f"skill:{name}")

        elif scope == "hook" and action == "update":
            src = srepo / "hooks.json"
            dst = base / "config" / "hooks.json"
            if src.is_file():
                if dst.is_file():
                    (bdir / "config").mkdir(parents=True, exist_ok=True)
                    shutil.copy2(dst, bdir / "config" / "hooks.json")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                applied.append("config/hooks.json")

    state_payload = {
        "decision": "applied",
        "accepted_manifest_version": expected_manifest_version.strip(),
        "accepted_bundle_sha256": calc_sha,
        "deferred_manifest_version": "",
        "updated_at": _utc_now(),
        "applied_items": applied,
        "removed_items": removed,
        "backup_dir": str(bdir) if bdir.exists() else "",
    }
    _atomic_write_json(local_audit_state_path(home), state_payload)
    refreshed = run_audit(home, pull_cloud=False)
    return {
        "ok": True,
        "action": "apply",
        "applied": applied,
        "removed": removed,
        "skipped_manual": skipped_manual,
        "skipped_downgrade": skipped_downgrade,
        "backup_dir": state_payload["backup_dir"],
        "audit": refreshed,
    }


def keep_current_assembly(
    expected_manifest_version: str,
    *,
    expected_bundle_sha256: str = "",
    home: Path | None = None,
) -> dict[str, Any]:
    """Record user confirmation to stay on current local assembly for this manifest version."""
    with _APPLY_LOCK:
        _, calc_sha = _verify_expected_manifest(home, expected_manifest_version, expected_bundle_sha256)
        prev = load_local_audit_state(home)
        state_payload = {
            "decision": "kept_local",
            "accepted_manifest_version": str(prev.get("accepted_manifest_version") or ""),
            "accepted_bundle_sha256": str(prev.get("accepted_bundle_sha256") or ""),
            "deferred_manifest_version": expected_manifest_version.strip(),
            "deferred_bundle_sha256": calc_sha,
            "updated_at": _utc_now(),
        }
        _atomic_write_json(local_audit_state_path(home), state_payload)
        refreshed = run_audit(home, pull_cloud=False)
        return {
            "ok": True,
            "action": "keep",
            "deferred_manifest_version": expected_manifest_version.strip(),
            "audit": refreshed,
        }


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    parser = argparse.ArgumentParser(description="Antigravity 2-PC Plugin Sync & Manifest Audit")
    sub = parser.add_subparsers(dest="cmd")

    p_chk = sub.add_parser("check", help="Run non-destructive sync audit")
    p_chk.add_argument("--pull", action="store_true", help="Pull sync-repo staging from cloud first")
    p_chk.add_argument("--compact", action="store_true", help="Print token-minimal summary lines instead of full JSON")

    p_bld = sub.add_parser("build-manifest", help="Generate/update sync-repo/plugins_manifest.json")
    p_bld.add_argument("--version", default="", help="Explicit manifest_version override")
    p_bld.add_argument("--tag", action="append", default=[], help="Attach compact whitelisted hashtag to tag_ledger")

    p_app = sub.add_parser("apply", help="Apply confirmed cloud assembly update")
    p_app.add_argument("--expected-version", required=True, help="Confirmed manifest_version to verify before applying")
    p_app.add_argument("--expected-sha256", default="", help="Optional bundle_sha256 guard")

    p_keep = sub.add_parser("keep", help="Keep current local assembly and defer cloud manifest version")
    p_keep.add_argument("--expected-version", required=True, help="Cloud manifest_version being deferred")
    p_keep.add_argument("--expected-sha256", default="", help="Optional bundle_sha256 guard")

    sub.add_parser("status", help="Read current sync status without pulling")

    args = parser.parse_args(argv)
    cmd = args.cmd or "status"

    try:
        if cmd in ("check", "status"):
            res = run_audit(pull_cloud=bool(getattr(args, "pull", False)))
            if getattr(args, "compact", False):
                print("\n".join(res["summary_lines"]))
            else:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if cmd == "build-manifest":
            manifest = build_manifest(explicit_version=args.version, extra_tags=args.tag)
            print(
                json.dumps(
                    {
                        "ok": True,
                        "manifest_path": str(cloud_manifest_path()),
                        "manifest_version": manifest["manifest_version"],
                        "bundle_sha256": manifest["bundle_sha256"],
                        "plugins_count": len(manifest["plugins"]),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if cmd == "apply":
            res = apply_manifest_update(args.expected_version, expected_bundle_sha256=args.expected_sha256)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
        if cmd == "keep":
            res = keep_current_assembly(args.expected_version, expected_bundle_sha256=args.expected_sha256)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0
    except ManifestVersionMismatchError as exc:
        print(json.dumps({"ok": False, "error_code": "VERSION_MISMATCH", "error": str(exc)}, ensure_ascii=False))
        return 2
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
