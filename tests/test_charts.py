"""Tests for evaluation/charts.py and the experiment runner extras (Zeynep). Synthetic rows in a temp folder."""

import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from evaluation.charts import main as charts_main, make_charts
from evaluation.compare import main as compare_main, read_csv, run_experiment, write_csv

HAS_MATPLOTLIB = importlib.util.find_spec("matplotlib") is not None


def row(system, task_id, run, passed):
    return {"system": system, "task_id": task_id, "run": run, "passed": passed, "passed_cases": 7 if passed else 3,
            "total_cases": 7, "pass_rate": 1.0 if passed else 0.4286, "criteria_met": 5 if passed else 2,
            "total_criteria": 5, "seconds": 12.0, "llm_calls": 1, "est_tokens": 1500, "error": None}


class TestCharts(unittest.TestCase):
    def test_missing_results(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(charts_main(["--results", str(Path(tmp) / "none.csv"), "--out", tmp]), 1)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    @unittest.skipUnless(HAS_MATPLOTLIB, "matplotlib is not installed")
    def test_graphs_and_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results.csv"
            write_csv([row(s, t, 1, s == "multi") for s in ("single", "multi") for t in ("todo", "word_counter")],
                      results)
            quality, cost, table = make_charts(results, Path(tmp) / "charts")
            self.assertTrue(quality.read_bytes().startswith(b"\x89PNG"))
            self.assertTrue(cost.read_bytes().startswith(b"\x89PNG"))
            text = table.read_text(encoding="utf-8")
            self.assertIn("| Multi agent | All tasks | 2 | 100% |", text)
            self.assertIn("| Single agent | All tasks | 2 | 0% |", text)


class TestRunnerExtras(unittest.TestCase):
    def test_crashing_system_keeps_other_results_and_saves_apps(self):
        def good(task_id, run):
            return dict(row("good", task_id, run, True), files=[{"path": "index.html", "content": "<p>x</p>"}])

        def crash(task_id, run):
            raise RuntimeError("boom")

        with tempfile.TemporaryDirectory() as tmp:
            results = Path(tmp) / "results.csv"
            run_experiment({"single": good, "multi": crash}, tasks=["todo"], repeats=2, results_path=results,
                           log=lambda _: None, runs_dir=Path(tmp) / "runs")
            rows = read_csv(results)
            self.assertEqual(len(rows), 4)
            self.assertIn("boom", rows[1]["error"])
            self.assertEqual((Path(tmp) / "runs/single/todo/run2/index.html").read_text(encoding="utf-8"), "<p>x</p>")

    def test_missing_llm_module_message(self):
        with mock.patch("evaluation.compare.importlib.import_module", side_effect=ImportError("no core.llm")):
            with self.assertRaises(SystemExit) as ctx:
                compare_main(["--systems", "single"])
        self.assertIn("core.llm.llm is not available yet", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
