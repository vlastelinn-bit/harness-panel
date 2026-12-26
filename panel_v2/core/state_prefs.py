"""Per-PC local preferences storage and boot-time theme/language validation.

Stores user preferences strictly outside any Git sync directory:
  ~/.gemini/local/control_panel_prefs.json (overridable via AG_PANEL_PREFS_PATH).

Zero disk writes occur on read or fresh boot when the file does not exist yet.
"""

from __future__ import annotations

import json
import os
import re
import socket
import tempfile
from pathlib import Path
from typing import Any

VALID_THEMES: tuple[str, ...] = ("proxmox", "mikrotik", "cockpit")
DEFAULT_THEME: str = "proxmox"

VALID_LANGUAGES: tuple[str, ...] = ("ru", "en", "zh")
DEFAULT_LANGUAGE: str = "ru"

VALID_COLOR_SCHEMES: tuple[str, ...] = ("dark", "light", "warm", "system")
DEFAULT_COLOR_SCHEME: str = "dark"

_DIALOG_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,80}$")


def get_device_id() -> str:
    """Return a sanitized hostname identifier for the current machine."""
    raw = socket.gethostname() or "local-pc"
    cleaned = re.sub(r"[^a-zA-Z0-9._-]", "-", raw).strip("-")
    return cleaned or "local-pc"


def get_prefs_path() -> Path:
    """Return the path to the per-PC local preferences JSON file."""
    override = os.environ.get("AG_PANEL_PREFS_PATH", "").strip()
    if override:
        return Path(override)
    return Path.home() / ".gemini" / "local" / "control_panel_prefs.json"


def _default_stored() -> dict[str, Any]:
    return {
        "theme": None,
        "language": DEFAULT_LANGUAGE,
        "color_scheme": DEFAULT_COLOR_SCHEME,
        "autostart_windows": False,
        "show_tray_icon": True,
        "show_archived_dialogs": False,
        "show_service_dialogs": False,
        "archived_dialog_ids": [],
    }


