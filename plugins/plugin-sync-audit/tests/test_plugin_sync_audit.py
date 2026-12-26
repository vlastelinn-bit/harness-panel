"""Unit tests for plugin-sync-audit (manifest SHA-256, hashtag whitelist, diff, apply/keep version guard)."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import sync_audit  # noqa: E402


def _make_plugin(root: Path, name: str, version: str = "1.0.0", skill: str = "", hook_cmd: str = "") -> Path:
    pdir = root / name
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "plugin.json").write_text(
        json.dumps({"name": name, "displayName": name.title(), "version": version}),
        encoding="utf-8",
    )
    if skill:
        sdir = pdir / "skills" / skill
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SKILL.md").write_text(f"---\nname: {skill}\n---\nSkill body\n", encoding="utf-8")
    if hook_cmd:
        (pdir / "hooks.json").write_text(
            json.dumps({"main-hook": {"PreInvocation": [{"type": "command", "command": hook_cmd}]}}),
            encoding="utf-8",
        )
    return pdir


class HashtagWhitelistTests(unittest.TestCase):
    def test_strict_whitelist_and_formats(self) -> None:
        sample = (
            "Запись журнала:\n"
            "- #used(smart-router, основной роутер)\n"
            "- #unused(mobbin, не открывали 2 недели)\n"
            "- #added_with(plugin-sync-audit, v1.0.0, синхронизация 2 ПК)\n"
            "- #replaced_by(legacy-router -> smart-router, Pre-Flight v2)\n"
            "- #removed(dead-plugin, устарел, pull=yes)\n"
            "- #removed(legacy-addon, локальная пауза, pull=no)\n"
            "- #hacked(rm -rf /) #unknown_tag(foo, bar)\n"
        )
        res = sync_audit.parse_hashtags_text(sample, source="journal-PC1.txt")
        self.assertEqual(res["ignored_unknown_count"], 2)
        tags = res["tags"]
        self.assertEqual(len(tags), 6)
        by_tag = {(t["tag"], t["target"]): t for t in tags}

        self.assertEqual(by_tag[("used", "smart-router")]["reason"], "основной роутер")
        self.assertEqual(by_tag[("unused", "mobbin")]["reason"], "не открывали 2 недели")
        self.assertEqual(by_tag[("added_with", "plugin-sync-audit")]["reason"], "v1.0.0, синхронизация 2 ПК")
        self.assertEqual(by_tag[("replaced_by", "legacy-router")]["replacement"], "smart-router")
        self.assertEqual(by_tag[("removed", "dead-plugin")]["pull"], "yes")
        self.assertEqual(by_tag[("removed", "legacy-addon")]["pull"], "no")

    def test_removed_defaults_to_pull_no_when_unspecified(self) -> None:
        res = sync_audit.parse_hashtags_text("#removed(local-exp, тест)")
        self.assertEqual(res["tags"][0]["pull"], "no")


class CrossPcHashTests(unittest.TestCase):
    def test_crlf_and_user_paths_produce_identical_sha256(self) -> None:
        with tempfile.TemporaryDirectory() as d1, tempfile.TemporaryDirectory() as d2:
            p1 = Path(d1) / "hooks.json"
            p2 = Path(d2) / "hooks.json"
            sep = "\\\\"
            win_u = f"C:{sep}Users{sep}"
            posix_h = "/" + "home" + "/"
            p1.write_bytes(
                f'{{"h": "{win_u}Alice{sep}AppData{sep}Local{sep}Programs{sep}Python{sep}Python312{sep}python.exe {win_u}Alice{sep}.gemini{sep}config{sep}plugins{sep}x{sep}run.py"}}\r\n'.encode("utf-8")
            )
            p2.write_bytes(
                f'{{"h": "{win_u}Bob{sep}AppData{sep}Local{sep}Programs{sep}Python{sep}Python313{sep}python.exe {posix_h}bob/.gemini{sep}config{sep}plugins{sep}x{sep}run.py"}}\n'.encode("utf-8")
            )
            self.assertEqual(sync_audit.hash_file(p1), sync_audit.hash_file(p2))


class AuditAndApplyWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / ".gemini"
        (self.home / "config" / "plugins").mkdir(parents=True)
        (self.home / "sync-repo" / "plugins").mkdir(parents=True)
        (self.home / "memory" / "journals").mkdir(parents=True)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_full_diff_keep_and_version_checked_apply(self) -> None:
        local_p = self.home / "config" / "plugins"
        sync_p = self.home / "sync-repo" / "plugins"

        # Local PC currently has: core-a v1.0.0, dead-yes v1.0.0, keep-no v1.0.0, old-mod v1.0.0
        _make_plugin(local_p, "core-a", version="1.0.0", skill="sk-a")
        _make_plugin(local_p, "dead-yes", version="1.0.0")
        _make_plugin(local_p, "keep-no", version="1.0.0")
        _make_plugin(local_p, "old-mod", version="1.0.0")

        # Cloud sync-repo assembly has: core-a v1.1.0 (updated skill), new-mod v2.0.0 (replaces old-mod), brand-new v1.0.0
        _make_plugin(sync_p, "core-a", version="1.1.0", skill="sk-a-v2")
        _make_plugin(sync_p, "new-mod", version="2.0.0", hook_cmd="python hook.py")
        _make_plugin(sync_p, "brand-new", version="1.0.0")

        # Write cloud manifest representing the second PC's pushed assembly
        cloud_Plugins_inv = {
            name: sync_audit._scan_one_plugin(sync_p / name, in_sync_bundle=True)
            for name in ("core-a", "new-mod", "brand-new")
        }
        manifest = {
            "schema_version": 1,
            "manifest_version": "2026.12.23.1",
            "generated_at": "2026-12-23T18:00:00Z",
            "source_device": "PC-CLOUD",
            "plugins": cloud_Plugins_inv,
            "standalone_skills": {},
            "standalone_hooks": {"present": False, "sha256": "", "names": []},
            "tag_ledger": [
                "#added_with(brand-new, control-panel v2.4)",
            ],
        }
        manifest["bundle_sha256"] = sync_audit.compute_bundle_sha256(manifest)
        (self.home / "sync-repo" / "plugins_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

        # Device journal with whitelisted hashtags
        (self.home / "memory" / "journals" / "journal-PC-CLOUD.txt").write_text(
            "[2026-12-23 18:00] Обновление плагинов\n"
            "- #replaced_by(old-mod -> new-mod, переход на новый хук)\n"
            "- #removed(old-mod, заменён, pull=yes)\n"
            "- #removed(dead-yes, больше не нужен, pull=yes)\n"
            "- #removed(keep-no, убран только на ноутбуке, pull=no)\n"
            "- #used(core-a, ядро)\n",
            encoding="utf-8",
        )

        audit = sync_audit.run_audit(self.home, pull_cloud=False)
        self.assertEqual(audit["sync_status"], "out_of_sync")
        self.assertEqual(audit["manifest_version"], "2026.12.23.1")
        self.assertTrue(audit["integrity_ok"])

        by_name = {c["name"]: c for c in audit["changes"]}
        self.assertEqual(by_name["brand-new"]["kind"], "added")
        self.assertEqual(by_name["brand-new"]["pull_action"], "install")
        self.assertEqual(by_name["core-a"]["kind"], "updated")
        self.assertIn("v1.0.0 -> v1.1.0", by_name["core-a"]["reason"])
        self.assertEqual(by_name["old-mod"]["kind"], "replaced")
        self.assertEqual(by_name["old-mod"]["replaced_by"], "new-mod")
        self.assertEqual(by_name["old-mod"]["pull_action"], "remove")
        self.assertEqual(by_name["dead-yes"]["kind"], "removed")
        self.assertEqual(by_name["dead-yes"]["pull_action"], "remove")
        self.assertEqual(by_name["keep-no"]["kind"], "removed")
        self.assertEqual(by_name["keep-no"]["pull_action"], "keep_local")

        # 1. Test KEEP CURRENT assembly (no plugin directories modified!)
        keep_res = sync_audit.keep_current_assembly("2026.12.23.1", home=self.home)
        self.assertTrue(keep_res["ok"])
        self.assertEqual(keep_res["audit"]["sync_status"], "kept_local")
        self.assertFalse((local_p / "brand-new").exists())
        self.assertTrue((local_p / "dead-yes").exists())

        # 2. Test VERSION MISMATCH protection before apply
        with self.assertRaises(sync_audit.ManifestVersionMismatchError):
            sync_audit.apply_manifest_update("2026.12.22.9", home=self.home)

        # 3. Test APPLY with matching expected_manifest_version
        app_res = sync_audit.apply_manifest_update(
            "2026.12.23.1",
            expected_bundle_sha256=manifest["bundle_sha256"],
            home=self.home,
        )
        self.assertTrue(app_res["ok"])
        self.assertIn("brand-new", app_res["applied"])
        self.assertIn("core-a", app_res["applied"])
        self.assertIn("new-mod", app_res["applied"])
        self.assertIn("dead-yes", app_res["removed"])
        self.assertIn("old-mod", app_res["removed"])

        # Verify disk results + pull=no preservation + backup creation
        self.assertTrue((local_p / "brand-new" / "plugin.json").is_file())
        self.assertTrue((local_p / "new-mod" / "plugin.json").is_file())
        self.assertFalse((local_p / "dead-yes").exists())
        self.assertFalse((local_p / "old-mod").exists())
        self.assertTrue((local_p / "keep-no" / "plugin.json").is_file())
        self.assertTrue(Path(app_res["backup_dir"]).is_dir())

        # Post-apply status: only keep-no remains as pull=no removed/kept, and if we check core-a it's unchanged
        after = app_res["audit"]
        after_names = {c["name"] for c in after["changes"]}
        self.assertNotIn("brand-new", after_names)
        self.assertNotIn("core-a", after_names)
        self.assertNotIn("new-mod", after_names)

    def test_downgrade_guard_marks_local_newer_and_blocks_accidental_rollback(self) -> None:
        local_p = self.home / "config" / "plugins"
        sync_p = self.home / "sync-repo" / "plugins"

        _make_plugin(local_p, "control-panel", version="2.5.0")
        (local_p / "control-panel" / "local_llm.py").write_text("# v2.5.0 local_llm\n", encoding="utf-8")
        _make_plugin(sync_p, "control-panel", version="2.4.0")

        cloud_inv = {
            "control-panel": sync_audit._scan_one_plugin(sync_p / "control-panel", in_sync_bundle=True)
        }
        manifest = {
            "schema_version": 1,
            "manifest_version": "2026.12.23.1",
            "generated_at": "2026-12-23T20:00:00Z",
            "source_device": "PC-OLD",
            "plugins": cloud_inv,
            "standalone_skills": {},
            "standalone_hooks": {"present": False, "sha256": "", "names": []},
            "tag_ledger": [],
        }
        manifest["bundle_sha256"] = sync_audit.compute_bundle_sha256(manifest)
        (self.home / "sync-repo" / "plugins_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

        audit = sync_audit.run_audit(self.home, pull_cloud=False)
        self.assertEqual(audit["sync_status"], "local_newer")
        self.assertEqual(audit["counts"].get("local_newer"), 1)
        self.assertEqual(audit["counts"].get("updated"), 0)

        by_name = {c["name"]: c for c in audit["changes"]}
        self.assertEqual(by_name["control-panel"]["kind"], "local_newer")
        self.assertEqual(by_name["control-panel"]["pull_action"], "keep_local")

        # Default apply MUST NOT downgrade local v2.5.0 -> v2.4.0
        res = sync_audit.apply_manifest_update("2026.12.23.1", home=self.home)
        self.assertTrue(res["ok"])
        self.assertNotIn("control-panel", res["applied"])
        self.assertIn("control-panel", res.get("skipped_downgrade", []))
        saved_manifest = json.loads((local_p / "control-panel" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(saved_manifest["version"], "2.5.0")
        self.assertTrue((local_p / "control-panel" / "local_llm.py").is_file())

    def test_mixed_local_newer_and_companion_sha_diff_sets_local_newer_status(self) -> None:
        local_p = self.home / "config" / "plugins"
        sync_p = self.home / "sync-repo" / "plugins"

        _make_plugin(local_p, "control-panel", version="2.6.0")
        _make_plugin(local_p, "second-opinion", version="1.0.0")
        (local_p / "second-opinion" / "extra.py").write_text("# local fallback\n", encoding="utf-8")

        _make_plugin(sync_p, "control-panel", version="2.4.0")
        _make_plugin(sync_p, "second-opinion", version="1.0.0")

        cloud_inv = {
            n: sync_audit._scan_one_plugin(sync_p / n, in_sync_bundle=True)
            for n in ("control-panel", "second-opinion")
        }
        manifest = {
            "schema_version": 1,
            "manifest_version": "2026.12.23.2",
            "generated_at": "2026-12-23T20:00:00Z",
            "source_device": "PC-OLD",
            "plugins": cloud_inv,
            "standalone_skills": {},
            "standalone_hooks": {"present": False, "sha256": "", "names": []},
            "tag_ledger": [],
        }
        manifest["bundle_sha256"] = sync_audit.compute_bundle_sha256(manifest)
        (self.home / "sync-repo" / "plugins_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8"
        )

        audit = sync_audit.run_audit(self.home, pull_cloud=False)
        self.assertEqual(audit["sync_status"], "local_newer")

    def test_copy_clean_tree_never_leaves_destination_empty_when_directory_locked(self) -> None:
        from unittest import mock

        src = self.home / "sync-repo" / "plugins" / "second-opinion"
        dst = self.home / "config" / "plugins" / "second-opinion"
        _make_plugin(src, "v2", version="1.2.0")
        src_plugin = src / "v2"
        (src_plugin / "server.py").write_text("VERSION = '1.2.0'\n", encoding="utf-8")

        dst.mkdir(parents=True, exist_ok=True)
        (dst / "plugin.json").write_text(json.dumps({"name": "second-opinion", "version": "1.1.0"}), encoding="utf-8")
        (dst / "server.py").write_text("VERSION = '1.1.0'\n", encoding="utf-8")
        (dst / "obsolete.txt").write_text("old\n", encoding="utf-8")

        orig_rmtree = sync_audit.shutil.rmtree
        orig_replace = sync_audit.os.replace

        def _win_locked_rmtree(path: str | Path, *args: object, **kwargs: object) -> None:
            p = Path(path)
            if p == dst:
                # Simulate Windows rmtree deleting unlocked files then failing on locked CWD handle
                for child in list(p.glob("*")):
                    if child.is_file():
                        child.unlink()
                raise PermissionError("[WinError 32] The process cannot access the directory because it is in use")
            return orig_rmtree(path, *args, **kwargs)  # type: ignore[arg-type]

        def _locked_dir_replace(a: str | Path, b: str | Path) -> None:
            if Path(b) == dst or Path(a) == dst:
                raise PermissionError("[WinError 5] Directory handle in use by MCP process")
            return orig_replace(a, b)

        with (
            mock.patch.object(sync_audit.shutil, "rmtree", side_effect=_win_locked_rmtree),
            mock.patch.object(sync_audit.os, "replace", side_effect=_locked_dir_replace),
        ):
            sync_audit._copy_clean_tree(src_plugin, dst)

        self.assertTrue((dst / "plugin.json").is_file())
        self.assertTrue((dst / "server.py").is_file())
        self.assertIn("1.2.0", (dst / "server.py").read_text(encoding="utf-8"))
        self.assertFalse((dst / "obsolete.txt").exists())


if __name__ == "__main__":
    unittest.main()
