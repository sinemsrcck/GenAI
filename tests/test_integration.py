"""Shared integration test file for the multi-agent web-app builder.

One TestCase class per module owner: Ceren, Zehra, Sinem, Irem, Zeynep, Elifnaz.
Each owner adds their own class here and tests how their module fits with the others.
All LLMs are mocked: no network and no browser.

Ownership of modules not tested yet:
- Ceren: agents/manager.py, core/llm.py, core/orchestrator.py (run_project)
- Elifnaz: core/workspace.py, core/export.py, agents/documentation.py, app.py, ui/components.py

An end-to-end run_project test (Ceren) will be added once core/orchestrator.py exists.
"""

import json
import unittest
from pathlib import Path
from unittest import mock

from agents.architect import ArchitectAgent
from agents.developer import DeveloperAgent
from agents.qa import QAAgent, QAAgentError
from agents.revision import RevisionAgent
from core.schemas import validate_output

ROOT = Path(__file__).resolve().parent.parent
DEV_FIXTURES = ROOT / "tests" / "fixtures" / "developer"
QA_FIXTURES = ROOT / "tests" / "fixtures" / "qa"
TODO_AFTER = ROOT / "examples" / "developer" / "todo" / "after"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


# --- Placeholders for the other module owners --------------------------------

@unittest.skip("waiting for agents/manager.py, core/llm.py and core/orchestrator.py")
class TestManagerOrchestratorIntegration(unittest.TestCase):
    """Ceren: agents/manager.py, core/llm.py, core/orchestrator.py (run_project)."""


class TestDeveloperIntegration(unittest.TestCase):
    """Sinem: agents/developer.py, agents/revision.py.

    Mock LLMs only. Checks the shared-schema boundaries around the Developer and Revision
    agents; the revision details themselves are covered in tests/test_developer_revision_flow.py.
    """

    TODO_BEFORE = TODO_AFTER.parent / "before"
    POLICY_FIXTURES = ROOT / "tests" / "fixtures" / "revision_policy"

    @staticmethod
    def read_app(folder, paths=None):
        return [{"path": p.name, "content": p.read_text(encoding="utf-8")}
                for p in sorted(folder.iterdir())
                if p.is_file() and (paths is None or p.name in paths)]

    def setUp(self):
        self.requirements = validate_output("requirements", load_json(DEV_FIXTURES / "requirements.json"))

    def test_architect_developer_revision_chain(self):
        arch_llm = mock.Mock(return_value=(DEV_FIXTURES / "architecture.json").read_text(encoding="utf-8"))
        architecture = ArchitectAgent(arch_llm).run(self.requirements)
        self.assertEqual(validate_output("architecture", architecture), architecture)

        dev_llm = mock.Mock(return_value=json.dumps({"files": self.read_app(self.TODO_BEFORE)}))
        files = DeveloperAgent(dev_llm).run(self.requirements, architecture)
        self.assertEqual(validate_output("files", files), files)

        test_report = validate_output("test_report", load_json(DEV_FIXTURES / "test_report.json"))
        review_report = validate_output("review_report", load_json(DEV_FIXTURES / "review_report.json"))

        fixes = self.read_app(TODO_AFTER, paths={"index.html", "app.js"})
        rev_llm = mock.Mock(return_value=json.dumps({"files": fixes}))
        result = RevisionAgent(rev_llm).run(self.requirements, architecture, files, test_report, review_report)

        self.assertEqual(validate_output("files", result["files"]), result["files"])
        self.assertEqual([f["path"] for f in result["files"]], [f["path"] for f in files])
        self.assertEqual(sorted(result["changed_paths"]), ["app.js", "index.html"])
        expected = {f["path"]: f["content"] for f in self.read_app(TODO_AFTER)}
        self.assertEqual({f["path"]: f["content"] for f in result["files"]}, expected)

    def test_runner_report_to_revision(self):
        # Same error shape as testing/runner.py: case_id, criterion_id, message only (no file/location).
        runner_report = {
            "passed": False,
            "cases": [
                {"id": "TC-1", "criterion_id": "AC-1", "description": "Adding a task with valid text",
                 "status": "passed", "message": ""},
                {"id": "TC-4", "criterion_id": "AC-4", "description": "Deleting a task",
                 "status": "failed", "message": "No element found with data-testid='delete-btn'."},
            ],
            "errors": [
                {"case_id": "TC-4", "criterion_id": "AC-4",
                 "message": "No element found with data-testid='delete-btn'."},
            ],
        }
        test_report = validate_output("test_report", runner_report)
        self.assertEqual(test_report, runner_report)
        self.assertNotIn("file", test_report["errors"][0])
        self.assertNotIn("location", test_report["errors"][0])
        review_report = validate_output("review_report", load_json(self.POLICY_FIXTURES / "review_report_approved.json"))

        architecture = validate_output("architecture", load_json(DEV_FIXTURES / "architecture.json"))
        files = validate_output("files", self.read_app(self.TODO_BEFORE))
        fix = self.read_app(TODO_AFTER, paths={"app.js"})
        rev_llm = mock.Mock(return_value=json.dumps({"files": fix}))
        result = RevisionAgent(rev_llm).run(self.requirements, architecture, files, test_report, review_report)

        prompt = rev_llm.call_args.args[0]
        self.assertIn(json.dumps(test_report, indent=2, ensure_ascii=False), prompt)
        self.assertIn(json.dumps(review_report, indent=2, ensure_ascii=False), prompt)
        self.assertEqual(validate_output("files", result["files"]), result["files"])
        self.assertEqual(result["changed_paths"], ["app.js"])


