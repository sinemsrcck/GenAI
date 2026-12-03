"""Tests for evaluation/baseline.py (Zeynep). Mock LLM only."""

import importlib.util
import json
import unittest
from unittest import mock

from evaluation.acceptance import REFERENCE_DIR, load_app, load_task
from evaluation.baseline import BaselineAgent, BaselineError, build_prompt, parse_response, run_baseline

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None


def fake_runner(passed=True):
    runner = mock.Mock()

    def run(files, cases):
        return {"passed": passed, "errors": [],
                "cases": [{"id": c["id"], "criterion_id": c["criterion_id"], "description": c["description"],
                           "status": "passed" if passed else "failed", "message": ""} for c in cases]}
    runner.run.side_effect = run
    return runner


class TestBaselineAgent(unittest.TestCase):
    def setUp(self):
        self.files = load_app(REFERENCE_DIR / "word_counter")
        self.raw = json.dumps({"files": self.files})

    def test_prompt_contains_request(self):
        request = load_task("todo")["request"]
        prompt = build_prompt(request)
        self.assertIn(request, prompt)
        self.assertNotIn("{{", prompt)

    def test_single_call_returns_files(self):
        llm = mock.Mock(return_value=self.raw)
        out = BaselineAgent(llm).run("Build a word counter.")
        llm.assert_called_once()
        self.assertEqual(out["files"], self.files)

    def test_code_fence_tolerated(self):
        self.assertEqual(parse_response("```json\n" + self.raw + "\n```"), self.files)

    def test_bad_outputs(self):
        for raw, part in [("hello", "not valid JSON"), ("[]", "'files' key"),
                          (json.dumps({"files": [{"path": "/etc/x", "content": ""}]}), "files schema"),
                          (json.dumps({"files": [{"path": "a.js", "content": ""}]}), "index.html"),
                          (json.dumps({"files": self.files + self.files[:1]}), "duplicate")]:
            with self.subTest(part=part), self.assertRaises(BaselineError) as ctx:
                parse_response(raw)
            self.assertIn(part, str(ctx.exception))

    def test_llm_error_wrapped(self):
        with self.assertRaises(BaselineError):
            BaselineAgent(mock.Mock(side_effect=TimeoutError("slow"))).run("x")


class TestRunBaseline(unittest.TestCase):
    def test_row_for_good_app(self):
        raw = json.dumps({"files": load_app(REFERENCE_DIR / "todo")})
        clock = mock.Mock(side_effect=[10.0, 12.5])
        row = run_baseline("todo", mock.Mock(return_value=raw), run=2, runner=fake_runner(), clock=clock)
        self.assertEqual((row["system"], row["task_id"], row["run"]), ("single", "todo", 2))
        self.assertTrue(row["passed"])
        self.assertEqual(row["pass_rate"], 1.0)
        self.assertEqual(row["seconds"], 2.5)
        self.assertEqual(row["llm_calls"], 1)
        self.assertGreater(row["est_tokens"], len(raw) // 4)
        self.assertIsNone(row["error"])

    def test_bad_model_answer_scores_zero(self):
        runner = fake_runner()
        row = run_baseline("todo", mock.Mock(return_value="Sorry, I can't."), runner=runner)
        runner.run.assert_not_called()
        self.assertFalse(row["passed"])
        self.assertEqual((row["passed_cases"], row["pass_rate"]), (0, 0.0))
        self.assertIn("not valid JSON", row["error"])

    def test_usage_hook(self):
        raw = json.dumps({"files": load_app(REFERENCE_DIR / "todo")})
        row = run_baseline("todo", mock.Mock(return_value=raw), runner=fake_runner(), usage=lambda: 1234)
        self.assertEqual(row["est_tokens"], 1234)

    @unittest.skipUnless(HAS_PLAYWRIGHT, "Playwright is not installed")
    def test_real_browser(self):
        raw = json.dumps({"files": load_app(REFERENCE_DIR / "tip_calculator")})
        row = run_baseline("tip_calculator", mock.Mock(return_value=raw))
        self.assertTrue(row["passed"], row)


if __name__ == "__main__":
    unittest.main()
