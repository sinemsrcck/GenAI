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


@unittest.skip("waiting for the developer integration checks")
class TestDeveloperIntegration(unittest.TestCase):
    """Sinem."""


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
