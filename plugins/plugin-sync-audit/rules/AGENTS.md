# Plugin Sync & Manifest Audit (`plugin-sync-audit`)

- Use `plugin-sync-audit` (`scripts/sync_audit.py`) when auditing or synchronizing plugins, skills, and hooks across machines via `~/.gemini/sync-repo/plugins_manifest.json`.
- **Token-saving compact hashtags** in device journals (`~/.gemini/memory/journals/journal-<HOSTNAME>.txt`) and `plugins_manifest.json` (strict whitelist — ignore all other `#...` tags):
  - `#used(<name>[, <reason>])` — actively used plugin/skill/hook.
  - `#unused(<name>[, <reason>])` — candidate for disabling/cleanup.
  - `#added_with(<name>[, <companion_or_reason>])` — newly added component and why/with what it was introduced.
  - `#replaced_by(<old> -> <new>[, <reason>])` — component `<old>` superseded by `<new>`.
  - `#removed(<name>[, <reason>], pull=yes|no)` — removed component; `pull=yes` archives/removes it on the second machine upon confirmed update, while `pull=no` leaves any local copy untouched.
- **Confirmation invariant:** Never overwrite or delete local plugins automatically during audit. Always run `check` (staging pull + diff + hashtag summary) first, present the compact diff summary, and ask the user whether to **apply the new assembly** (`apply --expected-version <ver>`) or **keep the current assembly** (`keep --expected-version <ver>`).
