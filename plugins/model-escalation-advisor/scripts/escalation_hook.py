"""PreInvocation hook for model-escalation-advisor (fail-open).

Runs on invocationNum == 0 for root user turns only (subagents exempt).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from advisor_core import advise, is_ack, load_state

GUARD_FILE = ".model_escalation_guard.json"


def _out(obj: dict) -> int:
    print(json.dumps(obj, ensure_ascii=False))
    return 0


def _guard_path(payload: dict) -> Path | None:
    art = str(payload.get("artifactDirectoryPath") or "").strip()
    if not art:
        return None
    return Path(art) / "scratch" / GUARD_FILE


def _read_guard(path: Path | None) -> dict | None:
    if path is None or not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else None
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


def build_hook_output(payload: dict, state: dict | None = None, *, home: Path | None = None, provider_caller=None) -> dict:
    cfg = state if state is not None else load_state(home)
    if not cfg.get("enabled", True):
        return {}

    conv = str(payload.get("conversationId") or "")
    root = str(payload.get("rootConversationId") or conv)
    if conv and root and conv != root:
        return {}  # Never nag delegated subagents

    text = str(payload.get("lastUserInput") or "")
    model_name = str(payload.get("modelName") or "")
    gpath = _guard_path(payload)
    guard = _read_guard(gpath)

    if is_ack(text) and guard and guard.get("state") == "paused":
        _write_guard(gpath, {**guard, "state": "acked"})
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": (
                            "[MODEL-ESCALATION-ADVISOR] User chose to continue on the current lightweight model. "
                            "Proceed carefully with their previous request without re-asking."
                        ),
                        "metadata": {
                            "user_markdown": "⚡ **Model Escalation Advisor:** продолжаю на текущей модели (как есть)."
                        },
                    }
                }
            ]
        }

    kwargs = {"home": home}
    if provider_caller is not None:
        kwargs["provider_caller"] = provider_caller
    decision = advise(text, model_name, cfg, **kwargs)
    if not decision.get("escalate"):
        return {}

    cur = decision.get("model") or model_name or "light"
    rec = decision.get("rec_model") or "Gemini Neon (Medium)"
    comp = decision.get("complexity") or "HIGH"
    reason = decision.get("reason") or "сложная инженерная задача"
    src = decision.get("source") or "heuristic"

    if cfg.get("pause_before_run", False) and not is_ack(text) and guard is None:
        _write_guard(gpath, {"state": "paused", "rec_model": rec, "complexity": comp})
        msg = (
            f"[Model Escalation Advisor] ⚡ Сложная задача ({comp}: {reason}) на лёгкой модели «{cur}».\n"
            f"Рекомендую переключиться на {rec} и отправить запрос повторно (или ответь «как есть» / !go, чтобы продолжить на текущей)."
        )
        return {
            "injectSteps": [{"errorMessage": {"userMessage": msg}}],
            "terminationBehavior": "terminate",
        }

    banner = (
        f"⚡ **Model Escalation Advisor:** задача уровня `{comp}` на лёгкой модели `{cur}` — "
        f"рекомендуется переключиться на **{rec}** ({reason} · *{src}*)."
    )
    sys_msg = (
        f"[MODEL-ESCALATION-ADVISOR: COMPLEXITY={comp} | CURRENT={cur} | RECOMMENDED={rec}]\n"
        f"You are running on a lightweight model for a {comp} task ({reason}). "
        f"In 1 concise sentence at the start, note that switching to {rec} is recommended for best quality, "
        "then proceed carefully (never call invoke_subagent with Model='pro')."
    )
    return {
        "injectSteps": [
            {
                "systemMessage": {
                    "systemMessage": sys_msg,
                    "metadata": {"user_markdown": banner},
                }
            }
        ]
    }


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
    try:
        if int(payload.get("invocationNum", 0) or 0) != 0:
            return _out({})
    except (TypeError, ValueError):
        return _out({})

    try:
        return _out(build_hook_output(payload))
    except Exception:
        return _out({})


if __name__ == "__main__":
    raise SystemExit(main())
