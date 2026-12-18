import json
import tempfile
import unittest
from pathlib import Path

from evaluation.feature_runs import (
    FeatureRunError,
    feature_rows,
    load_final_result,
    main,
    read_rows,
    stop_reason,
    summary_markdown,
)


def quizora_like() -> dict:
    """Shaped like the stopped Quizora run: F-1 passed, F-2 failed after 2 revisions, F-3 not reached."""
    return {
        "status": "stopped",
        "files": [],
        "revisions": 2,
        "logs": ["Developer started.", "Project stopped: Stopping: reached the maximum of 2 revision(s).",
                 "Project finished with status stopped."],
        "reports": {
            "requirements": {"features": [
                {"id": "F-1", "title": "Authentication & Profile", "criteria": ["AC-1"]},
                {"id": "F-2", "title": "Quiz Engine", "criteria": ["AC-2"]},
                {"id": "F-3", "title": "Results, History & Statistics", "criteria": ["AC-3"]},
            ]},
            "feature_metrics": [
                {"feature_id": "F-1", "feature_title": "Authentication & Profile", "elapsed_seconds": 301.4,
                 "feature_tests": {"passed": 7, "failed": 0, "total": 7},
                 "regression_tests": {"passed": 0, "failed": 0, "total": 0}},
                {"feature_id": "F-2", "feature_title": "Quiz Engine", "elapsed_seconds": 740.6,
                 "feature_tests": {"passed": 0, "failed": 4, "total": 4},
                 "regression_tests": {"passed": 7, "failed": 0, "total": 7}},
            ],
        },
    }


class TestFeatureRows(unittest.TestCase):
    def test_planned_features_in_order_with_not_run(self):
        rows = feature_rows(quizora_like(), "Quizora-2")
        self.assertEqual([r["feature_id"] for r in rows], ["F-1", "F-2", "F-3"])
        f1, f2, f3 = rows
        self.assertEqual((f1["feature_passed"], f1["feature_total"]), (7, 7))
        self.assertEqual((f2["feature_passed"], f2["feature_total"], f2["regression_passed"],
                          f2["regression_total"]), (0, 4, 7, 7))
        self.assertEqual(f3["seconds"], "not run")
        self.assertTrue(all(r["status"] == "stopped" and r["revisions"] == 2 for r in rows))
        self.assertEqual(f1["stop_reason"], "Project stopped: Stopping: reached the maximum of 2 revision(s).")

    def test_feature_without_runner_report(self):
        final = quizora_like()
        final["reports"]["feature_metrics"][1].update(feature_tests=None, regression_tests=None)
        f2 = feature_rows(final, "r")[1]
        self.assertEqual((f2["feature_passed"], f2["regression_total"]), (None, None))

    def test_app_without_features_uses_final_test_report(self):
        final = {"status": "success", "revisions": 0, "logs": [], "reports": {
            "requirements": {"features": []},
            "test_report": {"cases": [{"id": "TC-1", "status": "passed"}, {"id": "TC-2", "status": "failed"}]}}}
        (row,) = feature_rows(final, "todo")
        self.assertEqual((row["feature_id"], row["feature_passed"], row["feature_total"]), ("ALL", 1, 2))
        self.assertEqual(stop_reason(final), "")

    def test_stop_reason_falls_back_to_revision_decision(self):
        final = {"status": "failed", "logs": [], "reports": {"revision_decision": {"retry": False, "reason": "x"}}}
        self.assertEqual(stop_reason(final), "x")


class TestDeferred(unittest.TestCase):
    def test_deferred_tests_are_listed(self):
        final = quizora_like()
        final["reports"]["feature_metrics"][0]["deferred_tests"] = [
            {"test_id": "F-1:TC-8", "criterion_id": "AC-8", "reason": "Revision made no progress."}]
        f1, f2, _ = feature_rows(final, "Quizora-4")
        self.assertEqual((f1["deferred"], f2["deferred"]), ("F-1:TC-8", ""))
        text = summary_markdown([{k: ("" if v is None else v) for k, v in r.items()}
                                 for r in feature_rows(final, "Quizora-4")])
        self.assertIn("| 7/7 | 0/0 | 5 min 1 s | F-1:TC-8 |", text)


class TestSummaryAndCli(unittest.TestCase):
    def test_summary_table(self):
        text = summary_markdown([{k: ("" if v is None else v) for k, v in r.items()}
                                 for r in feature_rows(quizora_like(), "Quizora-2")])
        self.assertIn("## Quizora-2", text)
        self.assertIn("Status: stopped · Revisions: 2 · Total feature time: 17 min 22 s", text)
        self.assertIn("| F-1 – Authentication & Profile | 7/7 | 0/0 | 5 min 1 s | - |", text)
        self.assertIn("| F-2 – Quiz Engine | 0/4 | 7/7 | 12 min 21 s | - |", text)
        self.assertIn("| F-3 – Results, History & Statistics | not run | - | - | - |", text)

    def test_cli_writes_csv_and_summary_and_replaces_same_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            result = tmp / "final_result.json"
            result.write_text(json.dumps(quizora_like()), encoding="utf-8")
            csv_path, md_path = tmp / "out.csv", tmp / "out.md"
            common = ["--csv", str(csv_path), "--summary", str(md_path)]
            self.assertEqual(main([f"Quizora-2={result}"] + common), 0)
            self.assertEqual(main(["--append", f"Library-1={result}"] + common), 0)
            self.assertEqual(main(["--append", f"Quizora-2={result}"] + common), 0)
            runs = [r["run"] for r in read_rows(csv_path)]
            self.assertEqual(runs.count("Quizora-2"), 3)
            self.assertEqual(runs.count("Library-1"), 3)
            self.assertIn("## Library-1", md_path.read_text(encoding="utf-8"))

    def test_bad_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "x.json"
            bad.write_text("{not json", encoding="utf-8")
            with self.assertRaises(FeatureRunError):
                load_final_result(bad)
            self.assertEqual(main([str(bad), "--csv", str(Path(tmp) / "o.csv"),
                                   "--summary", str(Path(tmp) / "o.md")]), 1)


if __name__ == "__main__":
    unittest.main()
