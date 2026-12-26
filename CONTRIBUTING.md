# Contributing & Porting to Other AI Harnesses

Contributions, bug fixes, and adapters for additional AI coding assistants (**Claude Code**, **Cursor**, **VS Code + GitHub Copilot**, **Windsurf**, **Codex**, **Cline**, **Aider**, etc.) are very welcome!

---

## Core Design Principles (Non-Negotiable for PRs)

1. **Zero external dependencies in `panel_v2/` and `bootstrap.py`:** Keep the core dashboard and installer strictly on **Python 3.12+ stdlib** and **vanilla HTML/CSS/JS** (no `pip` packages, `npm` modules, bundlers, or external CDN URLs).
2. **Loopback & CSRF safety:** Never bind `0.0.0.0` or weaken `Host` / `Origin` / `Sec-Fetch-Site` / `Content-Type: application/json` validation.
3. **SSD TBW friendly:** Maintain zero disk writes on fresh boot and read SQLite databases in `mode=ro`.
4. **UI i18n parity (`EN` / `RU` / `ZH`):** Any new key added to `panel_v2/static/js/i18n.js` must exist in all three language dictionaries (`test_i18n_ru_en_zh_full_key_parity` enforces this automatically).
5. **Zero PII or hardcoded paths:** Never commit machine-specific user-profile paths, workstation hostnames, or API keys.

---

## Running the Full Test & Privacy Gate Locally

Before opening a Pull Request, run all 5 unit test suites (runs in `< 7 seconds` with zero external packages):

```bash
python -m unittest discover -s tests -v
python -m unittest discover -s panel_v2/tests -v
python -m unittest discover -s plugins/smart-router/tests -v
python -m unittest discover -s plugins/model-escalation-advisor/tests -v
python -m unittest discover -s plugins/plugin-sync-audit/tests -v
```
