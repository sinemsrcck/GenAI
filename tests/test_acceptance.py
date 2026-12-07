"""Tests for evaluation/acceptance (Zeynep).

The task-definition checks need no browser. The reference-app checks launch real headless
Chromium through testing/runner.py and are skipped when Playwright is not installed.
"""

import importlib.util
import json
import unittest
from unittest import mock

from evaluation.acceptance import (
    REFERENCE_DIR,
    TASKS_DIR,
    AcceptanceError,
    list_tasks,
    load_app,
    load_task,
    run_acceptance,
)

HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None


class TestTaskDefinitions(unittest.TestCase):
    def test_three_tasks(self):
        self.assertEqual(list_tasks(), ["tip_calculator", "todo", "word_counter"])

    def test_every_task_loads(self):
        for task_id in list_tasks():
            with self.subTest(task=task_id):
                task = load_task(task_id)
                self.assertGreaterEqual(len(task["cases"]), 5)
                self.assertTrue((REFERENCE_DIR / task_id / "index.html").is_file())

    def test_unknown_task(self):
        with self.assertRaises(AcceptanceError):
            load_task("chess")

    def test_bad_task_is_rejected(self):
        task = json.loads((TASKS_DIR / "todo.json").read_text(encoding="utf-8"))
        task["cases"][0]["steps"][0]["test_id"] = "not-in-request"
        with mock.patch("evaluation.acceptance.Path.read_text", return_value=json.dumps(task)):
            with self.assertRaises(AcceptanceError) as ctx:
                load_task("todo")
        self.assertIn("unknown test id 'not-in-request'", str(ctx.exception))

    def test_scoring_with_fake_runner(self):
        task = load_task("word_counter")
        failing = task["cases"][1]["id"]  # WC-2, criterion C-2 (its only case)
        report = {"passed": False, "errors": [],
                  "cases": [{"id": c["id"], "criterion_id": c["criterion_id"], "description": c["description"],
                             "status": "failed" if c["id"] == failing else "passed", "message": ""}
                            for c in task["cases"]]}
        runner = mock.Mock()
        runner.run.return_value = report
        result = run_acceptance("word_counter", [{"path": "index.html", "content": ""}], runner=runner)
        self.assertFalse(result["passed"])
        self.assertEqual(result["passed_cases"], len(task["cases"]) - 1)
        self.assertEqual(result["criteria_met"], result["total_criteria"] - 1)
        self.assertIsNone(result["error"])

    def test_broken_app_scores_zero(self):
        runner = mock.Mock()
        runner.run.side_effect = RuntimeError("browser did not start")
        result = run_acceptance("todo", [], runner=runner)
        self.assertEqual((result["passed"], result["pass_rate"]), (False, 0.0))
        self.assertIn("browser did not start", result["error"])


@unittest.skipUnless(HAS_PLAYWRIGHT, "Playwright is not installed")
class TestReferenceApps(unittest.TestCase):
    """REAL BROWSER: every reference app must pass every case of its task."""

    def assert_reference_passes(self, task_id):
        result = run_acceptance(task_id, load_app(REFERENCE_DIR / task_id))
        self.assertIsNone(result["error"], f"{task_id}: acceptance run failed: {result['error']}")
        report = result["test_report"]
        failed = [f"{c['id']}: {c['message']}" for c in report["cases"] if c["status"] == "failed"]
        self.assertEqual(failed, [], f"{task_id}: failed cases {failed}; runner errors {report.get('errors')}")

    def test_todo_reference(self):
        self.assert_reference_passes("todo")

    def test_tip_calculator_reference(self):
        self.assert_reference_passes("tip_calculator")

    def test_word_counter_reference(self):
        self.assert_reference_passes("word_counter")

    def test_buggy_app_fails(self):
        files = load_app(REFERENCE_DIR / "word_counter")
        for f in files:
            if f["path"] == "app.js":
                f["content"] = f["content"].replace("trimmed.split(/\\s+/)", "value.split(' ')")
        result = run_acceptance("word_counter", files)
        self.assertIsNone(result["error"], f"acceptance run failed: {result['error']}")
        report = result["test_report"]
        self.assertFalse(result["passed"], "the broken word counter should not pass")
        failed = {c["id"] for c in report["cases"] if c["status"] == "failed"}
        messages = {c["id"]: c["message"] for c in report["cases"]}
        self.assertIn("WC-3", failed, f"WC-3 should fail; cases {messages}; runner errors {report.get('errors')}")


if __name__ == "__main__":
    unittest.main()
