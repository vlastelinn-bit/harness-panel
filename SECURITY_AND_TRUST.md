# Security, Privacy & Trust Specification (`v2.6.0`)

This kit is distributed as **100% human-auditable open source code** (pure Python 3.12+ standard library and vanilla HTML/CSS/JS for the Control Panel and hook plugins) with zero compiled binaries, minified bundles, or hidden telemetry.

---

## Core Security Guarantees

1. **Strict Loopback Binding (`127.0.0.1`):**
   - `panel_v2/server.py` binds exclusively to `127.0.0.1` (default port `47821`, configurable via `AG_PANEL_PORT`). It never binds `0.0.0.0` and never exposes services to LAN or WAN.
   - On Windows, `SO_EXCLUSIVEADDRUSE` prevents port hijacking; on all platforms, `core/self_hosted_probe.py` runs an in-memory pre-flight port check before binding.
2. **CSRF & DNS-Rebinding Protection:**
   - Every mutating HTTP request validates `Host` (`127.0.0.1:<port>` or `localhost:<port>`), `Origin` / `Referer`, `Sec-Fetch-Site`, and `Content-Type: application/json`.
   - Responses enforce strict headers: `Content-Security-Policy`, `X-Frame-Options: DENY`, and `X-Content-Type-Options: nosniff`.
3. **Zero Dynamic Execution or External Calls on Boot:**
   - Zero `eval(`, `exec(`, or `pickle.loads` anywhere in the codebase.
   - Zero external CDNs, background analytics, or silent auto-updaters.
   - External LLM providers (`Groq`, `OpenRouter`) are contacted **only** when the user explicitly configures keys and enables `second-opinion`, `model-escalation-advisor` sub-LLM, or `smart-router` Level-2 Pre-Flight.
4. **Sterile Archive & Zero PII:**
   - This repository contains **zero** personal usernames, workstation hostnames, private repository URLs, API keys, `context.db` files, or personal device journals.
   - Local secrets live strictly outside the repo in `~/.gemini/secrets/second_opinion_keys.json` (`0600` permissions on POSIX) and are blocked by `.gitignore` in `bootstrap.py --init-sync-repo`.
5. **SSD TBW Friendly (Zero Disk Writes on Fresh Boot):**
   - Starting the Control Panel creates zero `.pid`, `.lock`, or cache files on disk.
   - SQLite inspection opens databases in read-only `mode=ro`.
   - Configuration changes write atomically via `tempfile.mkstemp` + `os.replace` only on explicit user action.

---

## 10-Second Local Security Audit

**Linux / macOS:**
```bash
grep -RInE "0\.0\.0\.0|eval\(|exec\(|pickle\.loads" panel_v2/ plugins/ bootstrap.py
```

**Windows (PowerShell):**
```powershell
Get-ChildItem panel_v2, plugins, bootstrap.py -Recurse -File | Select-String -Pattern "0\.0\.0\.0|eval\(|exec\(|pickle\.loads"
```

---

## Public Publishing & Fork Hygiene (Clean Git History Rule)

If you customize this kit for your own workstation and later decide to publish your fork publicly on GitHub:
- **Never push a branch whose older commits ever touched personal logs or configs.** Always publish from a fresh orphan commit (`git checkout --orphan public-release`) and run the unit test suite (`python -m unittest discover -s panel_v2/tests`), which includes an automated PII & dangerous-primitive regex gate (`test_portable_privacy_zero_pii_hits`).