@unittest.skip("waiting for the QA integration checks")
class TestQAIntegration(unittest.TestCase):
    """Irem."""


@unittest.skip("waiting for the review module")
class TestReviewIntegration(unittest.TestCase):
    """Zeynep."""


@unittest.skip("waiting for core/workspace.py, core/export.py and agents/documentation.py")
class TestWorkspaceExportIntegration(unittest.TestCase):
    """Elifnaz: core/workspace.py, core/export.py, agents/documentation.py, app.py, ui/components.py."""


# --- Zehra: Architect ----------------------------------------------------------

class TestArchitectIntegration(unittest.TestCase):
    def setUp(self):
        self.requirements = load_json(DEV_FIXTURES / "requirements.json")
        llm = mock.Mock(return_value=(DEV_FIXTURES / "architecture.json").read_text(encoding="utf-8"))
        self.architecture = ArchitectAgent(llm).run(self.requirements)

    def test_architect_output_matches_schema(self):
        self.assertEqual(validate_output("architecture", self.architecture), self.architecture)

    def test_architect_to_developer(self):
        generated = [{"path": p.name, "content": p.read_text(encoding="utf-8")}
                     for p in sorted(TODO_AFTER.iterdir()) if p.is_file()]
        llm = mock.Mock(return_value=json.dumps({"files": generated}))
        files = DeveloperAgent(llm).run(self.requirements, self.architecture)

        validate_output("files", files)
        self.assertEqual(sorted(f["path"] for f in files),
                         sorted(f["path"] for f in self.architecture["files"]))
        all_content = "\n".join(f["content"] for f in files)
        for name, test_id in self.architecture["test_ids"].items():
            with self.subTest(test_id=name):
                self.assertIn(test_id, all_content)
                # Matches data-testid="x" in HTML and setAttribute('data-testid', 'x') / dataset.testid = 'x' in JS.
                self.assertRegex(all_content, rf"""data-testid["']?\s*[=,]\s*["'`]{test_id}["'`]"""
                                              rf"""|dataset\.testid\s*=\s*["'`]{test_id}["'`]""")

    def test_architect_to_qa(self):
        raw = (QA_FIXTURES / "test_cases.json").read_text(encoding="utf-8")
        cases = QAAgent(mock.Mock(return_value=raw)).run(self.requirements, self.architecture)

        validate_output("test_cases", {"cases": cases})
        known_ids = set(self.architecture["test_ids"].values())
        used_ids = {s["test_id"] for c in cases for s in c["steps"] if "test_id" in s}
        self.assertLessEqual(used_ids, known_ids)
        covered = {c["criterion_id"] for c in cases}
        expected = {c["id"] for c in self.requirements["acceptance_criteria"]}
        self.assertEqual(covered, expected)

    def test_qa_rejects_missing_test_id(self):
        raw = (QA_FIXTURES / "test_cases.json").read_text(encoding="utf-8")
        test_ids = {k: v for k, v in self.architecture["test_ids"].items() if v != "add-btn"}
        architecture = dict(self.architecture, test_ids=test_ids)
        with self.assertRaises(QAAgentError) as ctx:
            QAAgent(mock.Mock(return_value=raw)).run(self.requirements, architecture)
        self.assertIn("unknown test id: 'add-btn'", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
