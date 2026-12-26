"""Read-only Antigravity conversation scanner, classifier, archive bridge, and Context Decay (%) metric.

Inspects ~/.gemini/antigravity/brain/<id>/.system_generated/logs/transcript.jsonl
without creating any files or touching SSD TBW.
"""

from __future__ import annotations

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core import legacy_bridge as legacy
from core import state_prefs

_USER_REQ_RE = re.compile(r"<USER_REQUEST>\s*([\s\S]*?)\s*</USER_REQUEST>", re.IGNORECASE)
_AT_FILE_RE = re.compile(r"@\[([^\[\]\r\n]+)\]")
_SUBAGENT_MSG_RE = re.compile(
    r"\[Message\]\s+timestamp=[^\s]+\s+sender=([0-9a-fA-F-]{8,64})\s+priority=[^\s]+\s+content=([\s\S]*?)(?:</SYSTEM_MESSAGE>|\Z)",
    re.IGNORECASE,
)
_AUTOMATION_PREFIX_RE = re.compile(r"^\s*\[(?:AUTOMATION|SCHEDULED|CRON)\]", re.IGNORECASE)

_TRANSCRIPT_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_TRANSCRIPT_CACHE_LOCK = threading.Lock()

# In-memory IDE metadata synced by ensure_running.py (0 disk writes!, bounded to MAX_IDE_META_ENTRIES)
MAX_IDE_META_ENTRIES = 1000
_IDE_DIALOG_META: dict[str, dict[str, Any]] = {}
_IDE_META_LOCK = threading.Lock()


def clear_transcript_cache() -> None:
    """Clear in-memory transcript parse cache."""
    with _TRANSCRIPT_CACHE_LOCK:
        _TRANSCRIPT_CACHE.clear()


def clear_ide_metadata_cache() -> None:
    """Clear in-memory IDE conversation metadata cache."""
    with _IDE_META_LOCK:
        _IDE_DIALOG_META.clear()


def update_ide_dialogs_metadata(conversations: list[dict[str, Any]]) -> dict[str, Any]:
    """Store sanitized IDE conversation flags (archived, pinned, starred, title, parent_id) strictly in RAM."""
    if not isinstance(conversations, list):
        raise ValueError("'conversations' must be a list")
    synced = 0
    with _IDE_META_LOCK:
        for item in conversations[:500]:
            if not isinstance(item, dict):
                continue
            cid = str(item.get("id") or "").strip()
            if not cid:
                continue
            annotations = item.get("annotations") if isinstance(item.get("annotations"), dict) else {}
            metadata = item.get("metadata") if isinstance(item.get("metadata"), dict) else {}
            state_obj = item.get("state") if isinstance(item.get("state"), dict) else {}

            archived = bool(item["archived"]) if "archived" in item else bool(annotations.get("archived"))
            pinned = bool(item["pinned"]) if "pinned" in item else bool(annotations.get("pinned"))
            starred = bool(item["starred"]) if "starred" in item else bool(annotations.get("starred"))
            raw_title = str(
                item.get("title")
                or annotations.get("title")
                or state_obj.get("summary")
                or ""
            ).strip()
            has_custom_title = bool(item.get("title") or annotations.get("title"))
            parent_id = str(item.get("parent_id") or metadata.get("parentConversationId") or "").strip()

            _IDE_DIALOG_META.pop(cid, None)
            _IDE_DIALOG_META[cid] = {
                "archived": archived,
                "pinned": pinned,
                "starred": starred,
                "title": raw_title[:240],
                "has_custom_title": has_custom_title,
                "parent_id": parent_id[:64],
            }
            synced += 1
        while len(_IDE_DIALOG_META) > MAX_IDE_META_ENTRIES:
            oldest_key = next(iter(_IDE_DIALOG_META))
            _IDE_DIALOG_META.pop(oldest_key, None)
    return {"synced": synced, "cached_total": len(_IDE_DIALOG_META)}


