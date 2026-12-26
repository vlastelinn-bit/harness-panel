"""Unit tests for Smart Router v2 (pre-flight, lock guard, config). Run:
python -m unittest discover -s tests -v   (from the smart-router plugin dir)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import config_state  # noqa: E402
import preflight  # noqa: E402
import triage_hook  # noqa: E402

BASE_STATE = dict(config_state.DEFAULT_STATE)
ALL_ON = {p: True for p in preflight.HEAVY_PLUGINS}
ALL_ON.update({"context-memory": True, "second-opinion": True})


def payload(text, model="claude-opus-5-5-medium", art=None, conv="c1", root=None, inv=0):
    return {
        "lastUserInput": text,
        "modelName": model,
        "conversationId": conv,
        "rootConversationId": root or conv,
        "artifactDirectoryPath": art or "",
        "invocationNum": inv,
    }


class ClassifyTests(unittest.TestCase):
    def test_regressions(self):
        c = preflight.classify
        self.assertEqual(c("привет"), "TRIVIAL")
        self.assertEqual(c("рецепт блинов на молоке"), "TRIVIAL")
        self.assertEqual(c("сделай рефакторинг модуля авторизации"), "DEEP")
        self.assertEqual(c("подключись по ssh к серверу и перезапусти nginx"), "CRITICAL")
        self.assertEqual(c("drop table users"), "CRITICAL")
        self.assertEqual(c("поправь опечатку в README файле"), "STANDARD")
        self.assertEqual(c(""), "STANDARD")

    def test_long_simple_question_not_deep(self):
        text = "Подскажи пожалуйста, как в python файле " + "очень " * 120 + "просто вывести строку?"
        self.assertGreaterEqual(len(text), 450)
        self.assertEqual(preflight.classify(text), "STANDARD")

    def test_long_structured_spec_is_deep(self):
        text = "Нужно сделать скрипт:\n" + "\n".join(f"- пункт {i}: файл, api, json, сервер" for i in range(8)) + "\n" + "x" * 300
        self.assertEqual(preflight.classify(text), "DEEP")

    def test_needs(self):
        self.assertIn("browser", preflight.detect_needs("открой localhost:3000 в браузере"))
        self.assertIn("desktop", preflight.detect_needs("кликни на рабочем столе по иконке"))
        self.assertEqual(preflight.detect_needs("привет"), [])

    def test_ack(self):
        for s in ("как есть", "!go", "Продолжай", "continue", "keep as is"):
            self.assertTrue(preflight.is_ack(s), s)
        for s in ("", "как есть " + "x" * 100, "привет"):
            self.assertFalse(preflight.is_ack(s), s)


class ModelTests(unittest.TestCase):
    def test_parse(self):
        p = preflight.parse_model
        self.assertEqual((p("claude-opus-5-5-medium")["family"], p("claude-opus-5-5-medium")["effort"]), (3, 2))
        self.assertEqual(p("gemini-4-hydrogen-low")["family"], 1)
        self.assertEqual(p("gemini-2.5-flash-lite")["family"], 1)
        self.assertEqual(p("gemini-2.5-flash")["family"], 2)
        self.assertEqual(p("gemini-3-pro-high")["family"], 3)
        self.assertEqual(p("gemini-3-pro-high")["effort"], 3)
        self.assertEqual(p("gemini-4-neon-extra")["effort"], 4)
        self.assertTrue(p("orchestrator")["orchestrator"])
        self.assertIsNone(p("")["family"])
        self.assertIsNone(p("weird-model")["effort"])

    def test_fit(self):
        f = preflight.assess_fit
        p = preflight.parse_model
        self.assertEqual(f("TRIVIAL", p("claude-opus-5-5-medium")), "overkill")
        self.assertEqual(f("TRIVIAL", p("gemini-4-hydrogen-low")), "ok")
        self.assertEqual(f("TRIVIAL", p("gemini-4-carbon-high")), "overkill")
        self.assertEqual(f("STANDARD", p("gemini-4-neon-medium")), "ok")
        self.assertEqual(f("STANDARD", p("gemini-4-neon-high")), "overkill")
        self.assertEqual(f("STANDARD", p("orchestrator")), "overkill")
        self.assertEqual(f("DEEP", p("gemini-4-hydrogen-medium")), "underkill")
        self.assertEqual(f("DEEP", p("gemini-4-neon-high")), "ok")
        self.assertEqual(f("CRITICAL", p("unknown")), "ok")

    def test_merge_and_recommend(self):
        l2 = {"tier": "TRIVIAL", "rec_model": "Hydrogen", "rec_effort": "Low"}
        self.assertEqual(preflight.merge_tiers("CRITICAL", l2), "CRITICAL")
        self.assertEqual(preflight.merge_tiers("DEEP", l2), "TRIVIAL")
        self.assertEqual(preflight.merge_tiers("STANDARD", None), "STANDARD")
        self.assertEqual(preflight.recommend("DEEP"), ("Neon", "Medium"))
        self.assertEqual(preflight.recommend("TRIVIAL", l2), ("Hydrogen", "Low"))

    def test_sanitize_l2(self):
        s = preflight.sanitize_l2
        self.assertIsNone(s({"tier": "bogus"}))
        self.assertIsNone(s(None))
        r = s({"tier": "deep", "rec_model": "neon", "rec_effort": "HIGH", "need_mcp": ["browser", "evil"], "reason": "x" * 500})
        self.assertEqual(r["tier"], "DEEP")
        self.assertEqual(r["rec_model"], "Neon")
        self.assertEqual(r["rec_effort"], "High")
        self.assertEqual(r["need_mcp"], ["browser"])
        self.assertLessEqual(len(r["reason"]), 120)
        self.assertEqual(preflight._extract_json('noise {"tier":"TRIVIAL"} tail'), {"tier": "TRIVIAL"})

    def test_l2_no_keys_fail_open(self):
        old = os.environ.get("AG_GEMINI_HOME")
        with tempfile.TemporaryDirectory() as d:
            os.environ["AG_GEMINI_HOME"] = d
            os.environ.pop("GROQ_API_KEY", None)
            os.environ.pop("OPENROUTER_API_KEY", None)
            try:
                self.assertIsNone(preflight.l2_classify("hello world question", {"local_llm_fallback": False}))
            finally:
                if old is None:
                    os.environ.pop("AG_GEMINI_HOME", None)
                else:
                    os.environ["AG_GEMINI_HOME"] = old


class PluginTests(unittest.TestCase):
    def test_enabled_plugins_reads_config(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            for n in ("superpowers", "graphify", "context-memory"):
                (base / "config" / "plugins" / n).mkdir(parents=True)
            (base / "config" / "config.json").write_text(
                json.dumps({"plugins": {"graphify": {"enabled": False}, "context-memory": {"enabled": True}}}), encoding="utf-8"
            )
            res = preflight.enabled_plugins(base)
            self.assertEqual(res, {"superpowers": True, "graphify": False, "context-memory": True})

    def test_advice(self):
        a = preflight.plugin_advice("economy", ALL_ON, [], "TRIVIAL")
        self.assertIn("superpowers", a["extra"])
        a = preflight.plugin_advice("marathon", ALL_ON, [], "TRIVIAL")
        self.assertEqual(a["extra"], ["ponytail"])
        a = preflight.plugin_advice("economy", {"chrome-devtools-plugin": False}, ["browser"], "DEEP")
        self.assertEqual(a["missing"], ["chrome-devtools-plugin"])
        self.assertEqual(a["extra"], [])


class HookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.art = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def run_br(self, text, model="claude-opus-5-5-medium", state=None, **kw):
        st = dict(BASE_STATE, **(state or {}))
        l2_fn = kw.pop("l2_fn", lambda t, s: None)
        return triage_hook.build_result(payload(text, model=model, art=self.art, **kw), st, enabled=ALL_ON, l2_fn=l2_fn)

    def assert_schema(self, res):
        self.assertTrue(set(res) <= {"injectSteps", "terminationBehavior"}, res)
        for step in res.get("injectSteps", []):
            self.assertEqual(len(step), 1)
            key = next(iter(step))
            self.assertIn(key, ("systemMessage", "errorMessage", "userMessage"))
            if key == "systemMessage":
                self.assertIsInstance(step[key]["systemMessage"], str)
                self.assertTrue(set(step[key]) <= {"systemMessage", "metadata"})
            if key == "errorMessage":
                self.assertIsInstance(step[key]["userMessage"], str)

    def test_lock_then_ack_then_no_relock(self):
        res = self.run_br("привет")
        self.assert_schema(res)
        self.assertEqual(res.get("terminationBehavior"), "terminate")
        msg = res["injectSteps"][0]["errorMessage"]["userMessage"]
        self.assertIn("TRIVIAL", msg)
        self.assertIn("Hydrogen / Low", msg)
        self.assertIn("claude-opus-5-5-medium", msg)
        self.assertLessEqual(len(msg.splitlines()), 3)
        guard = json.loads((Path(self.art) / "scratch" / triage_hook.GUARD_FILE).read_text(encoding="utf-8"))
        self.assertEqual(guard["state"], "blocked")

        res2 = self.run_br("как есть")
        self.assert_schema(res2)
        self.assertNotIn("terminationBehavior", res2)
        self.assertIn("CONTINUE", res2["injectSteps"][0]["systemMessage"]["systemMessage"])
        guard = json.loads((Path(self.art) / "scratch" / triage_hook.GUARD_FILE).read_text(encoding="utf-8"))
        self.assertEqual(guard["state"], "acked")

        res3 = self.run_br("спасибо")
        self.assert_schema(res3)
        self.assertNotIn("terminationBehavior", res3)
        badge = res3["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
        self.assertIn("Рекомендую: Hydrogen / Low", badge)

    def test_lock_disabled_badge_only(self):
        res = self.run_br("привет", state={"overkill_lock": False})
        self.assert_schema(res)
        self.assertNotIn("terminationBehavior", res)
        self.assertFalse((Path(self.art) / "scratch" / triage_hook.GUARD_FILE).exists())

    def test_go_prefix_bypasses_lock(self):
        res = self.run_br("!go привет")
        self.assertNotIn("terminationBehavior", res)

    def test_light_model_trivial_no_lock(self):
        res = self.run_br("привет", model="gemini-4-hydrogen-low", state={"plugin_profile": "marathon"})
        self.assert_schema(res)
        self.assertNotIn("terminationBehavior", res)
        self.assertIn("TRIVIAL", res["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_subagent_never_blocked(self):
        res = self.run_br("привет", conv="sub", root="parent")
        self.assertEqual(res, {})
        res = self.run_br("rm -rf / on prod server", conv="sub", root="parent")
        self.assert_schema(res)
        self.assertIn("CRITICAL", res["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertNotIn("metadata", res["injectSteps"][0]["systemMessage"])

    def test_deep_light_model_no_pro(self):
        res = self.run_br("сделай рефакторинг архитектуры плагина", model="gemini-4-hydrogen-medium")
        self.assert_schema(res)
        sm = res["injectSteps"][0]["systemMessage"]
        self.assertIn("ask_critic", sm["systemMessage"])
        self.assertIn("Do NOT call invoke_subagent", sm["systemMessage"])
        self.assertIn("Neon / Medium", sm["metadata"]["user_markdown"])

    def test_critical_never_downgraded_or_blocked(self):
        called = []
        res = self.run_br("подключись по ssh к прод серверу", l2_fn=lambda t, s: called.append(1))
        self.assert_schema(res)
        self.assertNotIn("terminationBehavior", res)
        self.assertIn("CRITICAL", res["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertNotIn("Model='pro')", res["injectSteps"][0]["systemMessage"]["systemMessage"].replace("Never use invoke_subagent Model='pro'", ""))

    def test_l2_used_only_when_enabled(self):
        calls = []

        def fake(t, s):
            calls.append(t)
            return {"tier": "DEEP", "rec_model": "Neon", "rec_effort": "High", "need_mcp": ["browser"], "block_heavy": False, "reason": "multi-file work", "provider": "groq"}

        self.run_br("поправь опечатку в README файле", l2_fn=fake)
        self.assertEqual(calls, [])
        res = self.run_br("поправь опечатку в README файле", state={"preflight_ai": True}, l2_fn=fake)
        self.assertEqual(len(calls), 1)
        self.assert_schema(res)
        md = res["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
        self.assertIn("Pre-Flight (groq)", md)
        self.assertIn("DEEP", res["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_l2_exception_fail_open(self):
        def boom(t, s):
            raise RuntimeError("x")

        res = self.run_br("поправь опечатку в README файле", model="gemini-4-carbon-low", state={"preflight_ai": True, "plugin_profile": "marathon", "show_badge": False}, l2_fn=boom)
        self.assertEqual(res, {})
        res_badge = self.run_br("поправь опечатку в README файле", model="gemini-4-carbon-low", state={"preflight_ai": True, "plugin_profile": "marathon", "show_badge": True}, l2_fn=boom)
        self.assert_schema(res_badge)
        md = res_badge["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
        self.assertIn("`STANDARD`", md)
        self.assertIn("`marathon`", md)

    def test_standard_shows_tier_and_profile_when_badge_on(self):
        res = self.run_br("поправь опечатку в README файле", model="gemini-4-carbon-low", state={"plugin_profile": "marathon"})
        self.assert_schema(res)
        sm = res["injectSteps"][0]["systemMessage"]
        self.assertEqual(sm["systemMessage"], "")
        self.assertIn("`STANDARD`", sm["metadata"]["user_markdown"])
        self.assertIn("профиль `marathon`", sm["metadata"]["user_markdown"])

    def test_badge_off(self):
        res = self.run_br("поправь опечатку в README файле", model="gemini-4-carbon-low", state={"show_badge": False})
        self.assertEqual(res, {})
        res_deep = self.run_br("сделай рефакторинг модуля авторизации", model="gemini-4-neon-medium", state={"show_badge": False})
        self.assert_schema(res_deep)
        self.assertNotIn("metadata", res_deep["injectSteps"][0]["systemMessage"])

    def test_no_artifact_dir_still_works(self):
        st = dict(BASE_STATE)
        res = triage_hook.build_result(payload("привет", art=""), st, enabled=ALL_ON, l2_fn=lambda t, s: None)
        self.assertEqual(res.get("terminationBehavior"), "terminate")


class HookProcessTests(unittest.TestCase):
    def run_hook(self, stdin: str) -> dict:
        proc = subprocess.run(
            [sys.executable, str(SCRIPTS / "triage_hook.py")],
            input=stdin.encode("utf-8"),
            capture_output=True,
            timeout=20,
            cwd=str(SCRIPTS.parent),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout.decode("utf-8"))

    def test_non_first_invocation_noop(self):
        self.assertEqual(self.run_hook(json.dumps(payload("привет", inv=3))), {})

    def test_garbage_input(self):
        self.assertEqual(self.run_hook("not json"), {})
        self.assertEqual(self.run_hook("[1,2]"), {})
        self.assertEqual(self.run_hook(json.dumps({"invocationNum": "abc"})), {})


class ConfigTests(unittest.TestCase):
    def test_normalize(self):
        n = config_state.normalize_state
        s = n({"plugin_profile": "ui", "preflight_ai": True, "overkill_lock": "yes", "preflight_groq_model": "bad model; rm"})
        self.assertEqual(s["plugin_profile"], "ui")
        self.assertTrue(s["preflight_ai"])
        self.assertTrue(s["overkill_lock"])  # non-bool ignored -> default
        self.assertEqual(s["preflight_groq_model"], "openai/gpt-oss-20b")
        self.assertEqual(n({"plugin_profile": "hacker"})["plugin_profile"], "standard")
        self.assertFalse(n(None)["preflight_ai"])

    def test_toggle_cli(self):
        with tempfile.TemporaryDirectory() as d:
            gem = str(Path(d) / ".gemini")
            env = dict(os.environ, USERPROFILE=d, HOME=d, AG_GEMINI_HOME=gem)
            def run(cmd):
                p = subprocess.run([sys.executable, str(SCRIPTS / "toggle.py"), cmd], capture_output=True, env=env, timeout=20)
                return p.returncode, (json.loads(p.stdout.decode("utf-8")) if p.stdout else {})
            rc, out = run("status")
            self.assertEqual(rc, 0)
            self.assertTrue(out["show_badge"])
            self.assertTrue(Path(out["state_path"]).is_file())
            rc, out = run("badge-off")
            self.assertEqual(rc, 0)
            self.assertFalse(out["show_badge"])
            rc, out = run("badge-on")
            self.assertEqual(rc, 0)
            self.assertTrue(out["show_badge"])
            rc, out = run("lock-off")
            self.assertEqual(rc, 0)
            self.assertFalse(out["overkill_lock"])
            self.assertTrue(out["state_path"].startswith(d))
            rc, out = run("profile-economy")
            self.assertEqual(out["plugin_profile"], "economy")
            rc, out = run("preflight-on")
            self.assertTrue(out["preflight_ai"])
            self.assertFalse(out["overkill_lock"])
            rc, out = run("profile-nope")
            self.assertEqual(rc, 1)

    def test_load_state_backfills_missing_show_badge_atomically(self):
        with tempfile.TemporaryDirectory() as d:
            sp = Path(d) / "state.json"
            sp.write_text(json.dumps({"auto_routing": True}), encoding="utf-8")
            loaded = config_state.load_state(sp)
            self.assertTrue(loaded["show_badge"])
            on_disk = json.loads(sp.read_text(encoding="utf-8"))
            self.assertIs(on_disk.get("show_badge"), True)
            self.assertEqual(list(Path(d).glob(".sr_*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
