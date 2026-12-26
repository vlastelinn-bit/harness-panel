"""TDD unit test suite for Antigravity Control Panel v2.6.0 upgrades.

Covers:
1. Dialog classifier (`user` / `subagent` / `service`), `@[path]` title sanitization, word-boundary truncation.
2. Two-circuit Dialog Archive (in-memory IDE sync + manual `archived_dialog_ids` in `state_prefs`) & active-only KPIs.
3. Automatic server-computed Tray icon state (`online` / `syncing` / `warning` / `offline`) with 0 background SSD writes.
4. Security guards (`Host`/`Origin`/`Content-Type`), `Second Opinion` config preservation (`local_llm_fallback`),
   portable privacy check (0 PII hits), and RU/EN/ZH key parity in `i18n.js`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PANEL_ROOT = Path(__file__).resolve().parent.parent
if str(PANEL_ROOT) not in sys.path:
    sys.path.insert(0, str(PANEL_ROOT))

import server  # noqa: E402
from core import dialogs_decay  # noqa: E402
from core import state_prefs  # noqa: E402


def _write_transcript(brain_root: Path, conv_id: str, records: list[dict]) -> Path:
    tpath = brain_root / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    lines = [json.dumps(r, ensure_ascii=False) for r in records]
    tpath.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tpath


class DialogClassifierAndArchiveTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / ".gemini"
        self.prefs_path = self.home / "local" / "control_panel_prefs.json"
        self.brain = self.home / "antigravity" / "brain"
        self.brain.mkdir(parents=True, exist_ok=True)

        self._old_home = os.environ.get("AG_GEMINI_HOME")
        self._old_prefs = os.environ.get("AG_PANEL_PREFS_PATH")
        os.environ["AG_GEMINI_HOME"] = str(self.home)
        os.environ["AG_PANEL_PREFS_PATH"] = str(self.prefs_path)
        dialogs_decay.clear_transcript_cache()
        if hasattr(dialogs_decay, "clear_ide_metadata_cache"):
            dialogs_decay.clear_ide_metadata_cache()

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("AG_GEMINI_HOME", None)
        else:
            os.environ["AG_GEMINI_HOME"] = self._old_home
        if self._old_prefs is None:
            os.environ.pop("AG_PANEL_PREFS_PATH", None)
        else:
            os.environ["AG_PANEL_PREFS_PATH"] = self._old_prefs
        dialogs_decay.clear_transcript_cache()
        if hasattr(dialogs_decay, "clear_ide_metadata_cache"):
            dialogs_decay.clear_ide_metadata_cache()
        self._tmp.cleanup()

    def test_sanitize_title_strips_file_mentions_and_truncates_on_word_boundary(self) -> None:
        now = datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)
        tpath = _write_transcript(
            self.brain,
            "4dc442d6-1111-2222-3333-444455556666",
            [
                {
                    "type": "USER_INPUT",
                    "created_at": "2026-12-24T17:50:00Z",
                    "content": (
                        "<USER_REQUEST>\n"
                        "@[D:\\Workspace\\Attachments\\Рабочий стол\\Скрин 1.png] "
                        "Посмотри пожалуйста почему индикатор системного трея рисует четыре ручные кнопки подряд\n"
                        "</USER_REQUEST>"
                    ),
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-24T17:51:00Z",
                    "input_tokens": 12000,
                    "cache_read_tokens": 0,
                    "model": "gemini-carbon-medium",
                },
            ],
        )
        info = dialogs_decay.analyze_transcript("4dc442d6-1111-2222-3333-444455556666", tpath, now_utc=now)
        self.assertEqual(info["dialog_kind"], "user")
        self.assertTrue(info["title"].startswith("📎 Скрин 1.png — Посмотри"))
        self.assertNotIn("OneDrive", info["title"])
        # Must not cut a Russian word mid-syllable when truncating
        if info["title"].endswith(("…", "...")):
            stem = info["title"].rstrip(".…")
            self.assertIn(
                stem.split()[-1],
                {"Посмотри", "пожалуйста", "почему", "индикатор", "системного", "трея", "рисует", "четыре"},
            )

    def test_multiple_attachments_without_text_and_unbroken_token_edge_cases(self) -> None:
        title_only_files = dialogs_decay.sanitize_dialog_title(
            "@[C:\\Antigravity\\file1.png] @[D:/docs/spec.md]",
            fallback="12345678",
        )
        self.assertEqual(title_only_files, "📎 file1.png, spec.md")

        long_unbroken = "A" * 120
        trunc_unbroken = dialogs_decay.sanitize_dialog_title(long_unbroken, fallback="12345678")
        self.assertLessEqual(len(trunc_unbroken), 75)
        self.assertTrue(trunc_unbroken.endswith("…"))

    def test_subagent_and_empty_service_classification_and_active_kpis(self) -> None:
        now = datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc)
        # 1. Active user dialog (fresh, 15% decay)
        _write_transcript(
            self.brain,
            "ea2449c6-86b4-4817-9028-10f040bcdebb",
            [
                {
                    "type": "USER_INPUT",
                    "created_at": "2026-12-24T17:30:00Z",
                    "content": "<USER_REQUEST>Проведи UI аудит панели управления</USER_REQUEST>",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-24T17:31:00Z",
                    "input_tokens": 15000,
                    "cache_read_tokens": 0,
                },
            ],
        )
        # 2. Subagent dialog (`b4aa2231`) with high tokens (would skew max_decay if not excluded from active KPIs!)
        _write_transcript(
            self.brain,
            "b4aa2231-0000-4000-8000-000000000001",
            [
                {
                    "type": "SYSTEM_MESSAGE",
                    "source": "SYSTEM",
                    "created_at": "2026-12-24T17:32:00Z",
                    "content": (
                        "The following is a <SYSTEM_MESSAGE>...\n\n<SYSTEM_MESSAGE>\n"
                        "[Message] timestamp=2026-12-24T17:32:00Z sender=ea2449c6-86b4-4817-9028-10f040bcdebb "
                        "priority=MESSAGE_PRIORITY_HIGH content=Открой http://127.0.0.1:47821/ и проверь 6 вкладок\n"
                        "</SYSTEM_MESSAGE>"
                    ),
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-24T17:35:00Z",
                    "input_tokens": 240000,
                    "cache_read_tokens": 0,
                },
            ],
        )
        # 3. Empty 1-step service dialog (`43ff8a6e`)
        _write_transcript(
            self.brain,
            "43ff8a6e-0000-4000-8000-000000000002",
            [
                {
                    "type": "SYSTEM_MESSAGE",
                    "source": "SYSTEM",
                    "created_at": "2026-12-24T17:00:00Z",
                    "content": "[AUTOMATION] Nightly ping",
                }
            ],
        )
        # 4. Archived user dialog (high decay 90%+)
        archived_id = "99998888-7777-4666-8555-444433332222"
        _write_transcript(
            self.brain,
            archived_id,
            [
                {
                    "type": "USER_INPUT",
                    "created_at": "2026-12-01T10:00:00Z",
                    "content": "<USER_REQUEST>Старый архивный чат декабря</USER_REQUEST>",
                },
                {
                    "type": "PLANNER_RESPONSE",
                    "created_at": "2026-12-01T10:05:00Z",
                    "input_tokens": 245000,
                    "cache_read_tokens": 0,
                },
            ],
        )

        # Sync IDE archive status in RAM (0 disk writes!)
        dialogs_decay.update_ide_dialogs_metadata(
            [
                {
                    "id": archived_id,
                    "archived": True,
                    "pinned": False,
                    "starred": True,
                    "title": "Старый чат (из IDE)",
                }
            ]
        )
        self.assertFalse(self.prefs_path.exists(), "IDE metadata sync must perform 0 disk writes")

        res = dialogs_decay.scan_dialogs(limit=50, now_utc=now)
        # KPI total, counts, and max_decay must reflect ONLY the 1 active user dialog!
        self.assertEqual(res["total"], 1)
        self.assertEqual(res["hidden_counts"]["archived"], 1)
        self.assertEqual(res["hidden_counts"]["service"], 2)
        self.assertLess(res["max_decay"], 40)

        by_short = {it["short_id"]: it for it in res["items"]}
        self.assertEqual(by_short["ea2449c6"]["dialog_kind"], "user")
        self.assertFalse(by_short["ea2449c6"]["archived"])

        sub = by_short["b4aa2231"]
        self.assertEqual(sub["dialog_kind"], "subagent")
        self.assertEqual(sub["parent_short_id"], "ea2449c6")
        self.assertIn("Открой http://127.0.0.1:47821/", sub["title"])
        self.assertNotEqual(sub["title"], "b4aa2231")

        srv = by_short["43ff8a6e"]
        self.assertEqual(srv["dialog_kind"], "service")

        arch = by_short["99998888"]
        self.assertTrue(arch["archived"])
        self.assertEqual(arch["title"], "Старый чат (из IDE)")

        # Cap check: _IDE_DIALOG_META must never grow unbounded (>1000 entries)
        bulk = [{"id": f"conv-{i:05d}", "archived": True} for i in range(1200)]
        res1 = dialogs_decay.update_ide_dialogs_metadata(bulk[:500])
        res2 = dialogs_decay.update_ide_dialogs_metadata(bulk[500:1000])
        res3 = dialogs_decay.update_ide_dialogs_metadata(bulk[1000:])
        self.assertLessEqual(res3["cached_total"], 1000)


class ServerV26EndpointsAndAutoTrayTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / ".gemini"
        self.prefs_path = self.home / "local" / "control_panel_prefs.json"
        (self.home / "config" / "plugins" / "smart-router").mkdir(parents=True, exist_ok=True)
        (self.home / "antigravity" / "brain").mkdir(parents=True, exist_ok=True)

        self._old_home = os.environ.get("AG_GEMINI_HOME")
        self._old_prefs = os.environ.get("AG_PANEL_PREFS_PATH")
        self._old_winreg = os.environ.get("AG_DISABLE_WINREG")
        os.environ["AG_GEMINI_HOME"] = str(self.home)
        os.environ["AG_PANEL_PREFS_PATH"] = str(self.prefs_path)
        os.environ["AG_DISABLE_WINREG"] = "1"
        dialogs_decay.clear_transcript_cache()
        if hasattr(dialogs_decay, "clear_ide_metadata_cache"):
            dialogs_decay.clear_ide_metadata_cache()

        self.httpd = server.create_server("127.0.0.1", 0, enable_tray=False)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._old_home is None:
            os.environ.pop("AG_GEMINI_HOME", None)
        else:
            os.environ["AG_GEMINI_HOME"] = self._old_home
        if self._old_prefs is None:
            os.environ.pop("AG_PANEL_PREFS_PATH", None)
        else:
            os.environ["AG_PANEL_PREFS_PATH"] = self._old_prefs
        if self._old_winreg is None:
            os.environ.pop("AG_DISABLE_WINREG", None)
        else:
            os.environ["AG_DISABLE_WINREG"] = self._old_winreg
        self._tmp.cleanup()

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(
            f"{self.base_url}{path}",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": self.base_url,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_zero_disk_writes_on_fresh_state_and_version_260(self) -> None:
        st = self._get("/api/v2/state")
        self.assertEqual(st["version"], "2.6.0")
        self.assertFalse(self.prefs_path.exists(), "Fresh /api/v2/state must perform 0 disk writes")
        # OxyPet check should NOT clutter Overview POST checks anymore
        post_ids = [c["id"] for c in st["post"]["checks"]]
        self.assertNotIn("oxypet", post_ids)

    def test_manual_archive_and_dialog_visibility_prefs(self) -> None:
        cid = "11112222-3333-4444-8555-666677778888"
        _write_transcript(
            self.home / "antigravity" / "brain",
            cid,
            [{"type": "USER_INPUT", "created_at": "2026-12-24T17:00:00Z", "content": "Тестовый чат"}],
        )
        res_arch = self._post("/api/v2/dialogs/archive", {"id": cid, "archived": True})
        self.assertTrue(res_arch["ok"])
        self.assertIn(cid, res_arch["prefs"]["archived_dialog_ids"])
        self.assertEqual(res_arch["dialogs"]["total"], 0)
        self.assertEqual(res_arch["dialogs"]["hidden_counts"]["archived"], 1)

        res_unarch = self._post("/api/v2/dialogs/archive", {"id": cid, "archived": False})
        self.assertNotIn(cid, res_unarch["prefs"]["archived_dialog_ids"])
        self.assertEqual(res_unarch["dialogs"]["total"], 1)

        res_prefs = self._post(
            "/api/v2/prefs",
            {"show_archived_dialogs": True, "show_service_dialogs": True},
        )
        self.assertTrue(res_prefs["prefs"]["show_archived_dialogs"])
        self.assertTrue(res_prefs["prefs"]["show_service_dialogs"])

    def test_automatic_tray_state_computation_and_csrf_guard(self) -> None:
        # Cross-origin POST to new endpoint must be blocked with 403
        bad_req = urllib.request.Request(
            f"{self.base_url}/api/v2/dialogs/ide-sync",
            data=b'{"conversations":[]}',
            headers={"Content-Type": "application/json", "Origin": "http://evil.example"},
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req, timeout=5)
        self.assertEqual(ctx.exception.code, 403)

        # Safe mode toggles tray auto-state to 'offline', warning POST/high decay toggles to 'warning'
        self.assertEqual(
            server.compute_auto_tray_state(
                safe_mode=True, syncing=False, post_status="PASS", max_decay=10
            ),
            "offline",
        )
        self.assertEqual(
            server.compute_auto_tray_state(
                safe_mode=False, syncing=True, post_status="WARN", max_decay=95
            ),
            "syncing",
        )
        self.assertEqual(
            server.compute_auto_tray_state(
                safe_mode=False, syncing=False, post_status="PASS", max_decay=86
            ),
            "warning",
        )
        self.assertEqual(
            server.compute_auto_tray_state(
                safe_mode=False, syncing=False, post_status="WARN", max_decay=10
            ),
            "warning",
        )
        self.assertEqual(
            server.compute_auto_tray_state(
                safe_mode=False, syncing=False, post_status="PASS", max_decay=42
            ),
            "online",
        )


class I18nAndStaticIntegrityTests(unittest.TestCase):
    def test_i18n_ru_en_zh_full_key_parity(self) -> None:
        i18n_text = (PANEL_ROOT / "static" / "js" / "i18n.js").read_text(encoding="utf-8")
        # Extract keys inside ru: { ... }, en: { ... }, zh: { ... }
        m_ru = re.search(r"\bru:\s*\{([\s\S]*?)\n    \},\s*\n\s*en:\s*\{", i18n_text)
        m_en = re.search(r"\ben:\s*\{([\s\S]*?)\n    \},\s*\n\s*zh:\s*\{", i18n_text)
        m_zh = re.search(r"\bzh:\s*\{([\s\S]*?)\n    \}\s*\n  \};", i18n_text)
        self.assertIsNotNone(m_ru)
        self.assertIsNotNone(m_en)
        self.assertIsNotNone(m_zh)

        key_re = re.compile(r"^\s*([a-zA-Z0-9_]+)\s*:", re.MULTILINE)
        keys_ru = set(key_re.findall(m_ru.group(1)))  # type: ignore[union-attr]
        keys_en = set(key_re.findall(m_en.group(1)))  # type: ignore[union-attr]
        keys_zh = set(key_re.findall(m_zh.group(1)))  # type: ignore[union-attr]

        self.assertEqual(keys_ru - keys_en, set(), f"Missing in EN: {keys_ru - keys_en}")
        self.assertEqual(keys_en - keys_ru, set(), f"Extra in EN: {keys_en - keys_ru}")
        self.assertEqual(keys_ru - keys_zh, set(), f"Missing in ZH: {keys_ru - keys_zh}")
        self.assertEqual(keys_zh - keys_ru, set(), f"Extra in ZH: {keys_zh - keys_ru}")

        required_v26 = {
            "kpi_ai_reserve",
            "ai_tab_routing",
            "ai_tab_protection",
            "sr_profile_summary",
            "tray_auto_label",
            "psa_status_local_newer",
            "psa_local_newer_hint",
            "dlg_chip_archived",
            "dlg_chip_service",
            "dlg_btn_archive",
            "dlg_btn_unarchive",
            "dlg_badge_subagent",
            "dlg_badge_service",
            "dlg_badge_archived",
        }
        self.assertEqual(required_v26 - keys_ru, set(), f"Missing v2.6 keys: {required_v26 - keys_ru}")

        # Every static t("key") / AGI18n.t("key") call in JS must exist in DICT.ru
        js_root = PANEL_ROOT / "static" / "js"
        used_keys: set[str] = set()
        call_re = re.compile(r'(?:\bt|AGI18n\.t)\(\s*["\']([a-zA-Z0-9_]+)["\']\s*[,)]')
        for js_file in js_root.rglob("*.js"):
            if js_file.name == "i18n.js":
                continue
            used_keys.update(call_re.findall(js_file.read_text(encoding="utf-8")))
        self.assertEqual(used_keys - keys_ru, set(), f"Undefined i18n keys referenced in JS: {used_keys - keys_ru}")

    def test_widgets_and_css_v26_invariants(self) -> None:
        widgets_js = (PANEL_ROOT / "static" / "js" / "widgets.js").read_text(encoding="utf-8")
        tokens_css = (PANEL_ROOT / "static" / "css" / "tokens.css").read_text(encoding="utf-8")
        shell_pve = (PANEL_ROOT / "static" / "js" / "shells" / "shell-proxmox.js").read_text(encoding="utf-8")

        # Undefined Local LLM helpers bug must be gone
        self.assertNotIn("cardHeader(", widgets_js)
        self.assertNotIn("statusBadge(", widgets_js)
        self.assertNotIn("helpTip(", widgets_js)
        self.assertNotIn("ag-toggle-row", widgets_js)
        # Tooltip icon must be '?' instead of alarming '!'
        self.assertIn('"ag-tip-icon", "?"', widgets_js)
        # Proxmox drawer must be collapsed by default (no "pve-drawer open")
        self.assertNotIn('"pve-drawer open"', shell_pve)
        # CSS Grid contract & inline control & 1180px breakpoint must exist
        self.assertIn(".ag-control-inline", tokens_css)
        self.assertIn(".ag-chip-grid", tokens_css)
        self.assertIn(".ag-path", tokens_css)
        self.assertIn("max-width: 1180px", tokens_css)
        # Second Opinion review fixes: no overflow-x:hidden breaking sticky/scrollWidth, poll guard & apply lock present
        self.assertNotIn("overflow-x: hidden", tokens_css)
        self.assertIn("lllmPolling", widgets_js)
        self.assertIn("hasLocalNewer", widgets_js)
        from core import plugin_sync_audit as psa_mod
        self.assertTrue(hasattr(psa_mod, "_APPLY_LOCK"))

    def test_portable_privacy_zero_pii_hits(self) -> None:
        pii_re = re.compile(
            r"([A-Za-z]:\\+Users\\+[A-Za-z0-9._-]+|/(?:home|Users)/[A-Za-z0-9._-]+|"
            r"gsk_[A-Za-z0-9]{10,}|sk-or-[A-Za-z0-9-]{10,}|"
            r"\beval\(|\bexec\(|pickle\.loads)",
            re.IGNORECASE,
        )
        # Also verify server.py binds strictly to 127.0.0.1 and never 0.0.0.0
        srv_txt = (PANEL_ROOT / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("0.0.0.0", srv_txt)
        is_local_installed_plugin = "config" in PANEL_ROOT.parts and "plugins" in PANEL_ROOT.parts
        hits: list[str] = []
        for item in PANEL_ROOT.rglob("*"):
            rel_parts = item.relative_to(PANEL_ROOT).parts
            if any(p in ("__pycache__", ".git", "rules", "tests") for p in rel_parts):
                continue
            if is_local_installed_plugin and item.name == "hooks.json":
                # Local installed plugin adapts python.exe path in hooks.json; portable mirror tests hooks.json too
                continue
            if not item.is_file() or item.suffix.lower() not in (".py", ".js", ".css", ".html", ".json"):
                continue
            txt = item.read_text(encoding="utf-8", errors="replace")
            m = pii_re.search(txt)
            if m:
                hits.append(f"{item.relative_to(PANEL_ROOT).as_posix()}: {m.group(0)}")
        self.assertEqual(hits, [], f"Portable privacy violation hits: {hits}")


if __name__ == "__main__":
    unittest.main()
