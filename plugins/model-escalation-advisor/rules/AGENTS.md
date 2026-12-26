# Model Escalation Advisor

- Honor `[MODEL-ESCALATION-ADVISOR: ...]` directives injected when a lightweight model is asked to solve a complex engineering task:
  - Briefly offer (in 1 concise line) to let the user switch to the recommended stronger model, then proceed carefully if the turn was not paused.
  - If `pause_before_run` paused a turn and the user replies `!go` / `continue` / `as is` (or `как есть`), continue their previous request on the current model without re-asking.
- To check status, toggle the advisor, sub-LLM analysis, pause mode, or clear the cache, run `python ~/.gemini/config/plugins/model-escalation-advisor/scripts/toggle.py <status|on|off|sub-llm-on|sub-llm-off|pause-on|pause-off|clear-cache>` or use the Control Panel (`http://127.0.0.1:47821`).
