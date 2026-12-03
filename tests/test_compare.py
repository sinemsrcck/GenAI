"""Tests for evaluation/compare.py (Zeynep). Mock LLM, fake systems, no browser."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evaluation.compare import (
    COLUMNS,
    counting_llm,
    multi_agent_system,
    read_csv,
    run_experiment,
    summarize,
)


def fake_system(pass_rate):
    def system(task_id, run):
        total = 4
        passed = round(pass_rate * total)
        return {"task_id": task_id, "run": run, "passed": passed == total, "passed_cases": passed,
                "total_cases": total, "pass_rate": passed / total, "criteria_met": passed, "total_criteria": total,
                "seconds": 2.0, "llm_calls": 1, "est_tokens": 100, "error": None, "files": []}
    return system


class TestCompare(unittest.TestCase):
    def test_experiment_csv_and_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.csv"
            rows = run_experiment({"single": fake_system(0.5), "multi": fake_system(1.0)},
                                  repeats=3, results_path=path, log=lambda _: None)
            self.assertEqual(len(rows), 3 * 3 * 2)
            self.assertEqual(path.read_text(encoding="utf-8").splitlines()[0], ",".join(COLUMNS))
            self.assertEqual(read_csv(path), rows)

        summary = {(s["system"], s["task_id"]): s for s in summarize(rows)}
        self.assertEqual(summary[("multi", "ALL")]["success_rate"], 1.0)
        self.assertEqual(summary[("single", "ALL")]["success_rate"], 0.0)
        self.assertEqual(summary[("single", "todo")]["mean_pass_rate"], 0.5)
        self.assertEqual(summary[("single", "todo")]["runs"], 3)

    def test_counting_llm(self):
        wrapped, stats = counting_llm(lambda p: "abcd")
        wrapped("12345678")
        wrapped("1234")
        self.assertEqual(stats, {"calls": 2, "chars": 20})

    def test_multi_agent_system_row(self):
        final = {"status": "success", "files": [{"path": "index.html", "content": "<p></p>"}],
                 "reports": {}, "logs": [], "revisions": 0}

        def run_project(request, llm):
            llm("plan " + request)
            llm("code")
            return final

        runner = mock.Mock()
        runner.run.side_effect = lambda files, cases: {
            "passed": True, "errors": [],
            "cases": [dict(id=c["id"], criterion_id=c["criterion_id"], description=c["description"],
                           status="passed", message="") for c in cases]}
        system = multi_agent_system(lambda p: "{}", run_project=run_project, runner=runner,
                                    clock=mock.Mock(side_effect=[0.0, 3.0]))
        row = system("word_counter", 1)
        self.assertEqual((row["system"], row["passed"], row["llm_calls"], row["seconds"]),
                         ("multi", True, 2, 3.0))
        self.assertIsNone(row["error"])

    def test_multi_agent_failure_scores_zero(self):
        def run_project(request, llm):
            raise RuntimeError("orchestrator crashed")
        row = multi_agent_system(lambda p: "", run_project=run_project)("todo", 1)
        self.assertFalse(row["passed"])
        self.assertEqual(row["pass_rate"], 0.0)
        self.assertIn("orchestrator crashed", row["error"])


if __name__ == "__main__":
    unittest.main()
