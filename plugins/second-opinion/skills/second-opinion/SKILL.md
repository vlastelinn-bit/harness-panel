---
name: second-opinion
description: Consult an independent external AI critic (Groq / OpenRouter / Local LLM) with automatic rate-limit failover via second-opinion-mcp (ask_critic, critic_status, critic_test).
---

# Second Opinion (`second-opinion-mcp`)

- `critic_status()` — check configured providers, models, and local key presence without leaking secrets.
- `critic_test()` — run a fast live connectivity probe against configured providers.
- `ask_critic(prompt, context="", role="critic"|"architect"|"security")` — get a concise, independent engineering review (max 1 round per task; always verify claims against actual code and tests).