def _parse_iso_utc(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _extract_basename(raw_path: str) -> str:
    cleaned = raw_path.strip().strip("\"'")
    # Split on both Windows '\' and POSIX '/' without OS-dependent Path bugs
    parts = [p for p in re.split(r"[\\/]+", cleaned) if p]
    return parts[-1] if parts else cleaned


def _truncate_on_word_boundary(text: str, max_len: int = 72) -> str:
    if len(text) <= max_len:
        return text
    limit = max(12, max_len - 1)
    window = text[:limit]
    last_space = window.rfind(" ")
    if last_space >= limit // 2:
        cut = window[:last_space].rstrip(" ,;:-—·.")
        return (cut if cut else window[:last_space]) + "…"
    return window.rstrip() + "…"


def sanitize_dialog_title(content: str, fallback: str, max_len: int = 72) -> str:
    """Clean `<USER_REQUEST>`, convert `@[C:\\...\\file.ext]` into `📎 file.ext`, and truncate by word."""
    if not content or not isinstance(content, str):
        return fallback
    m = _USER_REQ_RE.search(content)
    snippet = m.group(1) if m else content

    # Extract @[path] attachments
    attachments: list[str] = []
    seen_att: set[str] = set()
    for att_match in _AT_FILE_RE.finditer(snippet):
        bname = _extract_basename(att_match.group(1))
        if bname and bname not in seen_att:
            seen_att.add(bname)
            attachments.append(bname)

    without_att = _AT_FILE_RE.sub(" ", snippet)
    clean_rem = " ".join(without_att.split()).strip()

    if attachments and clean_rem:
        shown = ", ".join(attachments[:2])
        if len(attachments) > 2:
            shown += f" (+{len(attachments) - 2})"
        combined = f"📎 {shown} — {clean_rem}"
    elif attachments:
        combined = f"📎 {', '.join(attachments[:3])}" + (
            f" (+{len(attachments) - 3})" if len(attachments) > 3 else ""
        )
    else:
        combined = clean_rem

    if not combined:
        return fallback
    return _truncate_on_word_boundary(combined, max_len=max_len)


def _extract_title(content: str, fallback: str) -> str:
    return sanitize_dialog_title(content, fallback)


def classify_dialog(parsed: dict[str, Any], conv_id: str) -> tuple[str, str, str]:
    """Classify parsed transcript into ('user' | 'subagent' | 'service', parent_id, clean_title)."""
    fallback = conv_id[:8]
    user_inputs = int(parsed.get("user_inputs") or 0)
    parent_id = str(parsed.get("parent_id") or "").strip()
    is_automation = bool(parsed.get("is_automation"))
    raw_title = str(parsed.get("title") or fallback)
    sub_snippet = str(parsed.get("subagent_snippet") or "").strip()

    if user_inputs == 0 and parent_id:
        sub_title = sanitize_dialog_title(sub_snippet, fallback) if sub_snippet else fallback
        return ("subagent", parent_id, sub_title)
    if is_automation or user_inputs == 0:
        srv_title = sanitize_dialog_title(sub_snippet or raw_title, fallback)
        return ("service", "", srv_title)
    return ("user", "", raw_title)


def _age_score(idle_days: float) -> float:
    if idle_days <= 1.0:
        return 0.0
    if idle_days <= 3.0:
        return ((idle_days - 1.0) / 2.0) * 35.0
    if idle_days <= 7.0:
        return 35.0 + ((idle_days - 3.0) / 4.0) * 30.0
    if idle_days <= 14.0:
        return 65.0 + ((idle_days - 7.0) / 7.0) * 35.0
    return 100.0


def _is_compaction(rec: dict[str, Any]) -> bool:
    """Strictly detect real Antigravity /compact (CHECKPOINT) records without text false positives."""
    rec_type = str(rec.get("type") or "").strip().upper()
    source = str(rec.get("source") or "").strip().upper()
    content = str(rec.get("content") or "")
    if rec_type == "CHECKPOINT" and (
        source == "SYSTEM" or content.lstrip().lower().startswith("# resuming from a compaction")
    ):
        return True
    if "COMPACT" in rec_type:
        return True
    meta = rec.get("metadata")
    if isinstance(meta, dict) and meta.get("compaction") is True:
        return True
    return False


def _classify_compact_health(compacts: int) -> str:
    if compacts >= 6:
        return "exhausted"
    if compacts >= 4:
        return "worn"
    return "ok"


_AGENT_TOOLS = ("invoke_subagent", "run_workflow", "swarm")


def _count_agent_calls(rec: dict[str, Any]) -> int:
    """Count sub-agent / workflow / swarm tool calls in a planner record (structure-only, no text matching)."""
    calls = rec.get("tool_calls")
    if not isinstance(calls, list):
        return 0
    n = 0
    for c in calls:
        if isinstance(c, dict) and str(c.get("name") or "") in _AGENT_TOOLS:
            n += 1
    return n


def compute_weight(total_bytes: int, compacts: int, agent_calls: int) -> tuple[int, str]:
    """Chat 'weight' (0-100): how much quota a single chat likely burned in total."""
    mb = max(0, int(total_bytes)) / 1_048_576.0
    score = mb * 30.0 + max(0, int(compacts)) * 2.0 + max(0, int(agent_calls)) * 1.0
    weight = max(0, min(100, round(score)))
    if weight >= 60:
        level = "huge"
    elif weight >= 25:
        level = "heavy"
    else:
        level = "light"
    return weight, level


def _classify_decay(decay_pct: int, compacts: int = 0) -> tuple[str, str, str, str]:
    if decay_pct <= 39:
        status, label = "fresh", "Свежий"
    elif decay_pct <= 69:
        status, label = "warm", "Нагружен"
    elif decay_pct <= 89:
        status, label = "stale", "Протухает"
    else:
        status, label = "rotten", "Критично"

    if compacts >= 6:
        if decay_pct >= 60 and status != "rotten":
            status, label = "rotten", "Критично"
        return (
            status,
            label,
            "rec_new_chat",
            f"Сжатий: {compacts} — очередной /compact уже почти не поможет (копится потеря деталей), лучше начать новый чат",
        )

    if compacts >= 4:
        if status == "fresh":
            return (
                status,
                label,
                "rec_fresh_worn",
                f"После сжатия свежий, но сжатий уже {compacts} — после 5–6 лучше начать новый чат",
            )
        if status == "warm":
            return (
                status,
                label,
                "rec_warm_worn",
                f"Контекст растёт (сжатий: {compacts}) — можно сжать ещё раз или скоро открыть новый чат",
            )
        if status == "stale":
            return (
                status,
                label,
                "rec_stale_worn",
                f"Пора /compact, но сжатий уже {compacts} — подумайте о новом чате",
            )
        return (
            status,
            label,
            "rec_rotten",
            "Высокое протухание — лучше начать новый чат (или срочно /compact)",
        )

    if status == "fresh":
        return status, label, "rec_fresh", "Контекст свежий — можно спокойно продолжать"
    if status == "warm":
        return status, label, "rec_warm", "Контекст растёт — планируйте /compact после этапа"
    if status == "stale":
        return status, label, "rec_stale", "Пора выполнить /compact в этом диалоге"
    return status, label, "rec_rotten", "Высокое протухание — выполните /compact или начните новый чат"


def _parse_transcript_cached(conv_id: str, transcript_path: Path) -> dict[str, Any]:
    """Parse transcript.jsonl with RAM caching keyed by (st_mtime_ns, st_size)."""
    cache_key = str(transcript_path)
    try:
        st = transcript_path.stat()
        sig = (int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        sig = None

    if sig is not None:
        with _TRANSCRIPT_CACHE_LOCK:
            cached = _TRANSCRIPT_CACHE.get(cache_key)
        if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
            return cached[2]

    title = conv_id[:8]
    title_found = False
    user_inputs = 0
    parent_id = ""
    subagent_snippet = ""
    is_automation = False

    total_steps = 0
    total_bytes = 0
    agent_calls = 0
    compacts = 0
    tail_steps = 0
    tail_bytes = 0
    tail_truncated = 0
    last_context_tokens = 0
    last_model = ""
    last_dt: datetime | None = None

    with transcript_path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue

            total_steps += 1
            total_bytes += len(raw_line.encode("utf-8", errors="replace"))
            agent_calls += _count_agent_calls(rec)
            rec_type = str(rec.get("type") or "")
            content = str(rec.get("content") or "")

            dt = _parse_iso_utc(rec.get("created_at"))
            if dt is not None and (last_dt is None or dt > last_dt):
                last_dt = dt

            if rec.get("model"):
                last_model = str(rec.get("model"))

            if rec_type == "USER_INPUT" and content.strip():
                user_inputs += 1
                m_req = _USER_REQ_RE.search(content)
                inner_req = m_req.group(1) if m_req else content
                if total_steps <= 2 and _AUTOMATION_PREFIX_RE.match(inner_req):
                    is_automation = True
                if not title_found:
                    extracted = sanitize_dialog_title(content, title)
                    if extracted != title:
                        title = extracted
                        title_found = True
            elif rec_type == "SYSTEM_MESSAGE" and user_inputs == 0 and content:
                if total_steps <= 2 and _AUTOMATION_PREFIX_RE.search(content):
                    is_automation = True
                if not parent_id:
                    m_sub = _SUBAGENT_MSG_RE.search(content)
                    if m_sub:
                        parent_id = m_sub.group(1).strip()
                        first_para = m_sub.group(2).strip().splitlines()[0] if m_sub.group(2).strip() else ""
                        subagent_snippet = first_para or m_sub.group(2).strip()[:240]
                    elif not subagent_snippet:
                        subagent_snippet = content.strip().splitlines()[0][:200]

            if _is_compaction(rec):
                compacts += 1
                tail_bytes = 0
                tail_steps = 0
                tail_truncated = 0
                last_context_tokens = max(0, int(rec.get("output_tokens") or 0))
                continue

            tail_steps += 1
            tail_bytes += len(raw_line.encode("utf-8", errors="replace"))
            trunc = rec.get("truncated_fields")
            if isinstance(trunc, list) and len(trunc) > 0:
                tail_truncated += 1

            if rec_type == "PLANNER_RESPONSE":
                in_tok = int(rec.get("input_tokens") or 0)
                cache_tok = int(rec.get("cache_read_tokens") or 0)
                tok_sum = in_tok + cache_tok
                if tok_sum > 0:
                    last_context_tokens = tok_sum

    if last_dt is None:
        try:
            mtime = transcript_path.stat().st_mtime
            last_dt = datetime.fromtimestamp(mtime, tz=timezone.utc)
        except OSError:
            last_dt = None

    parsed = {
        "title": title,
        "user_inputs": user_inputs,
        "parent_id": parent_id,
        "subagent_snippet": subagent_snippet,
        "is_automation": is_automation,
        "total_steps": total_steps,
        "total_bytes": total_bytes,
        "agent_calls": agent_calls,
        "compacts": compacts,
        "tail_steps": tail_steps,
        "tail_bytes": tail_bytes,
        "tail_truncated": tail_truncated,
        "last_context_tokens": last_context_tokens,
        "last_model": last_model,
        "last_dt": last_dt,
    }
    if sig is not None:
        with _TRANSCRIPT_CACHE_LOCK:
            _TRANSCRIPT_CACHE[cache_key] = (sig[0], sig[1], parsed)
    return parsed


def analyze_transcript(conv_id: str, transcript_path: Path, now_utc: datetime | None = None) -> dict[str, Any]:
    """Compute Context Decay (%) metrics and dialog classification for a single transcript.jsonl file."""
    now = now_utc or datetime.now(timezone.utc)
    parsed = _parse_transcript_cached(conv_id, transcript_path)
    dialog_kind, parent_id, clean_title = classify_dialog(parsed, conv_id)

    total_steps = parsed["total_steps"]
    compacts = parsed["compacts"]
    tail_steps = parsed["tail_steps"]
    tail_bytes = parsed["tail_bytes"]
    tail_truncated = parsed["tail_truncated"]
    last_context_tokens = parsed["last_context_tokens"]
    last_model = parsed["last_model"]
    last_dt = parsed["last_dt"] or now

    idle_days = max(0.0, (now - last_dt).total_seconds() / 86400.0)

    if last_context_tokens > 0:
        ctx_score = min(100.0, (last_context_tokens / 250_000.0) * 100.0)
    else:
        ctx_score = min(100.0, (tail_bytes / 250_000.0) * 100.0)

    steps_score = min(100.0, (tail_steps / 100.0) * 100.0)
    age_score = _age_score(idle_days)
    compacts_score = min(100.0, compacts * 18.0 + min(20.0, tail_truncated * 2.0))

    decay_pct = max(
        0,
        min(
            100,
            round(0.45 * ctx_score + 0.20 * steps_score + 0.15 * age_score + 0.20 * compacts_score),
        ),
    )
    compact_health = _classify_compact_health(compacts)
    total_bytes = int(parsed.get("total_bytes", 0))
    agent_calls = int(parsed.get("agent_calls", 0))
    weight, weight_level = compute_weight(total_bytes, compacts, agent_calls)
    status, status_label, recommendation_key, recommendation = _classify_decay(decay_pct, compacts)

    return {
        "id": conv_id,
        "short_id": conv_id[:8],
        "title": clean_title,
        "dialog_kind": dialog_kind,
        "parent_id": parent_id,
        "parent_short_id": parent_id[:8] if parent_id else "",
        "user_inputs": int(parsed.get("user_inputs") or 0),
        "archived": False,
        "archived_source": "",
        "manual_archived": False,
        "pinned": False,
        "starred": False,
        "decay_pct": decay_pct,
        "status": status,
        "status_label": status_label,
        "compact_health": compact_health,
        "recommendation_key": recommendation_key,
        "recommendation": recommendation,
        "tail_kb": round(tail_bytes / 1024.0, 1),
        "context_tokens": last_context_tokens,
        "steps": tail_steps,
        "total_steps": total_steps,
        "idle_days": round(idle_days, 1),
        "compacts": compacts,
        "tail_truncated": tail_truncated,
        "total_kb": round(total_bytes / 1024.0, 1),
        "_total_bytes": total_bytes,
        "agent_calls": agent_calls,
        "weight": weight,
        "weight_level": weight_level,
        "week_share_pct": 0,
        "model": last_model,
        "updated_at": last_dt.astimezone().strftime("%Y-%m-%d %H:%M"),
        "updated_ts": round(last_dt.timestamp(), 3),
        "_updated_ts": last_dt.timestamp(),
    }


def _apply_archive_and_ide_overlay(
    info: dict[str, Any],
    manual_archived: set[str],
    ide_snapshot: dict[str, dict[str, Any]],
) -> None:
    cid = info["id"]
    ide = ide_snapshot.get(cid) or {}
    if ide.get("parent_id") and not info.get("parent_id"):
        p_id = str(ide["parent_id"])
        info["parent_id"] = p_id
        info["parent_short_id"] = p_id[:8]
        if info["dialog_kind"] == "service":
            info["dialog_kind"] = "subagent"

    ide_title = str(ide.get("title") or "").strip()
    if ide_title and (ide.get("has_custom_title") or info["title"] == info["short_id"]):
        info["title"] = sanitize_dialog_title(ide_title, info["title"])

    is_manual = cid in manual_archived
    is_ide_arch = bool(ide.get("archived"))
    info["manual_archived"] = is_manual
    info["archived"] = is_manual or is_ide_arch
    info["archived_source"] = "manual" if is_manual else ("ide" if is_ide_arch else "")
    info["pinned"] = bool(ide.get("pinned"))
    info["starred"] = bool(ide.get("starred"))


def scan_dialogs(limit: int = 80, now_utc: datetime | None = None, sort_by: str = "decay") -> dict[str, Any]:
    """Scan local Antigravity transcripts and return active-user Context Decay KPIs + tagged items."""
    now = now_utc or datetime.now(timezone.utc)
    brain_dir = legacy.gemini_home() / "antigravity" / "brain"
    prefs = state_prefs.load_prefs()
    manual_archived = set(prefs.get("archived_dialog_ids") or [])
    with _IDE_META_LOCK:
        ide_snapshot = dict(_IDE_DIALOG_META)

    counts = {"fresh": 0, "warm": 0, "stale": 0, "rotten": 0}
    items: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    if brain_dir.is_dir() and not brain_dir.is_symlink():
        for entry in brain_dir.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            tpath = entry / ".system_generated" / "logs" / "transcript.jsonl"
            if not tpath.is_file():
                continue
            seen_keys.add(str(tpath))
            try:
                info = analyze_transcript(entry.name, tpath, now_utc=now)
                _apply_archive_and_ide_overlay(info, manual_archived, ide_snapshot)
                items.append(info)
            except OSError:
                continue

        with _TRANSCRIPT_CACHE_LOCK:
            stale_keys = [k for k in _TRANSCRIPT_CACHE if k not in seen_keys]
            for k in stale_keys:
                _TRANSCRIPT_CACHE.pop(k, None)

    active_user_items = [x for x in items if x["dialog_kind"] == "user" and not x["archived"]]
    archived_items = [x for x in items if x["archived"]]
    service_items = [x for x in items if x["dialog_kind"] != "user" and not x["archived"]]

    for x in active_user_items:
        counts[x["status"]] += 1

    week_cutoff = now.timestamp() - 7 * 86400
    week_all = [x for x in items if x["_updated_ts"] >= week_cutoff]
    week_total_all = sum(x["_total_bytes"] for x in week_all)
    if week_total_all > 0:
        for x in week_all:
            x["week_share_pct"] = round(100.0 * x["_total_bytes"] / week_total_all)

    week_active = [x for x in active_user_items if x["_updated_ts"] >= week_cutoff]
    week_active_bytes = sum(x["_total_bytes"] for x in week_active)

    def _sort_key(x: dict[str, Any]) -> tuple[Any, ...]:
        if sort_by == "recent":
            return (x["_updated_ts"], x["decay_pct"])
        return (x["decay_pct"], x["_updated_ts"])

    active_user_items.sort(key=_sort_key, reverse=True)
    archived_items.sort(key=_sort_key, reverse=True)
    service_items.sort(key=_sort_key, reverse=True)

    # Always prioritize active user dialogs first so subagents/archive never crowd them out of `limit`
    lim = max(1, min(200, int(limit)))
    combined = active_user_items + archived_items + service_items
    selected = combined[:lim]
    selected.sort(key=_sort_key, reverse=True)

    trimmed: list[dict[str, Any]] = []
    for it in selected:
        clean = dict(it)
        clean.pop("_updated_ts", None)
        clean.pop("_total_bytes", None)
        trimmed.append(clean)

    max_decay = max((x["decay_pct"] for x in active_user_items), default=0)
    return {
        "scanned_at": now.astimezone().strftime("%Y-%m-%d %H:%M:%S"),
        "total": len(active_user_items),
        "all_total": len(items),
        "hidden_counts": {
            "archived": len(archived_items),
            "service": len(service_items),
        },
        "ide_synced": bool(ide_snapshot),
        "counts": counts,
        "max_decay": max_decay,
        "week_total_kb": round(week_active_bytes / 1024.0, 1),
        "week_chats": len(week_active),
        "items": trimmed,
    }
