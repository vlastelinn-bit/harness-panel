"""CLI toggle for Smart Model Router & Safety Gate.

Usage:
  python toggle.py status
  python toggle.py on           # Enable auto-routing
  python toggle.py off          # Disable auto-routing (keeps safety gate as-is)
  python toggle.py all-off      # Disable both auto-routing and safety gate
  python toggle.py all-on       # Enable both auto-routing and safety gate
  python toggle.py safety-on
  python toggle.py safety-off
  python toggle.py badge-on | badge-off          # Show/hide compact tier+profile badge in chat
  python toggle.py lock-on | lock-off            # Overkill lock (block heavy model on simple tasks)
  python toggle.py preflight-on | preflight-off  # Pre-Flight AI filter (Groq/OpenRouter)
  python toggle.py profile-economy|profile-standard|profile-ui|profile-marathon
"""

from __future__ import annotations

import json
import sys

from config_state import ENUM_KEYS, load_state, save_state, state_path


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = (sys.argv[1].strip().lower() if len(sys.argv) > 1 else "status")
    sp = state_path()
    state = load_state(sp)

    if cmd == "status":
        if not sp.exists():
            state = save_state(state, sp)
    elif cmd == "on":
        state["auto_routing"] = True
        state = save_state(state, sp)
    elif cmd == "off":
        state["auto_routing"] = False
        state = save_state(state, sp)
    elif cmd == "safety-on":
        state["safety_gate"] = True
        state = save_state(state, sp)
    elif cmd == "safety-off":
        state["safety_gate"] = False
        state = save_state(state, sp)
    elif cmd == "all-on":
        state["auto_routing"] = True
        state["safety_gate"] = True
        state = save_state(state, sp)
    elif cmd == "all-off":
        state["auto_routing"] = False
        state["safety_gate"] = False
        state = save_state(state, sp)
    elif cmd in ("badge-on", "badge-off"):
        state["show_badge"] = cmd == "badge-on"
        state = save_state(state, sp)
    elif cmd in ("lock-on", "lock-off"):
        state["overkill_lock"] = cmd == "lock-on"
        state = save_state(state, sp)
    elif cmd in ("preflight-on", "preflight-off"):
        state["preflight_ai"] = cmd == "preflight-on"
        state = save_state(state, sp)
    elif cmd in ("local-on", "local-off"):
        state["local_llm_fallback"] = cmd == "local-on"
        state = save_state(state, sp)
    elif cmd.startswith("profile-") and cmd[len("profile-"):] in ENUM_KEYS["plugin_profile"]:
        state["plugin_profile"] = cmd[len("profile-"):]
        state = save_state(state, sp)
    else:
        print(json.dumps({"error": f"Unknown command: {cmd}"}))
        return 1

    print(json.dumps({"state_path": str(sp), **state}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
