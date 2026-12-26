"""TDD unit test suite for cross-OS Open Portable Kit installer (bootstrap.py)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT_ROOT = Path(__file__).resolve().parent.parent
if str(KIT_ROOT) not in sys.path:
    sys.path.insert(0, str(KIT_ROOT))

import bootstrap  # noqa: E402


class BootstrapInstallerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.gemini_home = Path(self._tmp.name) / ".gemini"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_detect_environment_zero_disk_writes(self) -> None:
        env = bootstrap.detect_environment(gemini_home=self.gemini_home)
        self.assertIn(env["os"], ("windows", "linux", "macos"))
        self.assertTrue(env["python_ok"])
        self.assertIn("tools", env)
        self.assertFalse(self.gemini_home.exists(), "detect_environment must not write to disk")

    def test_dry_run_makes_zero_disk_writes(self) -> None:
        res = bootstrap.install_preset(
            "economy",
            kit_root=KIT_ROOT,
            gemini_home=self.gemini_home,
            dry_run=True,
        )
        self.assertTrue(res["ok"])
        self.assertTrue(res["dry_run"])
        self.assertEqual(
            res["plugins"],
            ["control-panel", "smart-router", "model-escalation-advisor"],
        )
        self.assertFalse(self.gemini_home.exists())

    def test_presets_install_rewrite_hooks_and_mcp_paths_idempotently(self) -> None:
        fake_py = "/opt/python312/bin/python3" if os.name != "nt" else r"D:\Python312\python.exe"
        res1 = bootstrap.install_preset(
            "full",
            kit_root=KIT_ROOT,
            gemini_home=self.gemini_home,
            python_exe=fake_py,
        )
        self.assertTrue(res1["ok"])
        self.assertEqual(len(res1["installed"]), 6)

        plugins_dir = self.gemini_home / "config" / "plugins"
        for pid in ("control-panel", "smart-router", "model-escalation-advisor", "second-opinion", "context-memory", "plugin-sync-audit"):
            self.assertTrue((plugins_dir / pid / "plugin.json").is_file(), f"Missing {pid}")

        # Verify hooks.json has absolute python_exe and absolute script path injected
        sr_hooks = json.loads((plugins_dir / "smart-router" / "hooks.json").read_text(encoding="utf-8"))
        triage_cmd = sr_hooks["smart-router-triage"]["PreInvocation"][0]["command"]
        self.assertIn(fake_py, triage_cmd)
        self.assertIn(str(plugins_dir / "smart-router" / "scripts" / "triage_hook.py"), triage_cmd)

        # Verify mcp_config.json has absolute server.py path injected
        cm_mcp = json.loads((plugins_dir / "context-memory" / "mcp_config.json").read_text(encoding="utf-8"))
        cm_args = cm_mcp["mcpServers"]["context-memory-mcp"]["args"]
        self.assertIn(str(plugins_dir / "context-memory" / "server.py"), cm_args)

        # Verify user journal created once and preserved on second idempotent run
        journals = list((self.gemini_home / "memory" / "journals").glob("journal-*.txt"))
        self.assertEqual(len(journals), 1)
        journals[0].write_text("custom milestone note\n", encoding="utf-8")

        res2 = bootstrap.install_preset(
            "full",
            kit_root=KIT_ROOT,
            gemini_home=self.gemini_home,
            python_exe=fake_py,
        )
        self.assertTrue(res2["ok"])
        self.assertEqual(journals[0].read_text(encoding="utf-8"), "custom milestone note\n")

    def test_reset_removes_only_kit_plugins_preserving_user_data_and_third_party(self) -> None:
        bootstrap.install_preset("economy", kit_root=KIT_ROOT, gemini_home=self.gemini_home)
        plugins_dir = self.gemini_home / "config" / "plugins"

        # Simulate a third-party user plugin and local secrets + context.db
        custom_plugin = plugins_dir / "my-custom-plugin"
        custom_plugin.mkdir(parents=True)
        (custom_plugin / "plugin.json").write_text('{"name":"my-custom-plugin"}', encoding="utf-8")
        secret_file = self.gemini_home / "secrets" / "second_opinion_keys.json"
        secret_file.write_text('{"groq":"keep"}', encoding="utf-8")
        db_file = self.gemini_home / "memory" / "context.db"
        db_file.write_text("sqlite-placeholder", encoding="utf-8")

        rst = bootstrap.reset_installation(gemini_home=self.gemini_home)
        self.assertTrue(rst["ok"])
        self.assertFalse((plugins_dir / "smart-router").exists())
        self.assertFalse((plugins_dir / "control-panel").exists())
        # Unrelated plugin, secrets, and context.db MUST remain untouched
        self.assertTrue((custom_plugin / "plugin.json").is_file())
        self.assertTrue(secret_file.is_file())
        self.assertTrue(db_file.is_file())

    def test_init_local_sync_repo_writes_secret_safe_gitignore(self) -> None:
        res = bootstrap.init_local_sync_repo(gemini_home=self.gemini_home)
        self.assertIn(res["status"], ("initialized", "already_initialized", "no_git"))
        gitignore = self.gemini_home / "sync-repo" / ".gitignore"
        self.assertTrue(gitignore.is_file())
        gi_txt = gitignore.read_text(encoding="utf-8")
        self.assertIn("secrets/", gi_txt)
        self.assertIn("second_opinion_keys.json", gi_txt)

    def test_cli_json_check_runs_cleanly(self) -> None:
        env = os.environ.copy()
        env["AG_GEMINI_HOME"] = str(self.gemini_home)
        proc = subprocess.run(
            [sys.executable, str(KIT_ROOT / "bootstrap.py"), "--check", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=10,
        )
        self.assertEqual(proc.returncode, 0)
        payload = json.loads(proc.stdout)
        self.assertTrue(payload["python_ok"])
        self.assertFalse(self.gemini_home.exists())

    def test_entire_kit_zero_pii_and_zero_unsafe_primitives(self) -> None:
        import re

        pii_pattern = re.compile(
            r"([A-Za-z]:\\+Users\\+[A-Za-z0-9._-]+|/(?:home|Users)/[A-Za-z0-9._-]+|"
            r"gsk_[A-Za-z0-9]{8,}|sk-or-[A-Za-z0-9-]{8,}|"
            r"\beval\(|\bexec\(|pickle\.loads)",
            re.IGNORECASE,
        )
        path_only_pattern = re.compile(
            r"([A-Za-z]:\\+Users\\+[A-Za-z0-9._-]+|/(?:home|Users)/[A-Za-z0-9._-]+|"
            r"gsk_[A-Za-z0-9]{8,}|sk-or-[A-Za-z0-9-]{8,})",
            re.IGNORECASE,
        )
        hits: list[str] = []
        for path in sorted(KIT_ROOT.rglob("*")):
            rel = path.relative_to(KIT_ROOT)
            if any(p in {".git", "__pycache__", ".venv", ".venv-mcp", ".pytest_cache"} for p in rel.parts):
                continue
            if not path.is_file():
                continue
            if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico"}:
                raw_ascii = path.read_bytes().decode("latin-1")
                m = path_only_pattern.search(raw_ascii)
                if m:
                    hits.append(f"{rel.as_posix()}: {m.group(0)}")
                continue
            txt = path.read_text(encoding="utf-8", errors="replace")
            if rel.as_posix() in ("SECURITY_AND_TRUST.md", "panel_v2/tests/test_control_panel_v26.py", "tests/test_bootstrap.py"):
                m = path_only_pattern.search(txt)
            else:
                m = pii_pattern.search(txt)
            if m:
                hits.append(f"{rel.as_posix()}: {m.group(0)}")
        self.assertEqual(hits, [], f"Kit PII / security scan failed: {hits}")

    def test_catalog_and_english_landing_files_valid(self) -> None:
        import re

        catalog = json.loads((KIT_ROOT / "CATALOG.json").read_text(encoding="utf-8"))
        self.assertEqual(len(catalog["bundled_plugins"]), 6)
        self.assertGreaterEqual(len(catalog["recommended_third_party"]), 6)

        # Verify GitHub landing README.md, CATALOG.*, SECURITY_AND_TRUST.md, AGENTS.md, and all plugin.json are English
        cyrillic_re = re.compile(r"[А-Яа-яЁё]")
        english_only_files = [
            KIT_ROOT / "CATALOG.json",
            KIT_ROOT / "CATALOG.md",
            KIT_ROOT / "SECURITY_AND_TRUST.md",
            KIT_ROOT / "LINUX_BOOTSTRAP_AGENT.md",
            KIT_ROOT / "AGENTS.md",
            KIT_ROOT / ".github" / "copilot-instructions.md",
            KIT_ROOT / "panel_v2" / "plugin.json",
        ] + list((KIT_ROOT / "plugins").glob("*/plugin.json"))

        for fp in english_only_files:
            txt = fp.read_text(encoding="utf-8")
            self.assertIsNone(
                cyrillic_re.search(txt),
                f"Unexpected Cyrillic text in English-only file {fp.relative_to(KIT_ROOT)}",
            )

        # README.md should only contain Cyrillic in the single 'Русский' language switcher link
        readme_en = (KIT_ROOT / "README.md").read_text(encoding="utf-8").replace("Русский", "")
        self.assertIsNone(cyrillic_re.search(readme_en), "README.md should be 100% English aside from language badge")
        self.assertTrue((KIT_ROOT / "README.ru.md").is_file(), "Russian user README.ru.md must exist")
        self.assertTrue((KIT_ROOT / "LICENSE").is_file(), "Open-source MIT LICENSE must exist")
        self.assertTrue((KIT_ROOT / ".gitignore").is_file(), "Root .gitignore must exist")
        self.assertTrue((KIT_ROOT / "SECURITY.md").is_file(), "GitHub SECURITY.md must exist")
        self.assertTrue((KIT_ROOT / "CONTRIBUTING.md").is_file(), "GitHub CONTRIBUTING.md must exist")
        self.assertTrue((KIT_ROOT / ".github" / "workflows" / "ci.yml").is_file(), "GitHub Actions CI workflow must exist")
        self.assertTrue((KIT_ROOT / "docs" / "assets" / "hero-proxmox.png").is_file(), "Hero Proxmox screenshot must exist")


if __name__ == "__main__":
    unittest.main()
