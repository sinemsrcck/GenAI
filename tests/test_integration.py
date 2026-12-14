"""Shared integration test file for the multi-agent web-app builder.

One TestCase class per module owner: Ceren, Zehra, Sinem, Irem, Zeynep, Elifnaz.
Each owner adds their own class here and tests how their module fits with the others.
All LLMs are mocked: no network and no browser.

Ownership of modules not tested yet:
- Ceren: core/orchestrator.py (run_project)
- Elifnaz: core/workspace.py, core/export.py, agents/documentation.py, app.py, ui/components.py

End-to-end tests (TestEndToEnd) are Zehra's (integration owner); run_project itself is Ceren's.
They run the whole pipeline and a real browser, so they are skipped until core/orchestrator.py
exists and playwright is installed. The real-LLM test also needs DEVCREW_E2E_REAL=1.
"""

import importlib.util
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from agents.architect import ArchitectAgent
from agents.developer import DeveloperAgent
from agents.manager import ManagerAgent
from agents.qa import QAAgent, QAAgentError
from agents.revision import RevisionAgent
from agents.reviewer import ReviewerAgent
from core.revision_policy import decide_revision
from core.schemas import validate_output
from evaluation.compare import multi_agent_system
from tests.file_llm import FileLLM, file_answer, requested_path

