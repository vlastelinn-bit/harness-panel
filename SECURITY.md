# Security Policy

## Architectural Security Model

`harness-panel` is designed specifically for developers who do not want opaque binaries, Electron wrappers, or cloud telemetry running on their workstation:

- **Zero External Runtime Dependencies:** `panel_v2/`, `bootstrap.py`, `smart-router`, `model-escalation-advisor`, and `plugin-sync-audit` use **100% pure Python 3.12+ standard library** and vanilla HTML/CSS/JS. No `npm` packages, no external CDNs, and no minified bundles.
- **Strict Loopback (`127.0.0.1` Only):** The local dashboard never binds `0.0.0.0` and is unreachable from LAN/WAN.
- **CSRF & DNS-Rebinding Guards:** Mutating endpoints enforce `Host`, `Origin`/`Referer`, `Sec-Fetch-Site`, and `Content-Type: application/json`, alongside strict `Content-Security-Policy` and `X-Frame-Options: DENY`.
- **No Dynamic Code Execution:** Automated CI tests assert zero occurrences of `eval`, `exec`, or `pickle` deserialization primitives.
- **Local-Only Secrets (`0600`):** Optional provider keys (`Groq` / `OpenRouter`) live strictly outside the repository in `~/.gemini/secrets/second_opinion_keys.json` or environment variables.

See [`SECURITY_AND_TRUST.md`](SECURITY_AND_TRUST.md) for the full specification and 10-second local audit commands.

## Supported Versions

| Version | Supported |
| --- | --- |
| `2.6.x` | Yes |
| `< 2.6.0` | Upgrade to `2.6.0+` |

## Reporting a Vulnerability

Please report security issues privately through **GitHub Security Advisories** (`Security` tab → `Report a vulnerability`) on this repository rather than opening a public issue, so a fix can be verified before disclosure.
