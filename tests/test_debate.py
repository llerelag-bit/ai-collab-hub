import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest import mock

import poc_debate
from poc_debate import MAX_TURNS, Debate, build_prompt, TURNS
from providers import BillingSafetyError, MockProvider, Provider, Reply


class FailingProvider(Provider):
    name = "failing"

    def preflight(self):
        raise BillingSafetyError("facturation incertaine")

    def generate(self, system_prompt, prompt):
        raise AssertionError("ne doit jamais être appelé")


class DebateMockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_debate(self):
        providers = {"chatgpt": MockProvider("ChatGPT"), "claude": MockProvider("Claude")}
        debate = Debate("Question test ?", providers, self.tmp.name, "mock")
        debate.preflight()
        debate.run(echo=lambda *a: None)
        return debate, providers

    def test_three_turns_attributed_in_order(self):
        debate, providers = self.run_debate()
        turns = debate.log["turns"]
        self.assertEqual(len(turns), MAX_TURNS)
        self.assertEqual([t["speaker"] for t in turns], ["ChatGPT", "Claude", "ChatGPT"])
        self.assertEqual([t["role"] for t in turns], ["proposition", "critique", "synthese"])
        self.assertEqual(len(providers["chatgpt"].calls), 2)
        self.assertEqual(len(providers["claude"].calls), 1)
        self.assertIn("ChatGPT", turns[0]["text"])
        self.assertIn("Claude", turns[1]["text"])

    def test_answers_are_forwarded(self):
        debate, providers = self.run_debate()
        turns = debate.log["turns"]
        claude_prompt = providers["claude"].calls[0]["prompt"]
        self.assertIn(turns[0]["text"], claude_prompt)
        final_prompt = providers["chatgpt"].calls[1]["prompt"]
        self.assertIn(turns[0]["text"], final_prompt)
        self.assertIn(turns[1]["text"], final_prompt)
        self.assertIn("Question test ?", claude_prompt)

    def test_json_log_saved(self):
        debate, _ = self.run_debate()
        with open(debate.path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["status"], "completed")
        self.assertEqual(data["question"], "Question test ?")
        self.assertEqual(len(data["turns"]), 3)
        self.assertIsNotNone(data["finished_at"])
        self.assertIn("chatgpt", data["preflight"])

    def test_failure_is_logged_and_stops(self):
        class Boom(MockProvider):
            def generate(self, s, p):
                raise poc_debate.ProviderError("panne simulée")
        providers = {"chatgpt": MockProvider("ChatGPT"), "claude": Boom("Claude")}
        debate = Debate("Q", providers, self.tmp.name, "mock")
        with self.assertRaises(poc_debate.ProviderError):
            debate.run(echo=lambda *a: None)
        with open(debate.path, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["status"], "failed")
        self.assertEqual(len(data["turns"]), 1)  # tour 1 conservé
        self.assertIn("panne simulée", data["error"])

    def test_turn_plan_is_fixed(self):
        self.assertEqual(len(TURNS), 3)
        self.assertEqual([t.seat for t in TURNS], ["chatgpt", "claude", "chatgpt"])

    def test_prompt_truncates_huge_turns(self):
        hist = [{"index": 1, "speaker": "ChatGPT", "role": "proposition", "text": "x" * 50_000}]
        prompt = build_prompt("Q", hist, TURNS[1])
        self.assertLess(len(prompt), 20_000)
        self.assertIn("tronqué", prompt)


class MainCliTest(unittest.TestCase):
    def test_main_mock(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            code = poc_debate.main(["--mode", "mock", "--out-dir", tmp])
            files = os.listdir(tmp)
        self.assertEqual(code, 0)
        self.assertEqual(len(files), 1)
        self.assertIn("Tour 3/3", out.getvalue())

    def test_main_real_refused_before_any_model_call(self):
        failing = {"chatgpt": FailingProvider(), "claude": FailingProvider()}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(poc_debate, "make_providers", return_value=failing), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = poc_debate.main(["--mode", "real", "--yes", "--out-dir", tmp])
            with open(os.path.join(tmp, os.listdir(tmp)[0]), encoding="utf-8") as f:
                data = json.load(f)
        self.assertEqual(code, 2)
        self.assertEqual(data["status"], "refused")
        self.assertEqual(data["turns"], [])

    def test_main_check_reports_refusal(self):
        failing = {"chatgpt": FailingProvider(), "claude": FailingProvider()}
        with mock.patch.object(poc_debate, "make_providers", return_value=failing), \
                redirect_stdout(io.StringIO()) as out:
            code = poc_debate.main(["--check"])
        self.assertEqual(code, 2)
        self.assertIn("REFUS", out.getvalue())

    def test_main_real_cancel(self):
        ok = {"chatgpt": MockProvider("ChatGPT"), "claude": MockProvider("Claude")}
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(poc_debate, "make_providers", return_value=ok), \
                mock.patch("builtins.input", return_value="non"), \
                redirect_stdout(io.StringIO()):
            code = poc_debate.main(["--mode", "real", "--out-dir", tmp])
        self.assertEqual(code, 1)
        self.assertEqual(ok["chatgpt"].calls, [])


if __name__ == "__main__":
    unittest.main()
