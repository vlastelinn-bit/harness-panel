"""PreInvocation hook: Smart Router v2.1 — Pre-Flight filter, overkill lock & tier+profile badge (fail-open).

Runs only on the first model call of a user turn (invocationNum == 0):
  1. Level-1 regex/structure classifier (0 tokens) -> TRIVIAL / STANDARD / DEEP / CRITICAL.
  2. Optional Level-2 free classifier (Groq / OpenRouter, ~2.8s budget, opt-in, no disk writes).
  3. Compares the task with the active model/effort (payload.modelName):
       * overkill + lock ON  -> stops the turn BEFORE the heavy model runs (0 tokens burned) and asks
                                a 1-2 line question; once per conversation (tiny marker in the
                                conversation's scratch dir, written only when the lock fires / is acked).
       * otherwise           -> compact UI-only badge (metadata.user_markdown; 0 model tokens) showing
                                the current tier and active plugin profile when show_badge is True.
  4. Warns about heavy plugins enabled without need vs. the selected plugin profile.
Subagent invocations (conversationId != rootConversationId) are never blocked or badged.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from config_state import load_state
from preflight import (  # noqa: F401  (classify re-exported for backward compatibility)
    TIER_RANK,
    assess_fit,
    classify,
    detect_needs,
    enabled_plugins,
    is_ack,
    l2_classify,
    merge_tiers,
    parse_model,
    plugin_advice,
    recommend,
)

GUARD_FILE = ".smart_router_guard.json"

ESCALATE_LIGHT = (
    "Your active model looks lightweight. Do NOT call invoke_subagent(..., Model='pro') — on this setup 'pro' "
    "resolves to an unavailable model and fails with 404. Instead: (a) get one independent heavy review of your "
    "plan via ask_critic (second-opinion-mcp, free Groq/OpenRouter), and/or (b) tell the user in one line that "
    "switching to a heavier model (Neon / Medium) is recommended. Subagents must use Model='inherit' or 'flash'."
)
ESCALATE_HEAVY = "Use thorough reasoning; offload bulky mechanical file searches to flash/flash_lite subagents if helpful."


def _out(obj: dict) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def _guard_path(payload: dict) -> Path | None:
    art = str(payload.get("artifactDirectoryPath") or "").strip()
    if not art:
        return None
    return Path(art) / "scratch" / GUARD_FILE


def _read_guard(path: Path | None) -> dict | None:
    if path is None:
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_guard(path: Path | None, data: dict) -> None:
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _tier_system_message(tier: str, light: bool, pro_escalation: bool, profile: str = "standard") -> str:
    if tier == "TRIVIAL":
        return (
            f"[SMART-ROUTER: TIER=TRIVIAL | PROFILE={profile} | TOKEN-SAVER MODE]\n"
            "This is a simple everyday question. Answer directly, clearly, and concisely. "
            "Do NOT over-engineer, do NOT spawn subagents, do NOT call unnecessary tools, "
            "and do NOT add unsolicited business plans, deep theory, or extra tangents."
        )
    if tier == "DEEP":
        escalate = ESCALATE_LIGHT if (pro_escalation and light) else ESCALATE_HEAVY
        return (
            f"[SMART-ROUTER: TIER=DEEP | PROFILE={profile} | HIGH-PRECISION MODE]\n"
            "Complex engineering/architectural task detected. Do NOT cut corners on analysis, edge cases, or verification. "
            + escalate
        )
    if tier == "CRITICAL":
        rule2 = (
            "2. DO NOT SKIMP ON COMPUTE — run a thorough risk analysis, pre-flight checklist and rollback plan; if your "
            "active model is lightweight or the risk is severe, get one independent review via ask_critic "
            "(second-opinion-mcp). Never use invoke_subagent Model='pro' (unavailable on this setup, 404).\n"
            if pro_escalation
            else "2. Perform thorough risk analysis, pre-flight checklist, and rollback planning carefully without cutting corners.\n"
        )
        return (
            f"[SMART-ROUTER: TIER=CRITICAL | PROFILE={profile} | RED SAFETY GATE]\n"
            "HIGH-RISK / CRITICAL INFRASTRUCTURE TASK DETECTED (kernel, production server, remote SSH, bootloader, disk, DB, or security).\n"
            "MANDATORY RULES:\n"
            "1. STOP — NEVER auto-execute destructive, remote, kernel, bootloader, or production commands, and NEVER throw quick untested commands.\n"
            + rule2
            + "3. Ask essential clarifying questions first (exact OS/version, backups, staging vs prod, maintenance window, rollback plan).\n"
            "4. Present a verified step-by-step plan with explicit backup/rollback checkpoints and wait for explicit user approval before any mutating action."
        )
    return ""


TIER_DESCRIPTIONS = {
    "TRIVIAL": ("🧭", "эконом-режим (короткий прямой ответ)"),
    "STANDARD": ("🧭", "рабочий режим"),
    "DEEP": ("🧭", "глубокий анализ (качество важнее экономии)"),
    "CRITICAL": ("🛡️", "красный контур (без автозапуска, разбор рисков + план отката)"),
}


def format_tier_badge(tier: str, profile: str) -> str:
    icon, desc = TIER_DESCRIPTIONS.get(tier, TIER_DESCRIPTIONS["STANDARD"])
    clean_prof = (profile or "standard").strip() or "standard"
    return f"{icon} **Smart Router:** `{tier}` · профиль `{clean_prof}` — {desc}"


def _model_label(model: dict, plugins_on: list[str]) -> str:
    label = model.get("label") or "unknown"
    if "superpowers" in plugins_on:
        label += " + superpowers"
    return label


def build_result(payload: dict, state: dict, *, enabled: dict[str, bool] | None = None, l2_fn=l2_classify) -> dict:
    """Pure-ish decision function (only side effect: guard marker on lock/ack). Returns hook JSON."""
    text = str(payload.get("lastUserInput", "") or "")
    model_name = str(payload.get("modelName", "") or "")
    conv = str(payload.get("conversationId") or "")
    root = str(payload.get("rootConversationId") or conv)
    is_sub = bool(conv and root and conv != root)
    profile = str(state.get("plugin_profile") or "standard")

    local_tier = classify(text, state)
    if is_sub:
        # Subagents: only the safety-critical instruction, never a lock/badge.
        if local_tier == "CRITICAL":
            return {
                "injectSteps": [
                    {
                        "systemMessage": {
                            "systemMessage": _tier_system_message(
                                "CRITICAL", False, bool(state.get("pro_escalation", True)), profile=profile
                            )
                        }
                    }
                ]
            }
        return {}

    ack = is_ack(text)
    gpath = _guard_path(payload)
    guard = _read_guard(gpath)

    # Level 2 (opt-in): refine everything except an obvious local CRITICAL / acks / one-word prompts.
    l2 = None
    if state.get("preflight_ai") and not ack and local_tier != "CRITICAL" and len(text.strip()) >= 15:
        try:
            l2 = l2_fn(text, state)
        except Exception:
            l2 = None
    tier = merge_tiers(local_tier, l2)
    needs = detect_needs(text)
    if l2:
        needs = sorted(set(needs) | set(l2.get("need_mcp") or []))

    rec_model, rec_effort = recommend(tier, l2)
    model = parse_model(model_name)
    if enabled is None:
        enabled = enabled_plugins()
    advice = plugin_advice(profile, enabled, needs, tier)
    fit = assess_fit(tier, model)
    cur = _model_label(model, advice["on"])
    pro_escalation = bool(state.get("pro_escalation", True))
    show_badge = bool(state.get("show_badge", True))

    # --- Acknowledge a previous lock: continue the original request on the current model.
    if ack and guard and guard.get("state") == "blocked":
        _write_guard(gpath, {**guard, "state": "acked"})
        prev_tier = str(guard.get("tier") or "STANDARD")
        sys_msg = (
            "[SMART-ROUTER] The user saw the overkill warning and chose to CONTINUE on the current model. "
            "Proceed now with their previous request (the message before this confirmation). "
            + (_tier_system_message(prev_tier, False, pro_escalation, profile=profile) if prev_tier == "TRIVIAL" else "")
        ).strip()
        step: dict = {"systemMessage": sys_msg}
        if show_badge:
            step["metadata"] = {
                "user_markdown": f"🧭 **Smart Router:** `{prev_tier}` · профиль `{profile}` — продолжаю на текущей модели (как есть)."
            }
        return {"injectSteps": [{"systemMessage": step}]}

    # --- Overkill lock: stop BEFORE the heavy model spends tokens (once per conversation).
    if fit == "overkill" and state.get("overkill_lock", True) and not ack and guard is None:
        _write_guard(gpath, {"state": "blocked", "tier": tier, "model": model_name})
        lines = [
            f"[SmartRouter] 🔒 Задача: {tier} (профиль: {profile}). Сейчас: {cur}. Рекомендую: {rec_model} / {rec_effort}.",
            "Переключить: смени модель и отправь сообщение ещё раз. Продолжить как есть: ответь «как есть» (или начни с !go).",
        ]
        if advice["extra"]:
            lines.append("Лишние плагины для такой задачи: " + ", ".join(advice["extra"]) + " (Customizations → Plugins).")
        return {
            "injectSteps": [{"errorMessage": {"userMessage": "\n".join(lines)}}],
            "terminationBehavior": "terminate",
        }

    # --- Normal path: tier instruction for the model + UI-only badge (tier + profile) for the user.
    is_light = model.get("family") == 1 or (model.get("family") is None and model.get("effort") == 1)
    sys_text = _tier_system_message(tier, is_light, pro_escalation, profile=profile)

    badge_lines: list[str] = []
    if show_badge:
        badge_lines.append(format_tier_badge(tier, profile))
        if fit != "ok":
            badge_lines.append(
                f"[SmartRouter] Задача: {tier}. Сейчас: {cur}. Рекомендую: {rec_model} / {rec_effort}. Переключить / продолжить как есть?"
            )
        if advice["extra"]:
            badge_lines.append("🔌 Лишние тяжёлые плагины для этой задачи: " + ", ".join(advice["extra"]))
        if advice["missing"]:
            badge_lines.append("🔌 Для задачи пригодится (сейчас выключено): " + ", ".join(advice["missing"]))
        if l2 and l2.get("reason"):
            badge_lines.append(f"🛰️ Pre-Flight ({l2.get('provider', 'ai')}): {l2['reason']}")

    if not sys_text and not badge_lines:
        return {}
    step = {"systemMessage": sys_text}
    if badge_lines:
        step["metadata"] = {"user_markdown": "  \n".join(badge_lines)}
    return {"injectSteps": [{"systemMessage": step}]}


def main() -> int:
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except Exception:
        return _out({})
    if not isinstance(payload, dict):
        return _out({})

    # Only run on the first model call of a user turn
    try:
        if int(payload.get("invocationNum", 0) or 0) != 0:
            return _out({})
    except (TypeError, ValueError):
        return _out({})

    state = load_state()
    if not state.get("auto_routing", True):
        return _out({})

    try:
        return _out(build_result(payload, state))
    except Exception:
        return _out({})  # fail-open: never break the agent loop


if __name__ == "__main__":
    raise SystemExit(main())