ROOT = Path(__file__).resolve().parent.parent
DEV_FIXTURES = ROOT / "tests" / "fixtures" / "developer"
QA_FIXTURES = ROOT / "tests" / "fixtures" / "qa"
TODO_AFTER = ROOT / "examples" / "developer" / "todo" / "after"


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class TestManagerOrchestratorIntegration(unittest.TestCase):
    """Ceren: shared requirements passed from Manager to Architect."""

    def test_manager_requirements_feed_architect(self):
        request = 'Build a counter with data-testid="increment-btn" on the Increment button.'
        expected = {
            "id": "counter",
            "description": "A browser counter with an Increment button.",
            "acceptance_criteria": [{"id": "AC-1", "text": "Clicking Increment at 0 displays 1."}],
            "required_test_ids": ["increment-btn"],
        }
        plan = {
            "stack": {"languages": ["HTML", "CSS", "JavaScript"], "frameworks": []},
            "files": [{"path": "index.html", "purpose": "Counter page"}],
            "design": {},
            "test_ids": {"increment_button": "increment-btn", "count": "counter-value"},
        }
        llm = mock.Mock(side_effect=[json.dumps(expected), json.dumps(plan)])

        requirements = ManagerAgent(llm).run(request)
        architecture = ArchitectAgent(llm).run(requirements)

        self.assertEqual(validate_output("requirements", requirements), expected)
        self.assertEqual(validate_output("architecture", architecture), plan)
        self.assertIn(json.dumps(request), llm.call_args_list[0].args[0])
        self.assertIn(json.dumps(requirements, indent=2), llm.call_args_list[1].args[0])
        self.assertIn("increment-btn", architecture["test_ids"].values())
        self.assertEqual(llm.call_count, 2)


    @unittest.skipUnless(importlib.util.find_spec("playwright"), "playwright is not installed")
    def test_real_agents_revise_after_browser_failure(self):
        from core.orchestrator import run_project

        request = 'Display 0 in an element with data-testid="count".'
        requirements = {
            "id": "counter", "description": request, "required_test_ids": ["count"],
            "acceptance_criteria": [{"id": "AC-1", "text": "The initial count is 0."}],
        }
        plan = {
            "stack": {"languages": ["HTML"], "frameworks": []},
            "files": [{"path": "index.html", "purpose": "Display the initial count"}],
            "design": {}, "test_ids": {"count": "count"},
        }
        cases = {"cases": [{
            "id": "TC-1", "criterion_id": "AC-1", "description": "Check initial count",
            "steps": [{"op": "assert_text", "test_id": "count", "equals": "0"}],
        }]}
        initial = {"files": [{"path": "index.html", "content": '<output data-testid="count">1</output>'}]}
        fixed = {"files": [{"path": "index.html", "content": '<output data-testid="count">0</output>'}]}
        review = {"approved": True, "issues": []}
        answers = {
            "Project Manager": requirements,
            "Software Architect": plan,
            "Developer Agent": initial,
            "QA Engineer": cases,
            "Code Reviewer": review,
            "Revision Agent": fixed,
        }
        roles = []

        def fake_llm(prompt):
            role = next(role for role in answers if role in prompt.splitlines()[0])
            roles.append(role)
            if role == "Revision Agent":
                self.assertIn("expected text", prompt)
            if role in ("Developer Agent", "Revision Agent"):  # raw code, one file per call
                path = requested_path(prompt)
                return file_answer(path, next(f["content"] for f in answers[role]["files"] if f["path"] == path))
            return json.dumps(answers[role])

        result = run_project(request, llm=fake_llm)

        self.assertEqual(validate_output("final_result", result), result)
        self.assertEqual(result["status"], "success", result["logs"])
        self.assertEqual(result["revisions"], 1)
        self.assertEqual(result["files"], fixed["files"])
        self.assertTrue(result["reports"]["test_report"]["passed"])
        self.assertEqual(roles, [
            "Project Manager", "Software Architect", "Developer Agent", "QA Engineer",
            "Code Reviewer", "Revision Agent", "Code Reviewer",
        ])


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

        # The Developer rejects an app without a required data-testid, so its version of the buggy app
        # sets delete-btn. All other bugs stay. The original buggy app goes to Revision directly.
        before = validate_output("files", self.read_app(self.TODO_BEFORE))
        label = "del.textContent = 'Delete';"
        generated = [dict(f, content=f["content"].replace(label, f"{label}\n    del.setAttribute('data-testid', 'delete-btn');"))
                     for f in before]
        self.assertNotEqual(generated, before)
        developed = DeveloperAgent(FileLLM(generated)).run(self.requirements, architecture)
        self.assertEqual(validate_output("files", developed), developed)
        self.assertEqual({f["path"]: f["content"] for f in developed}, {f["path"]: f["content"] for f in generated})

        test_report = validate_output("test_report", load_json(DEV_FIXTURES / "test_report.json"))
        review_report = validate_output("review_report", load_json(DEV_FIXTURES / "review_report.json"))
        fixes = self.read_app(TODO_AFTER, paths={"index.html", "app.js"})
        expected = {f["path"]: f["content"] for f in self.read_app(TODO_AFTER)}

        for name, files in (("from the Developer", developed), ("original buggy app", before)):
            with self.subTest(files=name):
                rev_llm = FileLLM(fixes)
                result = RevisionAgent(rev_llm).run(self.requirements, architecture, files, test_report, review_report)

                self.assertEqual(validate_output("files", result["files"]), result["files"])
                self.assertEqual([f["path"] for f in result["files"]], [f["path"] for f in files])
                self.assertEqual(sorted(result["changed_paths"]), ["app.js", "index.html"])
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
        unchanged = [f for f in files if f["path"] != "app.js"]
        rev_llm = FileLLM(unchanged + fix)
        result = RevisionAgent(rev_llm).run(self.requirements, architecture, files, test_report, review_report)

        # The errors name no file, so every file is revised (one call each); app.js comes after index.html.
        self.assertEqual(sorted(rev_llm.requested), sorted(f["path"] for f in files))
        prompt = rev_llm.prompts[rev_llm.requested.index("app.js")]
        self.assertIn(json.dumps(test_report, indent=2, ensure_ascii=False), prompt)
        self.assertIn("(no review issues for this file)", prompt)
        self.assertEqual(validate_output("files", result["files"]), result["files"])
        self.assertEqual(result["changed_paths"], ["app.js"])


