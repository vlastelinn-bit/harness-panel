"""Pre-Flight filter for Smart Router (pure functions, no disk writes).

Level 1 (0 tokens): regex + structural heuristics -> tier, recommended model/effort, needed plugins.
Level 2 (optional, ~100 free tokens): Groq / OpenRouter JSON classifier with a hard time budget.

Also: parses the active model name (e.g. "claude-opus-5-5-medium", "gemini-4-neon-high"),
detects enabled heavy plugins (read-only from ~/.gemini/config/config.json) and decides
overkill / underkill mismatches for the guardrail.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

TIERS = ("TRIVIAL", "STANDARD", "DEEP", "CRITICAL")
TIER_RANK = {t: i for i, t in enumerate(TIERS)}

# ---------------------------------------------------------------------------
# Level 1 patterns
# ---------------------------------------------------------------------------
CRITICAL_PATTERNS = [
    # Kernel / OS / Bootloader / Disk partitions / System32
    r"\b(kernel|bootloader|grub|initramfs|uefi|bios|bcdedit|diskpart|fdisk|parted|mkfs|lvm|raid|zfs|system32|syswow64|winload)\b",
    r"(перекомпил\w*\s+ядр|компил\w*\s+ядр|ядро\s+(линукс|linux|виндовс|windows|ос)|загрузчик\w*|раздел\w*\s+диск|форматир\w*\s+диск|переразмет\w*)",
    # Production servers / enterprise / live data / remote SSH
    r"\b(production|prod\s+server|live\s+server|live\s+db|live\s+database|active\s+directory|domain\s+controller)\b",
    r"(продакшн|прод[\s\-]*сервер|боево\w*\s+сервер|боево\w*\s+бд|все\s+данные|критически\s+важн|подключ\w*\s+к\s+сервер|удаленн\w*\s+сервер|удалённ\w*\s+сервер|сервер\w*\s+на\s+котором)",
    r"\b(ssh|scp|sftp|iptables|nftables|ufw|firewall|firewalld)\b",
    # Destructive DB / Registry / Security / Mass delete
    r"\b(drop\s+database|drop\s+table|truncate\s+table|rm\s+-rf|format\s+[a-z]:|force\s+push|reset\s+--hard|hklm)\b",
    r"(удалить\s+все\s+файлы|очистить\s+бд|сброс\w*\s+бд|правк\w*\s+реестр|ветк\w*\s+реестр|шифрован\w*\s+диск|bitlocker)",
]

DEEP_PATTERNS = [
    r"\b(architect\w*|refactor\w*|microservic\w*|distributed|concurren\w*|deadlock|race\s+condition|memory\s+leak|security\s+audit|penetration|oauth|jwt|cryptograph\w*|kubernetes|k8s|terraform|ci/cd|pipeline|migration|schema\s+design|benchmark|optimiz\w*|algorithm\w*|system\s+design)\b",
    r"(архитектур\w*|спроектир\w*|рефактор\w*|микросервис\w*|многопоточ\w*|утечк\w*\s+памят|безопасност\w*|аудит\w*|пайплайн\w*|миграц\w*\s+бд|схем\w*\s+бд|оптимиз\w*\s+производительн|сложн\w*\s+баг|глубок\w*\s+анализ|с\s+нуля\s+проект)",
]

TRIVIAL_PATTERNS = [
    r"(рецепт\w*|блин\w*|приготов\w*|как\s+сварить|как\s+пожарить|погод\w*|анекдот\w*|шутк\w*|поздрав\w*|стих\w*|переведи\b|как\s+переводится|как\s+сказать\s+по|сколько\s+будет|кто\s+такой|что\s+означает\s+слово|синоним\w*)",
    r"^\s*(привет|здравствуй|хай|ку|добр(ый|ое|ого)\s+(день|утро|вечер)|спасибо|благодарю|ок|окей|понял|ясно|класс|супер|отлично|hi|hello|hey|thanks|thank\s+you|ok|okay|got\s+it)[\s!.,?]*$",
    r"\b(recipe|pancake|translate|synonym|weather|joke|poem|how\s+much\s+is)\b",
]

TECH_HINTS = [
    r"\b(code|bug|error|fix|script|file|folder|git|github|npm|pip|python|node|js|ts|sql|api|http|docker|linux|windows|powershell|bash|cmd|mcp|plugin|hook|json|yaml|css|html|react|next|vue|rust|go|c\+\+|java|test|build|deploy|server|db|database|cli|terminal)\b",
    r"(код|баг|ошибк|скрипт|файл|папк|гит|гитхаб|питон|нод|бд|баз[ауы]\s+данн|сервер|плагин|хук|терминал|установ|настро|собери|запусти|проверь|отлад|компил|депло|апи|сайт|бота?|парсер|бэкап|бекап)",
    r"[`{}\[\];<>]|://|\\[a-zA-Z0-9_]",
]

# Which optional heavy plugins a request actually needs.
NEED_PATTERNS: dict[str, str] = {
    "browser": r"(браузер\w*|chrome|devtools|lighthouse|\blcp\b|core\s+web\s+vitals|вкладк\w*|localhost:\d+|веб[\s\-]?страниц\w*|console\s+errors?|network\s+tab|cookie\w*|куки)",
    "desktop": r"(рабоч\w*\s+стол\w*|кликни|нажми\s+на\s+кнопк|скриншот\s+экран|desktop\s+app|ui\s+automation|окн[оа]\s+приложени|мышк\w*|windows-?mcp|автоматизир\w*\s+(окн|приложен))",
    "superpowers": r"(brainstorm\w*|\btdd\b|test[\s\-]driven|subagent[\s\-]driven|план\s+реализации|implementation\s+plan|git\s+worktree|code\s+review\s+workflow|мозгов\w*\s+штурм)",
    "docs": r"(документаци\w*\s+(по|к|библиотек)|api\s+reference|context7|\b(next\.?js|prisma|supabase|tailwind|fastapi|django|langchain)\b)",
    "codegraph": r"(graphify|кодов\w*\s+баз\w*|по\s+всему\s+репозитори|codebase|call\s*graph|кто\s+вызывает|impact\s+analysis)",
    "docconv": r"(\.(pdf|docx?|xlsx?|pptx?)\b|\b(pdf|docx|xlsx|pptx|excel|powerpoint)\b|ворд|эксел\w*|презентаци\w*)",
    "heavyout": r"(traceback|stack\s*trace|\bpytest\b|npm\s+(test|run\s+build)|\bcargo\s+(test|build)\b|build\s+log|длинн\w*\s+лог|лог\w*\s+(сборк|тест)|вывод\s+команд)",
}

NEED_TO_PLUGIN = {
    "browser": "chrome-devtools-plugin",
    "desktop": "windows-desktop",
    "superpowers": "superpowers",
    "docs": "context7",
    "codegraph": "graphify",
    "docconv": "markitdown",
    "heavyout": "context-mode",
}

HEAVY_PLUGINS = ("ponytail", "superpowers", "chrome-devtools-plugin", "windows-desktop", "graphify", "context7", "context-mode", "markitdown")

PLUGIN_PROFILES: dict[str, tuple[str, ...]] = {
    "economy": ("ponytail",),
    "standard": ("ponytail", "context7", "graphify", "context-mode", "markitdown"),
    "ui": ("ponytail", "chrome-devtools-plugin", "windows-desktop", "context7", "context-mode"),
    "marathon": ("superpowers", "chrome-devtools-plugin", "windows-desktop", "graphify", "context7", "context-mode", "markitdown"),
}

REC_BY_TIER = {
    "TRIVIAL": ("Hydrogen", "Low"),
    "STANDARD": ("Carbon", "Low"),
    "DEEP": ("Neon", "Medium"),
    "CRITICAL": ("Neon", "High"),
}

MODELS_OK = ("Hydrogen", "Carbon", "Neon", "Orchestrator")
EFFORTS_OK = ("Low", "Medium", "High", "Extra")

ACK_RE = re.compile(
    r"^\s*(!go\b|как\s+есть|продолж\w*|оставь\w*|оставля\w*|не\s+переключа\w*|continue|keep\s+(it|as\s+is)|as\s+is|go\s+on|proceed)",
    re.IGNORECASE | re.UNICODE,
)

_FLAGS = re.IGNORECASE | re.UNICODE


def _matches_any(text: str, patterns: list[str]) -> bool:
    return any(re.search(p, text, flags=_FLAGS) for p in patterns)


def _tech_hit_count(text: str) -> int:
    hits: set[str] = set()
    for p in TECH_HINTS[:2]:
        for m in re.finditer(p, text, flags=_FLAGS):
            hits.add(m.group(0).lower())
    return len(hits)


def _structure_signals(text: str) -> int:
    """Signals that a long prompt is a real multi-step engineering spec (not just verbose)."""
    score = 0
    lines = [ln for ln in text.splitlines() if ln.strip()]
    bullets = sum(1 for ln in lines if re.match(r"^\s*([-*•]|\d+[.)]|#+\s)", ln))
    if bullets >= 3:
        score += 1
    if "```" in text or re.search(r"Traceback \(most recent call last\)|^\s+at\s+\S+\(", text, flags=re.MULTILINE):
        score += 1
    if _tech_hit_count(text) >= 4:
        score += 1
    return score


def classify(text: str, state: dict | None = None) -> str:
    """Level-1 deterministic tier (backward compatible with the old triage classifier)."""
    clean = (text or "").strip()
    if not clean:
        return "STANDARD"

    cfg = state or {}
    trivial_max = int(cfg.get("trivial_max_chars", 90) or 90)
    deep_min = int(cfg.get("deep_min_chars", 450) or 450)

    if _matches_any(clean, CRITICAL_PATTERNS):
        return "CRITICAL"
    if _matches_any(clean, DEEP_PATTERNS):
        return "DEEP"

    has_tech = _matches_any(clean, TECH_HINTS)
    if _matches_any(clean, TRIVIAL_PATTERNS) and not has_tech:
        return "TRIVIAL"
    if len(clean) <= trivial_max and not has_tech and "?" in clean:
        return "TRIVIAL"

    # Long technical prompt -> DEEP only with real structure (lists/code/many tech terms),
    # so a long-winded simple question no longer burns a DEEP pass.
    if len(clean) >= deep_min and has_tech and _structure_signals(clean) >= 1:
        return "DEEP"

    return "STANDARD"


def detect_needs(text: str) -> list[str]:
    clean = text or ""
    return [k for k, p in NEED_PATTERNS.items() if re.search(p, clean, flags=_FLAGS)]


def is_ack(text: str) -> bool:
    clean = (text or "").strip()
    return bool(clean) and len(clean) <= 80 and bool(ACK_RE.search(clean))


# ---------------------------------------------------------------------------
# Active model parsing
# ---------------------------------------------------------------------------
def parse_model(model_name: str) -> dict[str, Any]:
    """Return {"family": 1..4|None, "effort": 1..4|None, "orchestrator": bool, "label": str}."""
    raw = (model_name or "").strip()
    m = raw.lower()
    tokens = set(re.split(r"[^a-z0-9]+", m))

    orchestrator = "orchestrator" in m
    family: int | None = None
    if orchestrator:
        family = 4
    elif any(k in m for k in ("hydrogen", "lite", "haiku", "nano")) or "mini" in tokens:
        family = 1
    elif any(k in m for k in ("neon", "argon", "opus", "ultra")) or "pro" in tokens:
        family = 3
    elif any(k in m for k in ("carbon", "flash", "sonnet")):
        family = 2

    effort: int | None = None
    if tokens & {"extra", "xhigh", "max", "maximum"}:
        effort = 4
    elif "high" in tokens:
        effort = 3
    elif tokens & {"medium", "mid"}:
        effort = 2
    elif tokens & {"low", "minimal"}:
        effort = 1

    return {"family": family, "effort": effort, "orchestrator": orchestrator, "label": raw or "unknown"}


def assess_fit(tier: str, model: dict[str, Any]) -> str:
    """'overkill' | 'underkill' | 'ok' for the active model vs. task tier."""
    fam = model.get("family")
    eff = model.get("effort")
    orch = bool(model.get("orchestrator"))
    if tier == "TRIVIAL":
        if orch or (fam is not None and fam >= 3) or (eff is not None and eff >= 3):
            return "overkill"
    elif tier == "STANDARD":
        if orch or (eff is not None and eff >= 4) or (fam is not None and fam >= 3 and eff is not None and eff >= 3):
            return "overkill"
    else:  # DEEP / CRITICAL
        if fam == 1 or (fam is None and eff == 1) or (fam == 2 and eff == 1):
            return "underkill"
    return "ok"


# ---------------------------------------------------------------------------
# Plugins (read-only)
# ---------------------------------------------------------------------------
def gemini_home() -> Path:
    override = os.environ.get("AG_GEMINI_HOME", "").strip()
    return Path(override) if override else (Path.home() / ".gemini")


def enabled_plugins(home: Path | None = None) -> dict[str, bool]:
    """{plugin_dir: enabled} for installed plugins. Absent 'enabled' key means enabled (Antigravity default)."""
    base = home or gemini_home()
    plugins_dir = base / "config" / "plugins"
    cfg_plugins: dict[str, Any] = {}
    try:
        data = json.loads((base / "config" / "config.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("plugins"), dict):
            cfg_plugins = data["plugins"]
    except Exception:
        pass
    out: dict[str, bool] = {}
    try:
        names = [p.name for p in plugins_dir.iterdir() if p.is_dir()]
    except Exception:
        names = []
    for name in names:
        entry = cfg_plugins.get(name)
        out[name] = not (isinstance(entry, dict) and entry.get("enabled") is False)
    return out


def plugin_advice(profile: str, enabled: dict[str, bool], needs: list[str], tier: str) -> dict[str, list[str]]:
    wanted = set(PLUGIN_PROFILES.get(profile, PLUGIN_PROFILES["standard"]))
    needed_plugins = {NEED_TO_PLUGIN[n] for n in needs if n in NEED_TO_PLUGIN}
    on = {p for p in HEAVY_PLUGINS if enabled.get(p)}
    installed = set(enabled)
    extra = sorted(on - wanted - needed_plugins) if tier in ("TRIVIAL", "STANDARD") else []
    missing = sorted(p for p in needed_plugins if p in installed and not enabled.get(p))
    return {"extra": extra, "missing": missing, "on": sorted(on)}


# ---------------------------------------------------------------------------
# Level 2: free external LLM classifier (Groq / OpenRouter)
# ---------------------------------------------------------------------------
L2_SYSTEM = (
    "You classify requests for an AI coding agent. Do NOT solve them. Reply ONLY compact JSON: "
    '{"tier":"TRIVIAL|STANDARD|DEEP|CRITICAL","rec_model":"Hydrogen|Carbon|Neon|Orchestrator",'
    '"rec_effort":"Low|Medium|High|Extra","need_mcp":[],"block_heavy":false,"reason":"<=10 words"}. '
    "TRIVIAL=chit-chat/quick fact; STANDARD=normal small dev task; DEEP=architecture/complex debugging/multi-file; "
    "CRITICAL=prod servers, kernel, disks, destructive DB/git. Hydrogen=cheap fast, Carbon=mid, Neon=heaviest, "
    "Orchestrator only for huge multi-part projects. need_mcp subset of browser,desktop,superpowers,docs,codegraph."
)

ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}


def load_api_keys(home: Path | None = None) -> dict[str, str]:
    base = home or gemini_home()
    keys = {
        "groq": os.environ.get("GROQ_API_KEY", "").strip(),
        "openrouter": os.environ.get("OPENROUTER_API_KEY", "").strip(),
    }
    try:
        raw = json.loads((base / "secrets" / "second_opinion_keys.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for prov in ("groq", "openrouter"):
                if not keys[prov] and isinstance(raw.get(prov), str):
                    keys[prov] = raw[prov].strip()
    except Exception:
        pass
    return keys


def _extract_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def sanitize_l2(data: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    tier = str(data.get("tier", "")).strip().upper()
    if tier not in TIERS:
        return None
    rec_model = str(data.get("rec_model", "")).strip().capitalize()
    rec_effort = str(data.get("rec_effort", "")).strip().capitalize()
    need = data.get("need_mcp") if isinstance(data.get("need_mcp"), list) else []
    return {
        "tier": tier,
        "rec_model": rec_model if rec_model in MODELS_OK else None,
        "rec_effort": rec_effort if rec_effort in EFFORTS_OK else None,
        "need_mcp": [str(n) for n in need if str(n) in NEED_PATTERNS][:5],
        "block_heavy": bool(data.get("block_heavy", False)),
        "reason": str(data.get("reason", ""))[:120],
    }


def _probe_local_llm(base_url: str, timeout: float = 0.35) -> bool:
    """Fast loopback health check: returns True only if local PolyStrata/OpenAI server is up and loaded."""
    import urllib.request

    url = f"{base_url.rstrip('/')}/health"
    req = urllib.request.Request(url, headers={"User-Agent": "AntigravitySmartRouter/2.0"}, method="GET")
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


def _call_provider(
    provider: str,
    key: str,
    model: str,
    text: str,
    timeout: float,
    *,
    base_url: str = "",
) -> dict[str, Any] | None:
    import urllib.request  # lazy: keep the no-op hook path fast

    body: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": L2_SYSTEM},
            {"role": "user", "content": text[:700]},
        ],
        "temperature": 0,
        "max_tokens": 280 if provider == "openrouter" else 200,
    }
    if provider == "groq":
        body["response_format"] = {"type": "json_object"}
    elif provider == "local":
        body["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {
        "Authorization": f"Bearer {key or 'polystrata-local'}",
        "Content-Type": "application/json",
        "User-Agent": "AntigravitySmartRouter/2.0",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "http://127.0.0.1:47821"
        headers["X-Title"] = "Antigravity Smart Router"
    endpoint = f"{base_url.rstrip('/')}/v1/chat/completions" if provider == "local" else ENDPOINTS[provider]
    req = urllib.request.Request(
        endpoint, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    content = (((payload.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
    return sanitize_l2(_extract_json(content))


def l2_classify(text: str, state: dict[str, Any], budget_s: float = 2.8) -> dict[str, Any] | None:
    """Ask a free external model (or optional running local LLM fallback). Hard total time budget; fail-open."""
    keys = load_api_keys()
    started = time.monotonic()
    order = [("groq", state.get("preflight_groq_model") or "openai/gpt-oss-20b")]
    order.append(("openrouter", state.get("preflight_openrouter_model") or "openrouter/free"))
    for provider, model in order:
        key = keys.get(provider) or ""
        if not key:
            continue
        remaining = budget_s - (time.monotonic() - started)
        if remaining < 0.8:
            break
        try:
            res = _call_provider(provider, key, model, text, timeout=remaining)
        except Exception:
            res = None
        if res:
            res["provider"] = provider
            return res

    # Optional local fallback (127.0.0.1:8080): only used if already running; never auto-starts heavy model.
    if state.get("local_llm_fallback", True):
        local_url = str(state.get("local_llm_url") or "http://127.0.0.1:8080").strip().rstrip("/")
        local_model = str(state.get("local_llm_model") or "qwen3.6-35b-a3b-ud-q3_k_m").strip()
        remaining = budget_s - (time.monotonic() - started)
        if remaining >= 0.8 and _probe_local_llm(local_url, timeout=min(0.35, remaining * 0.3)):
            remaining = budget_s - (time.monotonic() - started)
            if remaining >= 0.6:
                try:
                    res = _call_provider(
                        "local",
                        "polystrata-local",
                        local_model,
                        text,
                        timeout=remaining,
                        base_url=local_url,
                    )
                except Exception:
                    res = None
                if res:
                    res["provider"] = "local"
                    return res
    return None


def merge_tiers(local_tier: str, l2: dict[str, Any] | None) -> str:
    """L2 may refine the regex tier, but a local CRITICAL is never downgraded (safety first)."""
    if not l2:
        return local_tier
    if local_tier == "CRITICAL":
        return "CRITICAL"
    return l2["tier"]


def recommend(tier: str, l2: dict[str, Any] | None = None) -> tuple[str, str]:
    model, effort = REC_BY_TIER.get(tier, REC_BY_TIER["STANDARD"])
    if l2 and l2.get("tier") == tier:
        model = l2.get("rec_model") or model
        effort = l2.get("rec_effort") or effort
    return model, effort