def _sanitize_dialog_ids(raw_list: Any) -> list[str]:
    if not isinstance(raw_list, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_list:
        if not isinstance(item, str):
            continue
        val = item.strip()
        if val and _DIALOG_ID_RE.match(val) and val not in seen:
            seen.add(val)
            out.append(val)
            if len(out) >= 500:
                break
    return out


def _read_raw_prefs(path: Path) -> tuple[dict[str, Any], bool]:
    """Read stored JSON without modifying the filesystem. Returns (data, corrupt)."""
    if not path.is_file():
        return _default_stored(), False
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            return _default_stored(), True
        return parsed, False
    except Exception:
        return _default_stored(), True


def load_prefs() -> dict[str, Any]:
    """Load and validate per-PC preferences on startup or request.

    Always falls back to `DEFAULT_THEME` ('proxmox') and `DEFAULT_LANGUAGE` ('ru')
    on fresh install or invalid config. Never writes to disk during load.
    """
    path = get_prefs_path()
    raw, corrupt = _read_raw_prefs(path)

    raw_theme = raw.get("theme")
    fallback_used = corrupt
    if isinstance(raw_theme, str) and raw_theme in VALID_THEMES:
        active_theme = raw_theme
        is_custom_pinned = True
    else:
        if raw_theme is not None:
            fallback_used = True
        active_theme = DEFAULT_THEME
        is_custom_pinned = False

    raw_lang = raw.get("language")
    if isinstance(raw_lang, str) and raw_lang in VALID_LANGUAGES:
        active_lang = raw_lang
    else:
        if raw_lang is not None:
            fallback_used = True
        active_lang = DEFAULT_LANGUAGE

    raw_scheme = raw.get("color_scheme")
    if isinstance(raw_scheme, str) and raw_scheme in VALID_COLOR_SCHEMES:
        active_scheme = raw_scheme
    else:
        if raw_scheme is not None:
            fallback_used = True
        active_scheme = DEFAULT_COLOR_SCHEME

    autostart = raw.get("autostart_windows")
    show_tray = raw.get("show_tray_icon")
    show_archived = raw.get("show_archived_dialogs")
    show_service = raw.get("show_service_dialogs")
    archived_ids = _sanitize_dialog_ids(raw.get("archived_dialog_ids"))

    return {
        "device_id": get_device_id(),
        "theme": active_theme,
        "default_theme": DEFAULT_THEME,
        "valid_themes": list(VALID_THEMES),
        "language": active_lang,
        "default_language": DEFAULT_LANGUAGE,
        "valid_languages": list(VALID_LANGUAGES),
        "color_scheme": active_scheme,
        "default_color_scheme": DEFAULT_COLOR_SCHEME,
        "valid_color_schemes": list(VALID_COLOR_SCHEMES),
        "is_custom_pinned": is_custom_pinned,
        "validated_on_boot": True,
        "fallback_used": fallback_used,
        "autostart_windows": autostart if isinstance(autostart, bool) else False,
        "show_tray_icon": show_tray if isinstance(show_tray, bool) else True,
        "show_archived_dialogs": show_archived if isinstance(show_archived, bool) else False,
        "show_service_dialogs": show_service if isinstance(show_service, bool) else False,
        "archived_dialog_ids": archived_ids,
        "prefs_path": str(path),
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".prefs_", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_prefs(patch: dict[str, Any]) -> dict[str, Any]:
    """Validate and atomically persist updated preferences for the current PC."""
    if not isinstance(patch, dict):
        raise ValueError("Payload must be a JSON object")

    path = get_prefs_path()
    current_raw, _ = _read_raw_prefs(path)
    next_stored: dict[str, Any] = {
        "theme": current_raw.get("theme") if current_raw.get("theme") in VALID_THEMES else None,
        "language": current_raw.get("language") if current_raw.get("language") in VALID_LANGUAGES else DEFAULT_LANGUAGE,
        "color_scheme": (
            current_raw.get("color_scheme")
            if current_raw.get("color_scheme") in VALID_COLOR_SCHEMES
            else DEFAULT_COLOR_SCHEME
        ),
        "autostart_windows": (
            current_raw["autostart_windows"]
            if isinstance(current_raw.get("autostart_windows"), bool)
            else False
        ),
        "show_tray_icon": (
            current_raw["show_tray_icon"]
            if isinstance(current_raw.get("show_tray_icon"), bool)
            else True
        ),
        "show_archived_dialogs": (
            current_raw["show_archived_dialogs"]
            if isinstance(current_raw.get("show_archived_dialogs"), bool)
            else False
        ),
        "show_service_dialogs": (
            current_raw["show_service_dialogs"]
            if isinstance(current_raw.get("show_service_dialogs"), bool)
            else False
        ),
        "archived_dialog_ids": _sanitize_dialog_ids(current_raw.get("archived_dialog_ids")),
    }

    if patch.get("reset_theme") is True:
        next_stored["theme"] = None
    elif "theme" in patch and patch["theme"] is not None:
        theme = str(patch["theme"]).strip()
        if theme not in VALID_THEMES:
            raise ValueError(f"Unsupported theme '{theme}'. Valid themes: {', '.join(VALID_THEMES)}")
        next_stored["theme"] = theme

    if "language" in patch and patch["language"] is not None:
        lang = str(patch["language"]).strip().lower()
        if lang not in VALID_LANGUAGES:
            raise ValueError(f"Unsupported language '{lang}'. Valid languages: {', '.join(VALID_LANGUAGES)}")
        next_stored["language"] = lang

    if "color_scheme" in patch and patch["color_scheme"] is not None:
        scheme = str(patch["color_scheme"]).strip().lower()
        if scheme not in VALID_COLOR_SCHEMES:
            raise ValueError(
                f"Unsupported color_scheme '{scheme}'. Valid schemes: {', '.join(VALID_COLOR_SCHEMES)}"
            )
        next_stored["color_scheme"] = scheme

    for bkey in ("autostart_windows", "show_tray_icon", "show_archived_dialogs", "show_service_dialogs"):
        if bkey in patch:
            if not isinstance(patch[bkey], bool):
                raise ValueError(f"'{bkey}' must be a boolean")
            next_stored[bkey] = patch[bkey]

    if "archived_dialog_ids" in patch:
        if not isinstance(patch["archived_dialog_ids"], list):
            raise ValueError("'archived_dialog_ids' must be a list")
        next_stored["archived_dialog_ids"] = _sanitize_dialog_ids(patch["archived_dialog_ids"])

    prev_comparable = {
        "theme": current_raw.get("theme"),
        "language": current_raw.get("language"),
        "color_scheme": current_raw.get("color_scheme"),
        "autostart_windows": current_raw.get("autostart_windows"),
        "show_tray_icon": current_raw.get("show_tray_icon"),
        "show_archived_dialogs": current_raw.get("show_archived_dialogs", False),
        "show_service_dialogs": current_raw.get("show_service_dialogs", False),
        "archived_dialog_ids": _sanitize_dialog_ids(current_raw.get("archived_dialog_ids")),
    }
    if path.is_file() and next_stored == prev_comparable:
        return load_prefs()

    _atomic_write_json(path, next_stored)
    return load_prefs()


def set_dialog_archived(dialog_id: str, archived: bool) -> dict[str, Any]:
    """Add or remove a single conversation ID from manual `archived_dialog_ids`."""
    cid = str(dialog_id or "").strip()
    if not cid or not _DIALOG_ID_RE.match(cid):
        raise ValueError("Invalid dialog id")
    cur = load_prefs()
    ids = list(cur.get("archived_dialog_ids") or [])
    if archived:
        if cid not in ids:
            ids.append(cid)
    else:
        ids = [x for x in ids if x != cid]
    return save_prefs({"archived_dialog_ids": ids})