class TestQAIntegration(unittest.TestCase):
    """Irem: agents/qa.py, testing/runner.py, core/revision_policy.py.

    Mock LLM for QAAgent; real headless Chromium for TestRunner (skipped if Playwright
    isn't installed, same guard as TestManagerOrchestratorIntegration above). Checks the
    QA -> TestRunner -> RevisionPolicy chain against the same to-do app Sinem's and
    Zeynep's classes use, so a case failing here points at a real cross-module mismatch.
    """

    TODO_BEFORE = TODO_AFTER.parent / "before"
    POLICY_FIXTURES = ROOT / "tests" / "fixtures" / "revision_policy"

    @staticmethod
    def read_app(folder, paths=None):
        return [{"path": p.name, "content": p.read_text(encoding="utf-8")}
                for p in sorted(folder.iterdir())
                if p.is_file() and not p.name.startswith(".") and (paths is None or p.name in paths)]

    def setUp(self):
        self.requirements = validate_output("requirements", load_json(DEV_FIXTURES / "requirements.json"))
        self.architecture = validate_output("architecture", load_json(DEV_FIXTURES / "architecture.json"))
        raw_cases = (QA_FIXTURES / "test_cases.json").read_text(encoding="utf-8")
        self.cases = QAAgent(mock.Mock(return_value=raw_cases)).run(self.requirements, self.architecture)

    def test_qa_cases_match_schema_and_cover_criteria(self):
        validate_output("test_cases", {"cases": self.cases})
        covered = {c["criterion_id"] for c in self.cases}
        expected = {c["id"] for c in self.requirements["acceptance_criteria"]}
        self.assertEqual(covered, expected)

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "playwright is not installed")
    def test_buggy_app_fails_then_revision_policy_retries(self):
        from testing.runner import TestRunner

        files = validate_output("files", self.read_app(self.TODO_BEFORE))
        test_report = validate_output("test_report", TestRunner().run(files, self.cases))
        self.assertFalse(test_report["passed"], test_report["errors"])
        failing = {c["id"] for c in test_report["cases"] if c["status"] == "failed"}
        self.assertEqual(failing, {"TC-2", "TC-4", "TC-5"}, test_report["errors"])

        review_report = validate_output(
            "review_report", load_json(self.POLICY_FIXTURES / "review_report_rejected.json")
        )
        decision = validate_output(
            "revision_decision", decide_revision(test_report, review_report, revision_count=0)
        )
        self.assertTrue(decision["retry"])
        for case_id in failing:
            self.assertIn(case_id, decision["reason"])

    @unittest.skipUnless(importlib.util.find_spec("playwright"), "playwright is not installed")
    def test_fixed_app_passes_then_revision_policy_stops(self):
        from testing.runner import TestRunner

        files = validate_output("files", self.read_app(TODO_AFTER))
        test_report = validate_output("test_report", TestRunner().run(files, self.cases))
        self.assertTrue(test_report["passed"], test_report["errors"])

        review_report = validate_output(
            "review_report", load_json(self.POLICY_FIXTURES / "review_report_approved.json")
        )
        decision = validate_output(
            "revision_decision", decide_revision(test_report, review_report, revision_count=1)
        )
        self.assertFalse(decision["retry"])


