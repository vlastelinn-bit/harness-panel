---
name: plugin-sync-audit
description: Synchronize and audit plugins, skills, and hooks across multiple machines via canonical plugins_manifest.json (SHA-256 + version guard) and compact journal hashtags (#used, #unused, #added_with, #replaced_by, #removed).
---

# Plugin Sync & Manifest Audit (`plugin-sync-audit`)

## 5-Step Non-Destructive Workflow

1. **Pull staging repo (`~/.gemini/sync-repo`)** without overwriting local `~/.gemini/config/plugins`:
   ```bash
   python ~/.gemini/config/plugins/plugin-sync-audit/scripts/sync_audit.py check --pull
   ```
2. **Correlate 3 sources**:
   - Cloud/Git manifest: `~/.gemini/sync-repo/plugins_manifest.json` (`manifest_version` + `bundle_sha256` + normalized per-file SHA-256)
   - Per-device journals: `~/.gemini/memory/journals/journal-<HOSTNAME>.txt`
   - Local plugins (`~/.gemini/config/plugins`), standalone skills (`~/.gemini/config/skills`), and standalone hooks (`~/.gemini/config/hooks.json`)
3. **Diff + strict hashtag whitelist**: `#used(...)`, `#unused(...)`, `#added_with(...)`, `#replaced_by(old -> new, ...)`, `#removed(..., pull=yes|no)`.
4. **Show compact diff summary** to the user.
5. **Require explicit confirmation**:
   - Apply assembly: `python ~/.gemini/config/plugins/plugin-sync-audit/scripts/sync_audit.py apply --expected-version <MANIFEST_VERSION>`
   - Keep current local assembly: `python ~/.gemini/config/plugins/plugin-sync-audit/scripts/sync_audit.py keep --expected-version <MANIFEST_VERSION>`

## Rebuild Canonical Manifest Before Pushing

```bash
python ~/.gemini/config/plugins/plugin-sync-audit/scripts/sync_audit.py build-manifest --tag "#used(smart-router, active preset)"
```
