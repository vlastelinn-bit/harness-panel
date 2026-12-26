"""Unit tests for model-escalation-advisor (heuristic, cached Groq/OpenRouter sub-LLM, failover, hook)."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))

import advisor_core  # noqa: E402
import escalation_hook  # noqa: E402


class ModelEscalationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name) / ".gemini"
        (self.home / "secrets").mkdir(parents=True)
        (self.home / "secrets" / "second_opinion_keys.json").write_text(
            json.dumps({"groq": "mock_groq_token", "openrouter": "mock_or_token"}),
            encoding="utf-8",
        )
        self.cache_file = Path(self._tmp.name) / "esc_cache.json"
        self._old_env = {
            k: os.environ.get(k)
            for k in ("AG_GEMINI_HOME", "AG_ESCALATION_CACHE_PATH", "GROQ_API_KEY", "OPENROUTER_API_KEY")
        }
        os.environ["AG_GEMINI_HOME"] = str(self.home)
        os.environ["AG_ESCALATION_CACHE_PATH"] = str(self.cache_file)

    def tearDown(self) -> None:
        for k, v in self._old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self._tmp.cleanup()

    def test_heavy_model_skips_heuristic_and_sub_llm(self) -> None:
        calls: list[str] = []
        res = advisor_core.advise(
            "Спроектируй микросервисную архитектуру с защитой от race condition и миграцией схемы БД",
            "Gemini Neon (Medium)",
            home=self.home,
            provider_caller=lambda *a: calls.append("called"),
        )
        self.assertFalse(res["escalate"])
        self.assertEqual(calls, [])

    def test_light_model_simple_prompt_skips_sub_llm(self) -> None:
        calls: list[str] = []
        res = advisor_core.advise(
            "поправь опечатку в комментарии файла main.py",
            "Gemini Hydrogen (Low)",
            home=self.home,
            provider_caller=lambda *a: calls.append("called"),
        )
        self.assertFalse(res["escalate"])
        self.assertEqual(calls, [])
        self.assertFalse(self.cache_file.exists())

    def test_light_model_obvious_complex_escalates_via_heuristic_without_network(self) -> None:
        calls: list[str] = []
        res = advisor_core.advise(
            "Спроектируй архитектуру плагина и устрани race condition в многопоточном сервере",
            "Gemini Hydrogen (Low)",
            home=self.home,
            provider_caller=lambda *a: calls.append("called"),
        )
        self.assertTrue(res["escalate"])
        self.assertEqual(res["source"], "heuristic")
        self.assertEqual(res["rec_model"], "Gemini Neon (Medium)")
        self.assertEqual(calls, [])

    def test_borderline_prompt_uses_sub_llm_failover_and_hash_only_cache(self) -> None:
        calls: list[str] = []
        borderline_prompt = (
            "Нужно обновить обработчик:\n"
            "- проверить парсер json конфига\n"
            "- добавить проверку кэша в модуле\n"
            "- покрыть тестами unittest"
        )

        def fake_caller(prov: str, _key: str, _model: str, _prompt: str, _timeout: float):
            calls.append(prov)
            if prov == "groq":
                raise TimeoutError("groq timeout")
            return {
                "escalate": True,
                "complexity": "MODERATE",
                "rec_model": "Gemini Carbon (Medium)",
                "reason": "многомодульная логика с кэшем",
            }

        res1 = advisor_core.advise(
            borderline_prompt,
            "Gemini Hydrogen (Low)",
            home=self.home,
            provider_caller=fake_caller,
        )
        self.assertTrue(res1["escalate"])
        self.assertEqual(calls, ["groq", "openrouter"])
        self.assertEqual(res1["rec_model"], "Gemini Carbon (Medium)")
        self.assertFalse(res1["cached"])

        # Privacy check: cache file must NOT contain raw prompt text!
        raw_cache_disk = self.cache_file.read_text(encoding="utf-8")
        self.assertNotIn("обработчик", raw_cache_disk)
        self.assertNotIn("парсер", raw_cache_disk)

        # Second call hits cache with zero network calls!
        res2 = advisor_core.advise(
            borderline_prompt,
            "Gemini Hydrogen (Low)",
            home=self.home,
            provider_caller=fake_caller,
        )
        self.assertTrue(res2["escalate"])
        self.assertTrue(res2["cached"])
        self.assertEqual(len(calls), 2)

    def test_hook_advisory_pause_ack_and_subagent_exemption(self) -> None:
        art = Path(self._tmp.name) / "art"
        complex_prompt = "Спроектируй архитектуру системы и исправь deadlock в потоках"

        # Subagent is always exempt
        sub_out = escalation_hook.build_hook_output(
            {
                "lastUserInput": complex_prompt,
                "modelName": "Gemini Hydrogen (Low)",
                "conversationId": "sub-1",
                "rootConversationId": "root-1",
                "artifactDirectoryPath": str(art),
            },
            home=self.home,
        )
        self.assertEqual(sub_out, {})

        # Advisory mode (default: pause_before_run=False)
        adv_out = escalation_hook.build_hook_output(
            {
                "lastUserInput": complex_prompt,
                "modelName": "Gemini Hydrogen (Low)",
                "conversationId": "root-1",
                "rootConversationId": "root-1",
                "artifactDirectoryPath": str(art),
            },
            state={**advisor_core.DEFAULT_STATE, "pause_before_run": False},
            home=self.home,
        )
        self.assertNotIn("terminationBehavior", adv_out)
        md = adv_out["injectSteps"][0]["systemMessage"]["metadata"]["user_markdown"]
        self.assertIn("Gemini Neon (Medium)", md)

        # Pause mode + ack resume
        pause_out = escalation_hook.build_hook_output(
            {
                "lastUserInput": complex_prompt,
                "modelName": "Gemini Hydrogen (Low)",
                "conversationId": "root-1",
                "rootConversationId": "root-1",
                "artifactDirectoryPath": str(art),
            },
            state={**advisor_core.DEFAULT_STATE, "pause_before_run": True},
            home=self.home,
        )
        self.assertEqual(pause_out.get("terminationBehavior"), "terminate")
        self.assertIn("Gemini Neon (Medium)", pause_out["injectSteps"][0]["errorMessage"]["userMessage"])

        ack_out = escalation_hook.build_hook_output(
            {
                "lastUserInput": "как есть",
                "modelName": "Gemini Hydrogen (Low)",
                "conversationId": "root-1",
                "rootConversationId": "root-1",
                "artifactDirectoryPath": str(art),
            },
            state={**advisor_core.DEFAULT_STATE, "pause_before_run": True},
            home=self.home,
        )
        self.assertNotIn("terminationBehavior", ack_out)
        self.assertIn("continue on the current lightweight model", ack_out["injectSteps"][0]["systemMessage"]["systemMessage"])


if __name__ == "__main__":
    unittest.main()