class TestReviewIntegration(unittest.TestCase):
    """Zeynep: agents/reviewer.py.

    Mock LLMs only. Developer files -> Reviewer -> review_report (shared schema) ->
    revision policy and Revision agent.
    """

    TODO_BEFORE = TODO_AFTER.parent / "before"

    @staticmethod
    def read_app(folder, paths=None):
        return [{"path": p.name, "content": p.read_text(encoding="utf-8")}
                for p in sorted(folder.iterdir())
                if p.is_file() and not p.name.startswith(".") and (paths is None or p.name in paths)]

    def setUp(self):
        self.requirements = validate_output("requirements", load_json(DEV_FIXTURES / "requirements.json"))
        self.architecture = validate_output("architecture", load_json(DEV_FIXTURES / "architecture.json"))
        # The buggy app goes to the Reviewer directly: the file-by-file Developer rejects it
        # (delete-btn is missing), and the Reviewer must catch exactly these bugs.
        self.files = validate_output("files", self.read_app(self.TODO_BEFORE))

    def review(self, files, raw):
        llm = mock.Mock(return_value=raw)
        return ReviewerAgent(llm).run(self.requirements, self.architecture, files), llm

    def test_developer_to_reviewer_matches_schema(self):
        raw = (DEV_FIXTURES / "review_report.json").read_text(encoding="utf-8")
        report, llm = self.review(self.files, raw)

        self.assertEqual(validate_output("review_report", report), report)
        self.assertFalse(report["approved"])
        severities = {i["severity"] for i in report["issues"]}
        self.assertLessEqual(severities, {"low", "medium", "high", "critical"})
        self.assertLessEqual({i["file"] for i in report["issues"]}, {f["path"] for f in self.files})
        # One prompt per file (per-file review); together they contain every file.
        prompts = [call.args[0] for call in llm.call_args_list]
        self.assertEqual(len(prompts), len(self.files))
        for f in self.files:
            self.assertEqual(sum(f["content"] in prompt for prompt in prompts), 1)

    def test_reviewer_to_revision_policy_and_revision(self):
        report, _ = self.review(self.files, json.dumps({"approved": True, "issues": []}))
        # The rule-based checks still catch the XSS and the missing delete-btn test id.
        self.assertFalse(report["approved"])

        test_report = validate_output("test_report", load_json(ROOT / "tests" / "fixtures" / "revision_policy"
                                                               / "test_report_passing.json"))
        decision = decide_revision(test_report, report, revision_count=0)
        self.assertEqual(validate_output("revision_decision", decision), decision)
        self.assertTrue(decision["retry"])
        for i in report["issues"]:
            self.assertIn(i["id"], decision["reason"])

        fixes = self.read_app(TODO_AFTER, paths={"index.html", "app.js"})
        rev_llm = FileLLM(fixes)
        result = RevisionAgent(rev_llm).run(self.requirements, self.architecture, self.files, test_report, report)
        prompts = "\n".join(rev_llm.prompts)
        for issue in report["issues"]:
            self.assertIn(f'"id": "{issue["id"]}"', prompts)

        second, _ = self.review(result["files"], json.dumps({"approved": True, "issues": []}))
        self.assertEqual(second, {"approved": True, "issues": []})
        self.assertFalse(decide_revision(test_report, second, revision_count=1)["retry"])

    def test_pipeline_output_is_scored_by_the_experiment(self):
        """A final_result from the pipeline goes into the experiment and is scored by the acceptance tests."""
        final = validate_output("final_result", {"status": "success", "files": self.files,
                                                 "reports": {}, "logs": [], "revisions": 0})
        runner = mock.Mock()
        runner.run.side_effect = lambda files, cases: {
            "passed": True, "errors": [],
            "cases": [{"id": c["id"], "criterion_id": c["criterion_id"], "description": c["description"],
                       "status": "passed", "message": ""} for c in cases]}
        system = multi_agent_system(mock.Mock(return_value="{}"), run_project=lambda request, llm: final,
                                    runner=runner)
        row = system("todo", 1)

        self.assertTrue(row["passed"])
        self.assertEqual(row["passed_cases"], row["total_cases"])
        scored_files, cases = runner.run.call_args.args
        self.assertEqual(scored_files, final["files"])
        self.assertEqual(validate_output("test_cases", {"cases": cases}), {"cases": cases})




