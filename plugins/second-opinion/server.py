# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "mcp>=1.0.0",
# ]
# ///
"""Second Opinion MCP server: independent AI critic over free Groq + OpenRouter APIs.

Features:
- Automatic failover between Groq and OpenRouter on HTTP 429 / quota / network errors.
- In-memory cooldown tracking (zero SSD writes) so rate-limited providers are skipped cleanly.
- Keys read strictly from local ~/.gemini/secrets/second_opinion_keys.json or env vars (never synced to Git).
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    try:
        from mcp.server.fastmcp import FastMCP as MCPServer
    except ImportError:
        MCPServer = None  # Allows Control Panel to import pure HTTP helper functions without mcp installed

HOME = Path.home()
CONFIG_PATH = HOME / ".gemini" / "second-opinion" / "config.json"
SECRETS_PATH = HOME / ".gemini" / "secrets" / "second_opinion_keys.json"

DEFAULT_CONFIG: dict[str, Any] = {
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

LOCAL_URL_RE = re.compile(r"^http://(127\.0\.0\.1|localhost):\d{2,5}/?$")

PROVIDER_ENDPOINTS: dict[str, str] = {
    "groq": "https://api.groq.com/openai/v1/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}

ROLE_PROMPTS: dict[str, str] = {
    "critic": (
        "You are an independent, sharp senior engineering reviewer giving a second opinion. "
        "Focus on concrete bugs, edge cases, race conditions, security flaws, and simpler alternatives. "
        "Be concise, direct, and honest. Reply in the same language as the user's prompt."
    ),
    "architect": (
        "You are an independent systems architect. Critique the proposed design, spot coupling or scaling traps, "
        "and suggest pragmatic simplifications. Be concise. Reply in the same language as the user's prompt."
    ),
    "debugger": (
        "You are an independent debugging specialist. List the top 3 concrete root-cause hypotheses for the "
        "symptom/error and exact verification steps. Be concise. Reply in the same language as the user's prompt."
    ),
    "general": "You are a concise, technically rigorous engineering assistant. Reply in the user's language.",
}

# In-memory cooldown map {provider: monotonic_until} — avoids SSD writes
_COOLDOWNS: dict[str, float] = {}


def load_config(path: Path | None = None) -> dict[str, Any]:
    target = path or CONFIG_PATH
    cfg = dict(DEFAULT_CONFIG)
    try:
        if target.is_file():
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                if isinstance(raw.get("enabled"), bool):
                    cfg["enabled"] = raw["enabled"]
                if raw.get("primary_provider") in ("groq", "openrouter", "local"):
                    cfg["primary_provider"] = raw["primary_provider"]
                if isinstance(raw.get("auto_failover"), bool):
                    cfg["auto_failover"] = raw["auto_failover"]
                if isinstance(raw.get("local_llm_fallback"), bool):
                    cfg["local_llm_fallback"] = raw["local_llm_fallback"]
                for k in ("groq_model", "openrouter_model", "local_llm_model"):
                    if isinstance(raw.get(k), str) and raw[k].strip():
                        cfg[k] = raw[k].strip()[:120]
                lurl = raw.get("local_llm_url")
                if isinstance(lurl, str) and LOCAL_URL_RE.match(lurl.strip()):
                    cfg["local_llm_url"] = lurl.strip().rstrip("/")
                if isinstance(raw.get("timeout_seconds"), (int, float)):
                    cfg["timeout_seconds"] = max(10, min(120, int(raw["timeout_seconds"])))
                if isinstance(raw.get("local_probe_timeout_seconds"), (int, float)):
                    cfg["local_probe_timeout_seconds"] = round(
                        max(0.15, min(2.0, float(raw["local_probe_timeout_seconds"]))), 2
                    )
    except Exception:
        pass
    return cfg


def load_keys(path: Path | None = None) -> dict[str, str]:
    keys = {
        "groq": os.environ.get("GROQ_API_KEY", "").strip(),
        "openrouter": os.environ.get("OPENROUTER_API_KEY", "").strip(),
    }
    target = path or SECRETS_PATH
    try:
        if target.is_file():
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for p in ("groq", "openrouter"):
                    val = str(raw.get(p, "") or "").strip()
                    if val:
                        keys[p] = val
    except Exception:
        pass
    return keys


def _probe_local_llm(base_url: str, timeout: float = 0.4) -> bool:
    """Fast loopback health check: returns True only if local PolyStrata/OpenAI server is up and loaded."""
    url = f"{base_url.rstrip('/')}/health"
    req = urllib.request.Request(url, headers={"User-Agent": "AntigravitySecondOpinion/1.0"}, method="GET")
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


def choose_provider_order(
    requested: str,
    cfg: dict[str, Any],
    keys: dict[str, str],
    now: float | None = None,
) -> list[str]:
    ts = time.monotonic() if now is None else now
    req = (requested or "auto").strip().lower()
    use_local_fallback = bool(cfg.get("local_llm_fallback", True))

    if req == "local":
        order = ["local"]
        if cfg.get("auto_failover", True):
            order.extend(["groq", "openrouter"])
    elif req in ("groq", "openrouter"):
        other = "openrouter" if req == "groq" else "groq"
        order = [req, other] if cfg.get("auto_failover", True) else [req]
        if cfg.get("auto_failover", True) and use_local_fallback:
            order.append("local")
    else:
        primary = cfg.get("primary_provider", "groq")
        if primary == "local":
            order = ["local", "groq", "openrouter"] if cfg.get("auto_failover", True) else ["local"]
        else:
            secondary = "openrouter" if primary == "groq" else "groq"
            order = [primary, secondary] if cfg.get("auto_failover", True) else [primary]
            if use_local_fallback:
                order.append("local")

    # Cloud providers require keys; local loopback server needs no API key.
    available = [p for p in order if p == "local" or keys.get(p)]
    if not available:
        return []
    # Prefer providers not currently on rate-limit cooldown
    ready = [p for p in available if _COOLDOWNS.get(p, 0.0) <= ts]
    cooling = [p for p in available if _COOLDOWNS.get(p, 0.0) > ts]
    return ready + cooling


def _call_openai_compat(
    provider: str,
    api_key: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout: int,
    *,
    base_url: str = "",
) -> tuple[str, dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/v1/chat/completions" if provider == "local" else PROVIDER_ENDPOINTS[provider]
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.3,
        "max_tokens": 1200,
    }
    if provider == "local":
        payload["chat_template_kwargs"] = {"enable_thinking": False}
    headers = {
        "Authorization": f"Bearer {api_key or 'polystrata-local'}",
        "Content-Type": "application/json",
        "User-Agent": "AntigravitySecondOpinion/1.0",
    }
    if provider == "openrouter":
        headers["HTTP-Referer"] = "http://127.0.0.1:47821"
        headers["X-Title"] = "Antigravity Second Opinion"

    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    choices = body.get("choices") or []
    if not choices:
        raise RuntimeError(f"{provider}: empty choices in response")
    msg = choices[0].get("message") or {}
    content = str(msg.get("content") or "").strip()
    if not content:
        raise RuntimeError(f"{provider}: empty message content")
    return content, {
        "actual_model": str(body.get("model") or model),
        "usage": body.get("usage") or {},
    }


def run_critic_query(
    prompt: str,
    code_or_diff: str = "",
    role: str = "critic",
    provider: str = "auto",
    model: str = "",
    cfg: dict[str, Any] | None = None,
    keys: dict[str, str] | None = None,
) -> dict[str, Any]:
    conf = cfg if cfg is not None else load_config()
    if not conf.get("enabled", True):
        return {"ok": False, "error": "Second Opinion critic is disabled in Control Panel (http://127.0.0.1:47821)."}

    key_map = keys if keys is not None else load_keys()
    order = choose_provider_order(provider, conf, key_map)
    if not order:
        return {
            "ok": False,
            "error": (
                "No API keys configured yet. Add free Groq and/or OpenRouter API keys in Control Panel "
                "(http://127.0.0.1:47821) — stored locally in ~/.gemini/secrets/second_opinion_keys.json."
            ),
        }

    sys_prompt = ROLE_PROMPTS.get((role or "critic").strip().lower(), ROLE_PROMPTS["critic"])
    user_content = (prompt or "").strip()
    if code_or_diff and code_or_diff.strip():
        user_content = f"{user_content}\n\n---\nContext / Diff:\n{code_or_diff.strip()[:18000]}"
    if not user_content:
        return {"ok": False, "error": "Empty prompt"}

    errors: list[str] = []
    timeout = int(conf.get("timeout_seconds", 45))
    local_url = str(conf.get("local_llm_url") or DEFAULT_CONFIG["local_llm_url"]).strip().rstrip("/")
    local_probe_timeout = float(conf.get("local_probe_timeout_seconds", 0.4))

    for idx, prov in enumerate(order):
        if prov == "local":
            if not _probe_local_llm(local_url, timeout=local_probe_timeout):
                errors.append(f"local: offline ({local_url} not running)")
                continue
            chosen_model = (
                model.strip()
                if (model and model.strip() and idx == 0)
                else str(conf.get("local_llm_model", DEFAULT_CONFIG["local_llm_model"]))
            )
            t0 = time.perf_counter()
            try:
                reply, meta = _call_openai_compat(
                    "local",
                    "polystrata-local",
                    chosen_model,
                    sys_prompt,
                    user_content,
                    timeout,
                    base_url=local_url,
                )
                return {
                    "ok": True,
                    "provider_used": "local",
                    "model_used": meta.get("actual_model", chosen_model),
                    "failover_used": idx > 0,
                    "latency_ms": int((time.perf_counter() - t0) * 1000),
                    "usage": meta.get("usage", {}),
                    "prior_errors": errors,
                    "reply": reply,
                }
            except Exception as exc:
                errors.append(f"local: {exc}")
                continue

        chosen_model = (
            model.strip()
            if (model and model.strip() and idx == 0)
            else str(conf.get(f"{prov}_model", DEFAULT_CONFIG[f"{prov}_model"]))
        )
        t0 = time.perf_counter()
        try:
            reply, meta = _call_openai_compat(prov, key_map[prov], chosen_model, sys_prompt, user_content, timeout)
            _COOLDOWNS.pop(prov, None)
            return {
                "ok": True,
                "provider_used": prov,
                "model_used": meta.get("actual_model", chosen_model),
                "failover_used": idx > 0,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
                "usage": meta.get("usage", {}),
                "prior_errors": errors,
                "reply": reply,
            }
        except urllib.error.HTTPError as exc:
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="ignore")[:240]
            except Exception:
                pass
            if exc.code == 429:
                retry_after = 300.0
                try:
                    ra = exc.headers.get("Retry-After")
                    if ra:
                        retry_after = max(30.0, min(900.0, float(ra)))
                except Exception:
                    pass
                _COOLDOWNS[prov] = time.monotonic() + retry_after
                errors.append(f"{prov}: HTTP 429 rate-limited (cooldown {int(retry_after)}s)")
            else:
                errors.append(f"{prov}: HTTP {exc.code} {err_body}")
        except Exception as exc:
            errors.append(f"{prov}: {exc}")

    return {"ok": False, "error": "All configured providers failed", "details": errors}


if MCPServer is not None:
    mcp = MCPServer(
        "second-opinion",
        instructions=(
            "Independent second-opinion AI critic backed by free Groq and OpenRouter APIs with automatic "
            "429 rate-limit failover. Never echoes or leaks API keys."
        ),
    )

    @mcp.tool()
    def critic_status() -> str:
        """Report configured providers (Groq / OpenRouter), active models, and rate-limit cooldown status (never returns keys)."""
        cfg = load_config()
        keys = load_keys()
        now = time.monotonic()
        local_url = str(cfg.get("local_llm_url") or DEFAULT_CONFIG["local_llm_url"]).strip().rstrip("/")
        info = {
            "enabled": cfg["enabled"],
            "primary_provider": cfg["primary_provider"],
            "auto_failover": cfg["auto_failover"],
            "local_llm_fallback": cfg.get("local_llm_fallback", True),
            "providers": {
                **{
                    p: {
                        "key_configured": bool(keys.get(p)),
                        "model": cfg.get(f"{p}_model"),
                        "cooldown_remaining_sec": max(0, int(_COOLDOWNS.get(p, 0.0) - now)),
                    }
                    for p in ("groq", "openrouter")
                },
                "local": {
                    "enabled": bool(cfg.get("local_llm_fallback", True)),
                    "url": local_url,
                    "model": cfg.get("local_llm_model"),
                    "online": _probe_local_llm(local_url, timeout=float(cfg.get("local_probe_timeout_seconds", 0.4))),
                },
            },
            "secrets_path": str(SECRETS_PATH),
        }
        return json.dumps(info, ensure_ascii=False, indent=2)

    @mcp.tool()
    def ask_critic(
        prompt: str,
        code_or_diff: str = "",
        role: str = "critic",
        provider: str = "auto",
        model: str = "",
    ) -> str:
        """Get an independent second opinion / review from Groq or OpenRouter with automatic failover on rate limits.

        Args:
            prompt: The question, plan, or review request.
            code_or_diff: Optional code snippet, git diff, or error traceback (truncated safely at 18k chars).
            role: One of 'critic' (default), 'architect', 'debugger', 'general'.
            provider: 'auto' (default, primary + failover), 'groq', or 'openrouter'.
            model: Optional model override for the first attempted provider.
        """
        res = run_critic_query(prompt=prompt, code_or_diff=code_or_diff, role=role, provider=provider, model=model)
        return json.dumps(res, ensure_ascii=False)

    @mcp.tool()
    def critic_test(provider: str = "auto") -> str:
        """Quickly ping Groq and/or OpenRouter with a tiny test prompt to verify connectivity and keys."""
        res = run_critic_query(
            prompt="Reply with exactly one word: OK",
            role="general",
            provider=provider,
        )
        return json.dumps(res, ensure_ascii=False)
else:
    mcp = None


if __name__ == "__main__" and mcp is not None:
    mcp.run()
