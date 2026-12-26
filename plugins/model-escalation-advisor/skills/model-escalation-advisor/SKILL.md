---
name: model-escalation-advisor
description: Manage and inspect the Model Escalation Advisor plugin (fast 0-token complexity heuristic + timeout-bounded SHA-256 cached sub-LLM analyzer recommending stronger models on hard engineering tasks).
---

# Model Escalation Advisor (`model-escalation-advisor`)

## Pipeline

1. **Active Model Check (<0.1 ms)**: Exits immediately if the active model is already heavy or running inside a delegated subagent.
2. **Stage 1 — Fast Local Heuristic (<1 ms, 0 tokens)**: Trivial prompts pass immediately; clear architecture/security/concurrency/migration tasks recommend escalation immediately; borderline prompts proceed to Stage 2.
3. **Stage 2 — Cached Sub-LLM Analyzer**: Uses local LLM (`127.0.0.1:8080`) or `~/.gemini/secrets/second_opinion_keys.json` (Groq primary, OpenRouter failover) within a strict `2.5 s` budget (fail-open). Stores only SHA-256 hashes (zero raw prompt text) with 24h TTL and 64-entry LRU cap in the OS temp dir.

## CLI Commands

```bash
python ~/.gemini/config/plugins/model-escalation-advisor/scripts/toggle.py <status|on|off|sub-llm-on|sub-llm-off|pause-on|pause-off|clear-cache>
```

All toggles are also wired into Control Panel (`http://127.0.0.1:47821`).