class TestWorkspaceExportIntegration(unittest.TestCase):
    """Elifnaz: Documentation -> Workspace -> ZIP integration."""

    def test_documentation_workspace_zip_flow(self):
        import io
        import tempfile
        from zipfile import ZipFile

        from agents.documentation import create_documentation_hook
        from core.export import create_zip
        from core.workspace import save_files

        # Mock LLM: no real API call.
        readme = "# Test Website\n\n## Overview\nA simple website."

        fake_llm = mock.Mock(
            return_value=json.dumps({
                "path": "README.md",
                "content": readme,
            })
        )

        documentation = create_documentation_hook(fake_llm)

        requirements = {"description": "Create a simple website"}
        architecture = {"files": [{"path": "index.html"}]}
        files = [
            {
                "path": "index.html",
                "content": "<h1>Hello DevCrew AI</h1>",
            },
            {
                "path": "style.css",
                "content": "body { color: blue; }",
            },
        ]

        # 1. Generate README text.
        readme_content = documentation(
            requirements,
            architecture,
            files,
        )

        self.assertEqual(readme_content, readme)
        self.assertEqual(fake_llm.call_count, 1)

        # 2. Save generated files and README.
        files.append({
            "path": "README.md",
            "content": readme_content,
        })

        with tempfile.TemporaryDirectory() as temp_dir:
            saved_paths = save_files(files, temp_dir)

            self.assertEqual(len(saved_paths), 3)



            self.assertEqual(
                (Path(temp_dir) / "README.md").read_text(
                    encoding="utf-8"
                ),
                readme,
            )



            # 3. Create ZIP from the workspace.
            zip_data = create_zip(temp_dir)

            self.assertIsInstance(zip_data, bytes)

            # 4. Inspect the ZIP contents.
            with ZipFile(io.BytesIO(zip_data)) as archive:
                self.assertEqual(
                    set(archive.namelist()),
                    {"index.html", "style.css", "README.md"},
                )


                self.assertEqual(
                    archive.read("README.md")
                    .decode("utf-8")
                    .replace("\r\n", "\n"),
                    readme,
                )


                self.assertEqual(
                    archive.read("index.html").decode("utf-8"),
                    "<h1>Hello DevCrew AI</h1>",
                )

    def test_workspace_rejects_path_traversal(self):
        import tempfile
        from core.workspace import save_files

        malicious_files = [
            {
                "path": "../secret.txt",
                "content": "This must not be saved.",
            }
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(ValueError):
                save_files(malicious_files, temp_dir)

            outside_file = Path(temp_dir).parent / "secret.txt"
            self.assertFalse(outside_file.exists())

    def test_zip_export_rejects_missing_workspace(self):
        import tempfile
        from core.export import create_zip

        with tempfile.TemporaryDirectory() as temp_dir:
            missing_workspace = Path(temp_dir) / "not_existing"

            with self.assertRaises((ValueError, FileNotFoundError)):
                create_zip(missing_workspace)

    def test_zip_export_empty_workspace(self):
        import io
        import tempfile
        from zipfile import ZipFile

        from core.export import create_zip

        with tempfile.TemporaryDirectory() as temp_dir:
            zip_data = create_zip(temp_dir)

            self.assertIsInstance(zip_data, bytes)

            with ZipFile(io.BytesIO(zip_data)) as archive:
                self.assertEqual(archive.namelist(), [])

    def test_workspace_rejects_invalid_file_data(self):
        import tempfile
        from core.workspace import save_files

        invalid_files = [
            {
                "path": "index.html",
                "content": 12345,
            }
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(ValueError):
                save_files(invalid_files, temp_dir)

            self.assertFalse(
                (Path(temp_dir) / "index.html").exists()
            )

    def test_zip_export_rejects_symlink(self):
        import tempfile
        from core.export import create_zip

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workspace = root / "workspace"
            workspace.mkdir()

            outside_file = root / "secret.txt"
            outside_file.write_text("PRIVATE DATA", encoding="utf-8")

            link = workspace / "secret.txt"

            try:
                link.symlink_to(outside_file)
            except (OSError, NotImplementedError) as exc:
                self.skipTest(f"Symlink creation unavailable: {exc}")

            with self.assertRaises(ValueError):
                create_zip(workspace)

    def test_zip_export_rejects_windows_junction(self):
        import os
        import subprocess
        import tempfile

        from core.export import create_zip

        if os.name != "nt":
            self.skipTest("Windows-only junction test")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            workspace = root / "workspace"
            workspace.mkdir()

            outside = root / "outside"
            outside.mkdir()

            (outside / "secret.txt").write_text(
                "PRIVATE DATA",
                encoding="utf-8",
            )

            junction = workspace / "linked_folder"

            subprocess.run(
                ["cmd", "/c", "mklink", "/J",
                 str(junction), str(outside)],
                check=True,
                capture_output=True,
                text=True,
            )

            try:
                with self.assertRaises(ValueError):
                    create_zip(workspace)
            finally:
                junction.rmdir()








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
        files = DeveloperAgent(FileLLM(generated)).run(self.requirements, self.architecture)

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


# --- Zehra: end-to-end (run_project) ---------------------------------------------

TODO_TASK = ROOT / "evaluation" / "acceptance" / "tasks" / "todo.json"
_HAS_ORCHESTRATOR = importlib.util.find_spec("core.orchestrator") is not None
_HAS_PLAYWRIGHT = importlib.util.find_spec("playwright") is not None


def _read_app_files(folder):
    return [{"path": p.name, "content": p.read_text(encoding="utf-8")}
            for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith(".")]


@unittest.skipUnless(_HAS_ORCHESTRATOR, "core.orchestrator (run_project) does not exist yet")
@unittest.skipUnless(_HAS_PLAYWRIGHT, "playwright is not installed")
class TestEndToEnd(unittest.TestCase):
    """Zehra: request -> run_project -> final_result, with a routed fake LLM or the real one."""

    # (role phrase in the prompt, canned response). First match wins, so the specific
    # "You are the ..." phrases come before the broader ones: other prompts mention
    # "Developer" or "QA" too.
    ROUTES = [
        ("You are the Software Architect", lambda: (DEV_FIXTURES / "architecture.json").read_text(encoding="utf-8")),
        ("You are the Developer Agent", lambda prompt: file_answer(
            requested_path(prompt),
            next(f["content"] for f in _read_app_files(TODO_AFTER) if f["path"] == requested_path(prompt)))),
        ("You are the QA Engineer", lambda: (QA_FIXTURES / "test_cases.json").read_text(encoding="utf-8")),
        ("You are the Code Reviewer", lambda: json.dumps({"approved": True, "issues": []})),
        ("Project Manager", lambda: (DEV_FIXTURES / "requirements.json").read_text(encoding="utf-8")),
        ("Manager", lambda: (DEV_FIXTURES / "requirements.json").read_text(encoding="utf-8")),
        ("Documentation", lambda: "# To-Do App\n\nOpen index.html."),
    ]

    def setUp(self):
        self.task = load_json(TODO_TASK)
        self.request = self.task["request"]

    def run_pipeline(self, llm, **kwargs):
        """The only place that calls run_project; change here if Ceren's signature differs."""
        from core.orchestrator import run_project
        return run_project(self.request, llm=llm, **kwargs)

    def fake_llm(self, prompt):
        for phrase, response in self.ROUTES:
            if phrase in prompt:
                return response(prompt) if response.__code__.co_argcount else response()
        self.fail(f"No ROUTES entry matches this prompt; add its role phrase:\n{prompt[:200]}")

    def test_e2e_mock_llm(self):
        final = self.run_pipeline(self.fake_llm)

        self.assertEqual(validate_output("final_result", final), final)
        self.assertEqual(final["status"], "success", final.get("logs"))
        self.assertEqual(final["revisions"], 0)
        all_content = "\n".join(f["content"] for f in final["files"])
        architecture = load_json(DEV_FIXTURES / "architecture.json")
        for name, test_id in architecture["test_ids"].items():
            with self.subTest(test_id=name):
                self.assertIn(test_id, all_content)

    def test_e2e_mock_llm_builds_feature_by_feature(self):
        """A Manager feature plan drives the real Developer, QA and orchestrator, one feature at a time."""
        features = [
            {"id": "F-1", "title": "Add tasks", "criteria": ["AC-1", "AC-2"]},
            {"id": "F-2", "title": "Complete, delete and keep tasks", "criteria": ["AC-3", "AC-4", "AC-5"]},
        ]
        requirements = dict(load_json(DEV_FIXTURES / "requirements.json"), features=features)
        all_cases = load_json(QA_FIXTURES / "test_cases.json")["cases"]
        prompts = {"Developer Agent": [], "QA Engineer": []}

        def fake_llm(prompt):
            if "You are the Developer Agent" in prompt:
                prompts["Developer Agent"].append(prompt)
            elif "You are the QA Engineer" in prompt:
                scope = features[len(prompts["QA Engineer"])]["criteria"]
                prompts["QA Engineer"].append(prompt)
                return json.dumps({"cases": [c for c in all_cases if c["criterion_id"] in scope]})
            elif "Project Manager" in prompt.splitlines()[0]:
                return json.dumps(requirements)
            return self.fake_llm(prompt)

        final = self.run_pipeline(fake_llm)

        self.assertEqual(validate_output("final_result", final), final)
        self.assertEqual(final["status"], "success", final.get("logs"))
        self.assertEqual(final["revisions"], 0)
        self.assertEqual(final["reports"]["requirements"]["features"], features)

        built = [re.search(r"Build only this feature now: .*\(criteria ([^)]*)\)", p).group(1)
                 for p in prompts["Developer Agent"]]
        self.assertEqual(list(dict.fromkeys(built)), ["AC-1, AC-2", "AC-3, AC-4, AC-5"])
        self.assertEqual(built, sorted(built))  # no file of F-2 is generated before F-1 is done
        self.assertEqual(len(prompts["QA Engineer"]), 2)

        # The last browser run covers the cases of both features.
        report = final["reports"]["test_report"]
        self.assertTrue(report["passed"], report["errors"])
        self.assertEqual([c["id"] for c in report["cases"]],
                         ["F-1:TC-1", "F-1:TC-2", "F-2:TC-3", "F-2:TC-4", "F-2:TC-5"])
        architecture = load_json(DEV_FIXTURES / "architecture.json")
        self.assertEqual(sorted(f["path"] for f in final["files"]),
                         sorted(f["path"] for f in architecture["files"]))

    @unittest.skipUnless(os.environ.get("DEVCREW_E2E_REAL") == "1", "set DEVCREW_E2E_REAL=1 to call the real LLM")
    def test_e2e_real_llm(self):
        if importlib.util.find_spec("core.llm") is None:
            self.skipTest("core.llm does not exist yet")
        import core.llm
        llm = next((getattr(core.llm, n) for n in ("default_llm", "get_default_llm", "default_client", "llm")
                    if callable(getattr(core.llm, n, None))), None)
        if llm is None:
            self.skipTest("core.llm has no default client (tried default_llm, get_default_llm, default_client, llm)")
        if llm.__name__.startswith("get_"):
            llm = llm()

        # Real calls take ~40 s each, so the default 300 s budget is too short.
        final = self.run_pipeline(llm, timeout_seconds=900)

        # Save before any assertion so a failed run can be inspected without rerunning.
        # e2e_output/ is listed in .git/info/exclude.
        out_dir = ROOT / "e2e_output"
        out_dir.mkdir(exist_ok=True)
        (out_dir / "final_result_real.json").write_text(
            json.dumps(final, indent=2, ensure_ascii=False), encoding="utf-8")

        print("\n[e2e real] logs:")
        for line in final.get("logs", []):
            print(f"  {line}")
        reports = final.get("reports", {})
        test_report = reports.get("test_report")
        if test_report is not None:
            print(f"[e2e real] test_report.passed={test_report.get('passed')}")
            for case in test_report.get("cases", []):
                if case.get("status") != "passed":
                    print(f"  {case.get('status')} {case.get('id')}: {case.get('message', '')}")
        review_report = reports.get("review_report")
        if review_report is not None:
            severities = [issue.get("severity") for issue in review_report.get("issues", [])]
            print(f"[e2e real] review_report.approved={review_report.get('approved')} severities={severities}")
        decision = reports.get("revision_decision")
        if decision is not None:
            print(f"[e2e real] revision_decision.reason={decision.get('reason')}")
        print(f"[e2e real] report keys={sorted(reports)}")

        self.assertEqual(validate_output("final_result", final), final)
        if not final["files"]:
            self.fail(f"Pipeline produced no files (status={final['status']}); see logs above.")

        from testing.runner import TestRunner
        report = TestRunner().run(final["files"], self.task["cases"])
        (out_dir / "acceptance_report_real.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        passed = sum(c["status"] == "passed" for c in report["cases"])
        print(f"\n[e2e real] status={final['status']} acceptance={passed}/{len(report['cases'])} "
              f"revisions={final['revisions']}")


if __name__ == "__main__":
    unittest.main()
