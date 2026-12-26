"""Core engine for model-escalation-advisor (pure Python 3.12 stdlib).

Pipeline when active model is lightweight:
  1. Fast deterministic multi-signal heuristic (<1 ms, 0 tokens):
       - obviously simple -> 'ok' (no network call)
       - high-confidence complex -> 'escalate' immediately (no network call)
       - borderline technical -> 'ambiguous'
  2. Sub-LLM refinement (Groq -> OpenRouter failover) ONLY on 'ambiguous':
       - strict timeout budget (default 2.5s)
       - SHA-256 hash-only bounded TTL+LRU cache in OS temp dir (zero raw prompt text stored)
       - fail-open on timeout / missing keys / HTTP errors
  3. Target model recommendation:
       - MODERATE -> Gemini Carbon (Medium)
       - HIGH     -> Gemini Neon (Medium)
       - CRITICAL -> Gemini Neon (High)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

DEFAULT_STATE: dict[str, Any] = {
    "enabled": True,
    "sub_llm_enabled": True,
    "pause_before_run": False,
    "timeout_seconds": 2.5,
    "cache_ttl_seconds": 86400,
    "groq_model": "openai/gpt-oss-20b",
    "openrouter_model": "openrouter/free",
    "local_llm_fallback": True,
    "local_llm_url": "http://127.0.0.1:8080",
    "local_llm_model": "qwen3.6-35b-a3b-ud-q3_k_m",
}

MODEL_ID_RE = re.compile(r"^[A-Za-z0-9._:/\-]{1,100}$")
LOCAL_URL_RE = re.compile(r"^http://(127\.0\.0\.1|localhost):\d{2,5}/?$")
MAX_CACHE_ENTRIES = 64

ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}

RECOMMENDED_MODELS = {
    "MODERATE": "Gemini Carbon (Medium)",
    "HIGH": "Gemini Neon (Medium)",
    "CRITICAL": "Gemini Neon (High)",
}

ACK_RE = re.compile(
    r"^\s*(!go\b|как\s+есть|продолж\w*|оставь\w*|оставля\w*|не\s+переключа\w*|continue|keep\s+(it|as\s+is)|as\s+is|go\s+on|proceed)",
    re.IGNORECASE | re.UNICODE,
)

_FLAGS = re.IGNORECASE | re.UNICODE

CRITICAL_RE = re.compile(
    r"(\b(kernel|bootloader|grub|initramfs|uefi|bcdedit|diskpart|fdisk|mkfs|raid|zfs|system32|"
    r"production|prod\s+server|live\s+db|domain\s+controller|drop\s+database|drop\s+table|truncate\s+table|"
    r"rm\s+-rf|reset\s+--hard|iptables|nftables)\b|"
    r"перекомпил\w*\s+ядр|загрузчик\w*|форматир\w*\s+диск|продакшн|прод[\s\-]*сервер|боево\w*\s+(сервер|бд)|"
    r"удалить\s+все\s+файлы|очистить\s+бд|правк\w*\s+реестр)",
    _FLAGS,
)

ARCH_RE = re.compile(
    r"(\b(architect\w*|system\s+design|microservic\w*|distributed|consensus|raft|paxos|event\s+sourcing|"
    r"cqrs|schema\s+design|migration|multi[\s\-]?(tenant|agent|module|plugin)|refactor\w*\s+\w+\s+across|"
    r"end[\s\-]to[\s\-]end|from\s+scratch)\b|"
    r"архитектур\w*|спроектир\w*|микросервис\w*|распредел[её]н\w*|миграц\w*|схем\w*\s+бд|"
    r"рефактор\w*|декомпозиц\w*|взаимосвязан\w*|с\s+нуля\s+(систему|проект|плагин|сервис))",
    _FLAGS,
)

HARD_DEBUG_SEC_RE = re.compile(
    r"(\b(race\s+condition|deadlock|livelock|memory\s+leak|segfault|use[\s\-]after[\s\-]free|"
    r"security\s+audit|vulnerability|penetration|cryptograph\w*|oauth2?|jwt|csrf|ssrf|sql\s+injection|"
    r"toctou|bottleneck|lock[\s\-]free|async\s+concurrency)\b|"
    r"гонк\w*\s+(потоков|данных)|взаимоблокировк\w*|дедлок\w*|утечк\w*\s+памят|"
    r"аудит\w*\s+безопасност|уязвимост\w*|криптограф\w*|многопоточ\w*|узк\w*\s+мест\w*)",
    _FLAGS,
)

TECH_TOKEN_RE = re.compile(
    r"(\b(api|sql|sqlite|postgres|redis|docker|k8s|kubernetes|python|typescript|javascript|rust|golang|"
    r"hook|plugin|manifest|sha256|cache|thread|process|socket|http|oauth|git|branch|unittest|pytest|"
    r"react|nextjs|prisma|graphql|grpc|proto|ast|compiler|parser)\b|"
    r"плагин\w*|хук\w*|манифест\w*|сервер\w*|кэш\w*|кеш\w*|транзакц\w*|тест\w*|ветк\w*|репозитори\w*|парсер\w*|модул\w*)",
    _FLAGS,
)

CHITCHAT_RE = re.compile(
    r"^\s*(привет|здравствуй|хай|спасибо|ок|окей|понял|ясно|hi|hello|hey|thanks|ok|okay|got\s+it)[\s!.,?]*$",
    _FLAGS,
)


def gemini_home() -> Path:
    override = os.environ.get("AG_GEMINI_HOME", "").strip()
    return Path(override) if override else (Path.home() / ".gemini")


def state_path(home: Path | None = None) -> Path:
    return (home or gemini_home()) / "model-escalation-advisor" / "state.json"


def cache_path() -> Path:
    override = os.environ.get("AG_ESCALATION_CACHE_PATH", "").strip()
    if override:
        return Path(override)
    return Path(tempfile.gettempdir()) / "ag_model_escalation_cache.json"


def normalize_state(raw: dict[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_STATE)
    if not isinstance(raw, dict):
        return out
    for bkey in ("enabled", "sub_llm_enabled", "pause_before_run", "local_llm_fallback"):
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
    for mkey in ("groq_model", "openrouter_model", "local_llm_model"):
        val = raw.get(mkey)
        if isinstance(val, str) and MODEL_ID_RE.match(val.strip()):
            out[mkey] = val.strip()
    lurl = raw.get("local_llm_url")
    if isinstance(lurl, str) and LOCAL_URL_RE.match(lurl.strip()):
        out["local_llm_url"] = lurl.strip().rstrip("/")
    return out


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".mea_", suffix=".tmp", dir=str(path.parent))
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


def load_state(home: Path | None = None) -> dict[str, Any]:
    sp = state_path(home)
    try:
        if sp.is_file():
            return normalize_state(json.loads(sp.read_text(encoding="utf-8")))
    except Exception:
        pass
    return dict(DEFAULT_STATE)


def save_state(patch: dict[str, Any], home: Path | None = None) -> dict[str, Any]:
    cur = load_state(home)
    cur.update(patch or {})
    clean = normalize_state(cur)
    _atomic_write_json(state_path(home), clean)
    return clean


def is_ack(text: str) -> bool:
    clean = (text or "").strip()
    return bool(clean) and len(clean) <= 80 and bool(ACK_RE.search(clean))


# ---------------------------------------------------------------------------
# Active Model Parsing
# ---------------------------------------------------------------------------
def parse_active_model(model_name: str) -> dict[str, Any]:
    """Classify active model capability:
      1 = ultra-light (Hydrogen, Flash-Lite, Lite, Haiku, Nano, Mini)
      2 = light/low-effort mid (Carbon Low, Flash Low, Sonnet Low, or unknown Low)
      3 = mid-standard (Carbon Medium, Flash, Sonnet Medium)
      4 = heavy (Carbon High, Neon, Opus, Pro, Ultra, Orchestrator)
    """
    raw = (model_name or "").strip()
    low = raw.lower()
    tokens = set(re.split(r"[^a-z0-9]+", low))

    effort = 2  # default medium
    if tokens & {"extra", "xhigh", "max", "maximum"}:
        effort = 4
    elif "high" in tokens:
        effort = 3
    elif tokens & {"low", "minimal"}:
        effort = 1
    elif tokens & {"medium", "mid"}:
        effort = 2

    if "orchestrator" in low or any(k in low for k in ("neon", "argon", "opus", "ultra")) or "pro" in tokens:
        cap = 4
    elif any(k in low for k in ("hydrogen", "lite", "haiku", "nano")) or "mini" in tokens:
        cap = 1
    elif any(k in low for k in ("carbon", "flash", "sonnet")):
        if effort >= 3:
            cap = 4
        elif effort == 1:
            cap = 2
        else:
            cap = 3
    else:
        cap = 2 if effort == 1 else 4  # unknown/auto: do not false-alarm unless explicitly low effort

    return {
        "label": raw or "auto",
        "capability": cap,
        "effort": effort,
        "is_lightweight": cap in (1, 2),
        "is_mid": cap == 3,
    }


# ---------------------------------------------------------------------------
# Stage 1: Fast Local Heuristic (<1 ms, 0 tokens)
# ---------------------------------------------------------------------------
def heuristic_evaluate(prompt: str, model_info: dict[str, Any]) -> dict[str, Any]:
    """Return {'verdict': 'ok'|'escalate'|'ambiguous', 'score': int, 'complexity': str, 'rec_model': str, 'reason': str}."""
    clean = (prompt or "").strip()
    cap = int(model_info.get("capability", 4))
    if not clean or cap >= 4 or is_ack(clean) or CHITCHAT_RE.match(clean):
        return {"verdict": "ok", "score": 0, "complexity": "LOW", "rec_model": "", "reason": ""}

    score = 0
    reasons: list[str] = []

    has_crit = bool(CRITICAL_RE.search(clean))
    has_arch = bool(ARCH_RE.search(clean))
    has_debug_sec = bool(HARD_DEBUG_SEC_RE.search(clean))

    if has_crit:
        score += 6
        reasons.append("критическая инфраструктура/риск потери данных")
    if has_arch:
        score += 3
        reasons.append("архитектура/проектирование/рефакторинг")
    if has_debug_sec:
        score += 3
        reasons.append("сложная отладка/многопоточность/безопасность")

    lines = [ln for ln in clean.splitlines() if ln.strip()]
    bullets = sum(1 for ln in lines if re.match(r"^\s*([-*•]|\d+[.)]|#+\s)", ln))
    if bullets >= 5:
        score += 3
        reasons.append(f"многошаговое ТЗ ({bullets} пунктов)")
    elif bullets >= 3:
        score += 2
        reasons.append(f"структурированное ТЗ ({bullets} пункта)")

    tech_hits = {m.group(0).lower() for m in TECH_TOKEN_RE.finditer(clean)}
    if len(tech_hits) >= 6:
        score += 2
        reasons.append("много связанных подсистем")
    elif len(tech_hits) >= 3:
        score += 1

    if "```" in clean or "Traceback (most recent call last)" in clean:
        score += 1
        reasons.append("код/стектрейс")

    if len(clean) >= 750 and len(tech_hits) >= 3:
        score += 1

    # Mid-standard model (e.g. Carbon Medium): only escalate on CRITICAL tasks
    if cap == 3:
        if has_crit:
            return {
                "verdict": "escalate",
                "score": score,
                "complexity": "CRITICAL",
                "rec_model": RECOMMENDED_MODELS["CRITICAL"],
                "reason": "; ".join(reasons[:2]),
            }
        return {"verdict": "ok", "score": score, "complexity": "LOW", "rec_model": "", "reason": ""}

    # Lightweight model (cap 1 or 2):
    if has_crit:
        return {
            "verdict": "escalate",
            "score": score,
            "complexity": "CRITICAL",
            "rec_model": RECOMMENDED_MODELS["CRITICAL"],
            "reason": "; ".join(reasons[:2]),
        }

    # High-confidence complex without needing external LLM
    if score >= 5 or (has_arch and has_debug_sec) or (has_arch and bullets >= 3):
        comp = "HIGH"
        return {
            "verdict": "escalate",
            "score": score,
            "complexity": comp,
            "rec_model": RECOMMENDED_MODELS[comp],
            "reason": "; ".join(reasons[:2]) or "высокая архитектурная сложность",
        }

    # Clearly simple / short single-purpose query
    if score <= 1 and (len(clean) < 160 or len(tech_hits) <= 2):
        return {"verdict": "ok", "score": score, "complexity": "LOW", "rec_model": "", "reason": ""}

    # Borderline zone -> consult cached Groq/OpenRouter sub-LLM!
    fallback_comp = "HIGH" if score >= 4 else "MODERATE"
    return {
        "verdict": "ambiguous",
        "score": score,
        "complexity": fallback_comp,
        "rec_model": RECOMMENDED_MODELS[fallback_comp],
        "reason": "; ".join(reasons[:2]) or "нетривиальная техническая задача",
    }


# ---------------------------------------------------------------------------
# Stage 2: Privacy-Safe Hash Cache + Timeout-Bounded Groq / OpenRouter Sub-LLM
# ---------------------------------------------------------------------------
def _cache_key(prompt: str, capability: int) -> str:
    norm = re.sub(r"\s+", " ", (prompt or "").strip().lower())[:800]
    return hashlib.sha256(f"v1|cap={capability}|{norm}".encode("utf-8")).hexdigest()


def read_cache_entry(key: str, ttl_seconds: int) -> dict[str, Any] | None:
    cp = cache_path()
    if not cp.is_file():
        return None
    try:
        raw = json.loads(cp.read_text(encoding="utf-8"))
        entries = raw.get("entries") if isinstance(raw, dict) else None
        if not isinstance(entries, dict):
            return None
        item = entries.get(key)
        if not isinstance(item, dict):
            return None
        ts = float(item.get("ts") or 0.0)
        if (time.time() - ts) > ttl_seconds:
            return None
        return item
    except Exception:
        return None


def write_cache_entry(key: str, value: dict[str, Any]) -> None:
    cp = cache_path()
    entries: dict[str, Any] = {}
    if cp.is_file():
        try:
            raw = json.loads(cp.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and isinstance(raw.get("entries"), dict):
                entries = dict(raw["entries"])
        except Exception:
            entries = {}

    entries[key] = {
        "ts": round(time.time(), 2),
        "escalate": bool(value.get("escalate")),
        "complexity": str(value.get("complexity") or "MODERATE"),
        "rec_model": str(value.get("rec_model") or ""),
        "reason": str(value.get("reason") or "")[:120],
        "provider": str(value.get("provider") or ""),
    }

    if len(entries) > MAX_CACHE_ENTRIES:
        sorted_items = sorted(
            entries.items(),
            key=lambda kv: float(kv[1].get("ts") or 0.0) if isinstance(kv[1], dict) else 0.0,
            reverse=True,
        )
        entries = dict(sorted_items[:MAX_CACHE_ENTRIES])

    try:
        _atomic_write_json(cp, {"version": 1, "entries": entries})
    except Exception:
        pass


def get_cache_stats() -> dict[str, Any]:
    cp = cache_path()
    if not cp.is_file():
        return {"path": str(cp), "entries": 0}
    try:
        raw = json.loads(cp.read_text(encoding="utf-8"))
        entries = raw.get("entries") if isinstance(raw, dict) else {}
        return {"path": str(cp), "entries": len(entries) if isinstance(entries, dict) else 0}
    except Exception:
        return {"path": str(cp), "entries": 0}


def clear_cache() -> dict[str, Any]:
    cp = cache_path()
    removed = False
    if cp.is_file():
        try:
            cp.unlink()
            removed = True
        except OSError:
            pass
    return {"ok": True, "cleared": removed, "path": str(cp)}


def load_api_keys(home: Path | None = None) -> dict[str, str]:
    base = home or gemini_home()
    keys = {
        "groq": os.environ.get("GROQ_API_KEY", "").strip(),
        "openrouter": os.environ.get("OPENROUTER_API_KEY", "").strip(),
    }
    sec = base / "secrets" / "second_opinion_keys.json"
    if sec.is_file():
        try:
            raw = json.loads(sec.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for prov in ("groq", "openrouter"):
                    if not keys[prov] and isinstance(raw.get(prov), str):
                        keys[prov] = raw[prov].strip()
        except Exception:
            pass
    return keys


SUB_LLM_SYSTEM = (
    "You evaluate if a user coding prompt is too complex for a lightweight fast LLM. "
    "Do NOT answer the prompt. Reply ONLY JSON: "
    '{"escalate":true|false,"complexity":"LOW|MODERATE|HIGH|CRITICAL","reason":"<=10 words in Russian"}. '
    "LOW=typo/simple snippet/single command (escalate:false). "
    "MODERATE=multi-file logic/tricky bug (escalate:true -> Carbon Medium). "
    "HIGH=architecture/concurrency/security/complex refactor (escalate:true -> Neon Medium). "
    "CRITICAL=prod/kernel/destructive DB or OS (escalate:true -> Neon High)."
)


def _parse_sub_llm_json(raw_text: str) -> dict[str, Any] | None:
    if not raw_text:
        return None
    m = re.search(r"\{.*\}", raw_text, flags=re.DOTALL)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
    except Exception:
        return None
    if not isinstance(parsed, dict) or "escalate" not in parsed:
        return None
    comp = str(parsed.get("complexity") or "MODERATE").strip().upper()
    if comp not in ("LOW", "MODERATE", "HIGH", "CRITICAL"):
        comp = "MODERATE" if parsed.get("escalate") else "LOW"
    esc = bool(parsed.get("escalate")) and comp != "LOW"
    rec = RECOMMENDED_MODELS.get(comp, RECOMMENDED_MODELS["MODERATE"]) if esc else ""
    return {
        "escalate": esc,
        "complexity": comp,
        "rec_model": rec,
        "reason": str(parsed.get("reason") or "").strip()[:120],
    }


def _probe_local_llm(base_url: str, timeout: float = 0.35) -> bool:
    """Fast loopback health check: returns True only if local PolyStrata/OpenAI server is up and loaded."""
    import urllib.request

    url = f"{base_url.rstrip('/')}/health"
    req = urllib.request.Request(url, headers={"User-Agent": "AntigravityEscalationAdvisor/1.0"}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return False
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                data = json.loads(raw)
                if isinstance(data, dict) and data.get("loaded") is False:
                    return False
            except Exception:
                pass
            return True
    except Exception:
        return False


def _query_provider(provider: str, api_key: str, model: str, prompt: str, timeout: float) -> dict[str, Any] | None:
    import urllib.request

    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": SUB_LLM_SYSTEM},
            {"role": "user", "content": prompt[:750]},
        ],
        "temperature": 0,
        "max_tokens": 220 if provider == "openrouter" else 160,
    }
    if provider == "groq":
        body["response_format"] = {"type": "json_object"}
    elif provider == "local":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {
        "Authorization": f"Bearer {'polystrata-local' if provider == 'local' else api_key}",
        "Content-Type": "application/json",
        "User-Agent": "AntigravityEscalationAdvisor/1.0",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "http://127.0.0.1:47821"
        headers["X-Title"] = "Antigravity Model Escalation Advisor"

    endpoint = f"{api_key.rstrip('/')}/v1/chat/completions" if provider == "local" else ENDPOINTS[provider]
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    content = (((payload.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    return _parse_sub_llm_json(content)


def sub_llm_evaluate(
    prompt: str,
    capability: int,
    state: dict[str, Any],
    *,
    home: Path | None = None,
    provider_caller=_query_provider,
    local_probe=_probe_local_llm,
) -> dict[str, Any] | None:
    """Check hash cache first; on miss call Groq/OpenRouter, then optional running local LLM fallback."""
    ttl = int(state.get("cache_ttl_seconds") or 86400)
    ckey = _cache_key(prompt, capability)
    cached = read_cache_entry(ckey, ttl)
    if cached is not None:
        return {**cached, "cached": True}

    keys = load_api_keys(home)
    budget = float(state.get("timeout_seconds") or 2.5)
    started = time.monotonic()
    order = [
        ("groq", str(state.get("groq_model") or "openai/gpt-oss-20b")),
        ("openrouter", str(state.get("openrouter_model") or "openrouter/free")),
    ]
    for prov, model in order:
        api_key = keys.get(prov) or ""
        if not api_key:
            continue
        rem = budget - (time.monotonic() - started)
        if rem < 0.6:
            break
        try:
            res = provider_caller(prov, api_key, model, prompt, rem)
        except Exception:
            res = None
        if res is not None:
            res["provider"] = prov
            write_cache_entry(ckey, res)
            return {**res, "cached": False}

    if state.get("local_llm_fallback", True):
        local_url = str(state.get("local_llm_url") or "http://127.0.0.1:8080").strip().rstrip("/")
        local_model = str(state.get("local_llm_model") or "qwen3.6-35b-a3b-ud-q3_k_m").strip()
        rem = budget - (time.monotonic() - started)
        if rem >= 0.6 and local_probe(local_url, min(0.35, rem * 0.3)):
            rem = budget - (time.monotonic() - started)
            if rem >= 0.5:
                try:
                    res = provider_caller("local", local_url, local_model, prompt, rem)
                except Exception:
                    res = None
                if res is not None:
                    res["provider"] = "local"
                    write_cache_entry(ckey, res)
                    return {**res, "cached": False}
    return None


# ---------------------------------------------------------------------------
# Combined Decision Function
# ---------------------------------------------------------------------------
def advise(
    prompt: str,
    model_name: str,
    state: dict[str, Any] | None = None,
    *,
    home: Path | None = None,
    provider_caller=_query_provider,
) -> dict[str, Any]:
    """Run full 2-stage assessment and return escalation recommendation dict."""
    cfg = normalize_state(state or load_state(home))
    if not cfg.get("enabled", True):
        return {"escalate": False, "source": "disabled"}

    minfo = parse_active_model(model_name)
    hres = heuristic_evaluate(prompt, minfo)
    if hres["verdict"] == "ok":
        return {"escalate": False, "source": "heuristic", "model": minfo["label"]}
    if hres["verdict"] == "escalate":
        return {
            "escalate": True,
            "source": "heuristic",
            "cached": False,
            "model": minfo["label"],
            "complexity": hres["complexity"],
            "rec_model": hres["rec_model"],
            "reason": hres["reason"],
        }

    # Ambiguous -> consult cached Sub-LLM if enabled
    if cfg.get("sub_llm_enabled", True):
        l2 = sub_llm_evaluate(
            prompt,
            minfo["capability"],
            cfg,
            home=home,
            provider_caller=provider_caller,
        )
        if l2 is not None:
            if not l2.get("escalate"):
                return {
                    "escalate": False,
                    "source": f"sub-llm:{l2.get('provider') or 'cache'}",
                    "cached": bool(l2.get("cached")),
                    "model": minfo["label"],
                }
            comp = str(l2.get("complexity") or hres["complexity"])
            rec = str(l2.get("rec_model") or RECOMMENDED_MODELS.get(comp, hres["rec_model"]))
            # Never recommend Carbon Medium if user is already on Carbon (cap 2 -> Carbon Medium is an upgrade from Low!)
            return {
                "escalate": True,
                "source": f"sub-llm:{l2.get('provider') or 'cache'}" + (" (cache)" if l2.get("cached") else ""),
                "cached": bool(l2.get("cached")),
                "model": minfo["label"],
                "complexity": comp,
                "rec_model": rec,
                "reason": str(l2.get("reason") or hres["reason"]),
            }

    # Fail-open fallback when sub-LLM is disabled or unreachable: only escalate high borderline scores (>=4)
    if hres["score"] >= 4:
        return {
            "escalate": True,
            "source": "heuristic-fallback",
            "cached": False,
            "model": minfo["label"],
            "complexity": hres["complexity"],
            "rec_model": hres["rec_model"],
            "reason": hres["reason"],
        }
    return {"escalate": False, "source": "heuristic-fallback", "model": minfo["label"]}
