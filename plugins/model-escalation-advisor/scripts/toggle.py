"""CLI toggle & status tool for model-escalation-advisor."""

from __future__ import annotations

import json
import sys

from advisor_core import clear_cache, get_cache_stats, load_state, save_state, state_path


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

    cmd = sys.argv[1].strip().lower() if len(sys.argv) > 1 else "status"
    if cmd == "on":
        st = save_state({"enabled": True})
    elif cmd == "off":
        st = save_state({"enabled": False})
    elif cmd == "sub-llm-on":
        st = save_state({"sub_llm_enabled": True})
    elif cmd == "sub-llm-off":
        st = save_state({"sub_llm_enabled": False})
    elif cmd == "pause-on":
        st = save_state({"pause_before_run": True})
    elif cmd == "pause-off":
        st = save_state({"pause_before_run": False})
    elif cmd == "local-on":
        st = save_state({"local_llm_fallback": True})
    elif cmd == "local-off":
        st = save_state({"local_llm_fallback": False})
    elif cmd == "clear-cache":
        res = clear_cache()
        st = load_state()
        print(json.dumps({"state_path": str(state_path()), **st, "cache": res}, ensure_ascii=False))
        return 0
    elif cmd == "status":
        st = load_state()
    else:
        print(json.dumps({"error": f"Unknown command: {cmd}"}))
        return 1

    print(json.dumps({"state_path": str(state_path()), **st, "cache": get_cache_stats()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
