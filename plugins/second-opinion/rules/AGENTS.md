# Second Opinion — Independent AI Critic (Groq + OpenRouter + Local LLM)

- When the user asks for a second opinion, independent code review, critique, or alternative view from another model, call `ask_critic` from `second-opinion-mcp`.
- **Proactive consultation:** You may also call `ask_critic` proactively on non-trivial architecture decisions, tricky bugs, or risky changes where an independent perspective adds clear value. Limit to **at most 1 review round per task** (no debate loops), validate claims against real code/tests, and skip for trivial questions.
- Automatic failover switches between `Groq`, `OpenRouter`, and optional local LLM (`http://127.0.0.1:8080`) on HTTP `429` rate limits or errors.
- API keys are stored strictly locally in `~/.gemini/secrets/second_opinion_keys.json` (`0600`) or `GROQ_API_KEY` / `OPENROUTER_API_KEY` env vars and are NEVER committed to Git or `context.db`.
