"""Shared configuration state for the smart-router plugin."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any


def state_path() -> Path:
    override = os.environ.get("AG_GEMINI_HOME", "").strip()
    base = Path(override) if override else (Path.home() / ".gemini")
    return base / "smart-router" / "state.json"


STATE_PATH = state_path()

DEFAULT_STATE: dict[str, Any] = {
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
    "local_llm_fallback": True,
    "local_llm_url": "http://127.0.0.1:8080",
    "local_llm_model": "qwen3.6-35b-a3b-ud-q3_k_m",
}

ENUM_KEYS: dict[str, tuple[str, ...]] = {
    "plugin_profile": ("economy", "standard", "ui", "marathon"),
}

# Free-form model ids: conservative charset, bounded length.
MODEL_KEYS = ("preflight_groq_model", "preflight_openrouter_model", "local_llm_model")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/\-]{1,100}$")
LOCAL_URL_RE = re.compile(r"^http://(127\.0\.0\.1|localhost):\d{2,5}/?$")

BOOL_KEYS = (
    "auto_routing",
    "safety_gate",
    "pro_escalation",
    "show_badge",
    "guard_ssh",
    "guard_kernel",
    "guard_services",
    "guard_db",
    "guard_git",
    "guard_registry",
    "preflight_ai",
    "overkill_lock",
    "local_llm_fallback",
)

INT_BOUNDS = {
    "trivial_max_chars": (40, 200),
    "deep_min_chars": (200, 1000),
}


def _clamp_int(value: Any, default: int, lo: int, hi: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, num))


def normalize_state(data: dict[str, Any] | None) -> dict[str, Any]:
    state = dict(DEFAULT_STATE)
    if not isinstance(data, dict):
        return state
    for key in BOOL_KEYS:
        if key in data and isinstance(data[key], bool):
            state[key] = data[key]
    for key, (lo, hi) in INT_BOUNDS.items():
        if key in data:
            state[key] = _clamp_int(data[key], DEFAULT_STATE[key], lo, hi)
    for key, allowed in ENUM_KEYS.items():
        if data.get(key) in allowed:
            state[key] = data[key]
    for key in MODEL_KEYS:
        val = data.get(key)
        if isinstance(val, str) and MODEL_ID_RE.match(val.strip()):
            state[key] = val.strip()
    lurl = data.get("local_llm_url")
    if isinstance(lurl, str) and LOCAL_URL_RE.match(lurl.strip()):
        state["local_llm_url"] = lurl.strip().rstrip("/")
    return state


def atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    """Atomically write JSON via temp file + os.replace with brief Windows retry."""
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".sr_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        last_err: OSError | None = None
        for attempt in range(3):
            try:
                os.replace(tmp_name, target)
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


def load_state(path: Path | None = None) -> dict[str, Any]:
    target = path or state_path()
    try:
        if target.exists():
            raw = json.loads(target.read_text(encoding="utf-8"))
            clean = normalize_state(raw)
            # Persist normalized show_badge default if missing from an older state.json
            if isinstance(raw, dict) and "show_badge" not in raw:
                try:
                    atomic_write_json(target, clean)
                except Exception:
                    pass
            return clean
    except Exception:
        pass
    return dict(DEFAULT_STATE)


def save_state(state: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = path or state_path()
    clean = normalize_state(state)
    atomic_write_json(target, clean)
    return clean
