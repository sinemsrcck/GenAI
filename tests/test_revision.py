import contextlib
import copy
import datetime
import io
import json
import unittest
from pathlib import Path
from unittest import mock

from agents.revision import (
    RevisionAgent,
    RevisionAgentError,
    apply_updates,
    build_prompt,
    failed_steps_text,
    passing_tests_text,
    check_revision,
    load_prompt_template,
    revision_order,
    revision_targets,
    setup_gap_hint,
)
from tests.file_llm import file_answer, requested_path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "developer"


@contextlib.contextmanager
def block_disk_writes():
    """Fail on Path.write_text/write_bytes and on any open() in a write mode; reading still works."""
    real_open = io.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            raise AssertionError(f"File opened for writing: {file!r} (mode {mode!r})")
        return real_open(file, mode, *args, **kwargs)

    def fail_write(*args, **kwargs):
        raise AssertionError("Disk write attempted")

    with mock.patch("io.open", guarded_open), mock.patch("builtins.open", guarded_open), \
            mock.patch("pathlib.Path.write_text", fail_write), \
            mock.patch("pathlib.Path.write_bytes", fail_write):
        yield


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# Buggy app matching the problems in test_report.json and review_report.json.
INDEX_HTML = """<!DOCTYPE html>
<html>
<head><link rel="stylesheet" href="style.css"></head>
<body>
  <input id="todo-input" data-testid="todo-input" placeholder="New task">
  <button data-testid="add-btn">Add</button>
  <ul data-testid="todo-list"></ul>
  <script src="app.js"></script>
</body>
</html>"""

STYLE_CSS = ".done { text-decoration: line-through; }"

APP_JS = """function loadTasks() { return JSON.parse(localStorage.getItem('todo.tasks') || '[]'); }
function saveTasks(t) { localStorage.setItem('todo.tasks', JSON.stringify(t)); }
function addTask(text) { tasks.push({ id: Date.now().toString(), text: text, completed: false }); }
function renderTasks() { li.innerHTML = task.text; }"""

FIXED_APP_JS = """const STORAGE_KEY = 'todo.tasks';
function loadTasks() { return JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]'); }
function saveTasks(t) { localStorage.setItem(STORAGE_KEY, JSON.stringify(t)); }
function addTask(text) { if (!text.trim()) return; tasks.push({ id: Date.now().toString(), text: text.trim(), completed: false }); }
function renderTasks() { span.textContent = task.text; del.dataset.testid = 'delete-btn'; }
document.addEventListener('DOMContentLoaded', () => { tasks = loadTasks(); renderTasks(); });"""

FIXED_INDEX_HTML = INDEX_HTML.replace(
    '<input id="todo-input"', '<label for="todo-input">Task</label>\n  <input id="todo-input"'
)

CURRENT_FILES = [
    {"path": "index.html", "content": INDEX_HTML},
    {"path": "style.css", "content": STYLE_CSS},
    {"path": "app.js", "content": APP_JS},
]


class FakeLLM:
    """Answers each prompt for the file it asks for: new content, None (NO CHANGE), a raw
    string starting with '<<<' or '{', or an exception. Lists are used one answer per call."""

    def __init__(self, answers=None, default=None):
        self.answers = {p: (list(a) if isinstance(a, list) else [a]) for p, a in (answers or {}).items()}
        self.default = default
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        path = requested_path(prompt)
        queue = self.answers.get(path)
        answer = (queue.pop(0) if len(queue) > 1 else queue[0]) if queue else self.default
        if isinstance(answer, BaseException):
            raise answer
        if answer is None:
            return f"<<<NO CHANGE {path}>>>"
        if answer.startswith(("<<<", "{")):
            return answer
        return file_answer(path, answer)

    @property
    def requested(self):
        return [requested_path(p) for p in self.prompts]


PASSING = {"passed": True, "cases": [], "errors": []}


class RevisionAgentTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")
        self.test_report = load_fixture("test_report.json")      # errors in app.js
        self.review_report = load_fixture("review_report.json")  # RV-1/RV-3 app.js, RV-2 index.html
        self.files = copy.deepcopy(CURRENT_FILES)

    def run_agent(self, llm):
        return RevisionAgent(llm).run(
            self.requirements, self.architecture, self.files, self.test_report, self.review_report
        )

    def assert_rejected(self, llm, message_part):
        with self.assertRaises(RevisionAgentError) as ctx:
            self.run_agent(llm)
        self.assertIn(message_part, str(ctx.exception))
        return ctx.exception


class TestSuccessfulRevision(RevisionAgentTestBase):
    def test_only_reported_files_revised_in_generation_order(self):
        llm = FakeLLM({"index.html": FIXED_INDEX_HTML, "app.js": FIXED_APP_JS})
        result = self.run_agent(llm)
        self.assertEqual(llm.requested, ["index.html", "app.js"])  # style.css has no problem
        self.assertEqual(result["changed_paths"], ["index.html", "app.js"])
        self.assertEqual(result["files"], [
            {"path": "index.html", "content": FIXED_INDEX_HTML},
            {"path": "style.css", "content": STYLE_CSS},
            {"path": "app.js", "content": FIXED_APP_JS},
        ])

    def test_change_records_and_shape(self):
        result = self.run_agent(FakeLLM({"index.html": None, "app.js": FIXED_APP_JS}))
        self.assertEqual(set(result), {"files", "changed_paths", "changes"})
        self.assertEqual(result["changes"], [{"path": "app.js", "before": APP_JS, "after": FIXED_APP_JS}])

    def test_no_change_answer_and_same_content(self):
        result = self.run_agent(FakeLLM({"index.html": None, "app.js": APP_JS}))
        self.assertEqual(result["changed_paths"], [])
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["files"], CURRENT_FILES)

    def test_no_change_in_the_retry_keeps_a_usable_fix(self):
        fixed = FIXED_APP_JS + "\ndocument.getElementById('maybe');"
        llm = FakeLLM({"index.html": None, "app.js": [fixed, None]})
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            result = self.run_agent(llm)
        self.assertEqual(llm.requested, ["index.html", "app.js", "app.js"])
        self.assertIn("app.js: accepted with 1 unconfirmed finding(s)", logs.output[0])
        self.assertNotIn("If you answer NO CHANGE now", llm.prompts[1])
        self.assertIn("If you answer NO CHANGE now, your previous version is kept", llm.prompts[2])
        self.assertEqual(result["changed_paths"], ["app.js"])
        self.assertEqual(result["files"][2]["content"], fixed)

    def test_no_change_in_the_retry_never_keeps_a_fix_that_lost_a_test_id(self):
        broken = FIXED_INDEX_HTML.replace(' data-testid="todo-input"', "")
        llm = FakeLLM({"index.html": [broken, None], "app.js": FIXED_APP_JS})
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            result = self.run_agent(llm)
        self.assertEqual(llm.requested, ["index.html", "index.html", "app.js"])
        self.assertEqual(result["changed_paths"], ["app.js"])
        self.assertEqual(result["files"][0]["content"], INDEX_HTML)
        self.assertIn('data-testid="todo-input"', logs.output[0])

    def test_no_change_for_a_stylesheet_is_not_questioned(self):
        # The Developer asks again about unstyled dynamic elements; a revision must not.
        files = [dict(f, content="body { margin: 0; }") if f["path"] == "style.css" else
                 dict(f, content=f["content"] + "\nconst row = document.createElement('div');\nrow.className = 'bare';")
                 if f["path"] == "app.js" else f for f in CURRENT_FILES]
        review = {"approved": False, "issues": [{"id": "RV-1", "severity": "low", "file": "style.css", "paths": ["style.css"],
                                                 "description": "Spacing"}]}
        llm = FakeLLM({"style.css": None})
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            result = RevisionAgent(llm).run(self.requirements, self.architecture, files, {"passed": True, "cases": [], "errors": []}, review)
        self.assertEqual(llm.requested, ["style.css"])
        self.assertEqual(result["changed_paths"], [])

    def test_raw_code_needs_no_escaping(self):
        js = 'const s = "a \\"quoted\\" {{X}}";\nconst re = /\\d+\\n/;'
        result = self.run_agent(FakeLLM({"index.html": None, "app.js": js}))
        self.assertEqual(result["files"][2]["content"], js)

    def test_does_not_write_to_disk(self):
        # The default prompt template is read from disk inside the guard, so reading is allowed.
        with block_disk_writes():
            result = self.run_agent(FakeLLM({"index.html": None, "app.js": FIXED_APP_JS}))
        self.assertEqual(result["changed_paths"], ["app.js"])

    def test_guard_catches_writes(self):
        target = FIXTURES / "guard_check.txt"
        for write in (lambda: target.write_text("x"), lambda: target.write_bytes(b"x"),
                      lambda: open(target, "w"), lambda: target.open("a")):
            with block_disk_writes(), self.assertRaises(AssertionError):
                write()
        self.assertFalse(target.exists())

    def test_inputs_unchanged(self):
        originals = copy.deepcopy(
            (self.requirements, self.architecture, self.files, self.test_report, self.review_report)
        )
        result = self.run_agent(FakeLLM({"index.html": FIXED_INDEX_HTML, "app.js": FIXED_APP_JS}))
        self.assertEqual(
            (self.requirements, self.architecture, self.files, self.test_report, self.review_report),
            originals,
        )
        for new, old in zip(result["files"], self.files):
            self.assertIsNot(new, old)

    def test_later_file_sees_earlier_fix(self):
        self.review_report = {"approved": False, "issues": [
            {"id": "RV-1", "file": "app.js", "paths": ["index.html", "app.js"], "description": "id mismatch"}]}
        self.test_report = PASSING
        new_html = INDEX_HTML.replace('<ul data-testid="todo-list">', '<ul id="tasks" data-testid="todo-list">')
        llm = FakeLLM({"index.html": new_html, "app.js": FIXED_APP_JS})
        result = self.run_agent(llm)
        self.assertIn('<ul id="tasks"', llm.prompts[1])  # index.html is in app.js's context in full
        self.assertEqual(result["changed_paths"], ["index.html", "app.js"])

    def test_nothing_reported_means_no_call(self):
        llm = FakeLLM()
        result = RevisionAgent(llm).run(self.requirements, self.architecture, self.files, PASSING,
                                        {"approved": True, "issues": []})
        self.assertEqual(llm.prompts, [])
        self.assertEqual(result["files"], CURRENT_FILES)


class TestTargets(RevisionAgentTestBase):
    def targets(self, issues, test_report=None):
        return revision_targets(self.files, test_report or PASSING, {"approved": False, "issues": issues},
                                self.architecture)

    def test_targets_follow_paths_in_generation_order(self):
        self.assertEqual(self.targets([{"id": "RV-1", "file": "app.js", "paths": ["app.js", "style.css"]},
                                       {"id": "RV-2", "file": "index.html", "paths": ["index.html"]}]),
                         ["index.html", "app.js", "style.css"])

    def test_old_issue_without_paths_uses_file(self):
        self.assertEqual(self.targets([{"id": "RV-1", "file": "style.css"}]), ["style.css"])

    def test_general_or_unknown_issue_revises_every_file(self):
        everything = ["index.html", "app.js", "style.css"]
        self.assertEqual(self.targets([{"id": "RV-1", "file": "app.js", "paths": []}]), everything)
        self.assertEqual(self.targets([{"id": "RV-1", "file": "server.py"}]), everything)

    def test_test_errors(self):
        def report(**error):
            return {"passed": False, "cases": [], "errors": [dict({"case_id": "TC-1", "message": "x"}, **error)]}
        everything = ["index.html", "app.js", "style.css"]
        self.assertEqual(self.targets([], report(file="app.js")), ["app.js"])
        # A failing page brings its scripts: the behavior a browser test checks is in JavaScript.
        self.assertEqual(self.targets([], report(paths=["index.html"])), ["index.html", "app.js"])
        self.assertEqual(self.targets([], report()), everything)
        self.assertEqual(self.targets([], {"passed": False, "cases": [], "errors": []}), everything)

    def test_failing_page_scripts_are_targets_but_not_for_review_issues(self):
        report = {"passed": False, "cases": [], "errors": [{"case_id": "TC-1", "message": "x",
                                                           "paths": ["index.html"]}]}
        self.assertEqual(self.targets([], report), ["index.html", "app.js"])
        # A review issue names exactly the files to change: no scripts are added for it.
        self.assertEqual(self.targets([{"id": "RV-1", "paths": ["index.html"]}]), ["index.html"])

    def test_order_uses_architect_depends_on(self):
        arch = {"files": [{"path": "a.js", "depends_on": ["b.js"]}, {"path": "b.js"},
                          {"path": "about.html"}, {"path": "index.html"}, {"path": "style.css"}]}
        self.assertEqual(revision_order(["style.css", "a.js", "b.js", "about.html", "index.html", "x.txt"], arch),
                         ["index.html", "about.html", "b.js", "a.js", "x.txt", "style.css"])


class TestPrompt(RevisionAgentTestBase):
    def setUp(self):
        super().setUp()
        self.prompt = build_prompt(
            self.requirements, self.architecture, self.files, self.test_report, self.review_report, path="app.js"
        )

    def test_contains_inputs(self):
        self.assertIn(self.requirements["id"], self.prompt)
        for criterion in self.requirements["acceptance_criteria"]:
            self.assertIn(criterion["text"], self.prompt)
        for entry in self.architecture["files"]:
            self.assertIn(entry["purpose"], self.prompt)
        for name, value in self.architecture["test_ids"].items():
            self.assertIn(f"- {name}: {value}", self.prompt)
        for error in self.test_report["errors"]:
            self.assertIn(error["message"], self.prompt)

    def test_contains_the_file_and_the_others(self):
        self.assertIn(f"=== app.js ===\n{APP_JS}\n=== end of app.js ===", self.prompt)
        self.assertIn("revise ONE file: app.js", self.prompt)
        self.assertIn(INDEX_HTML, self.prompt)  # the page that loads app.js is given in full

    def test_contains_review_issues_for_the_file_only(self):
        for issue in self.review_report["issues"]:
            if issue["file"] == "app.js":
                self.assertIn(json.dumps(issue["description"]), self.prompt)
            else:
                self.assertNotIn(f'"id": "{issue["id"]}"', self.prompt)

    def test_output_format_is_raw_with_no_change(self):
        self.assertIn("<<<FILE app.js>>>", self.prompt)
        self.assertIn("<<<END FILE app.js>>>", self.prompt)
        self.assertIn("<<<NO CHANGE app.js>>>", self.prompt)
        self.assertNotIn("JSON object", self.prompt.split("OUTPUT FORMAT")[0].split("Rules:")[1])

    def test_rules(self):
        self.assertNotIn("{{", self.prompt)
        self.assertIn("Keep the existing visual design", self.prompt)
        self.assertIn("Do not change the design unless TEST REPORT or REVIEW ISSUES reports", self.prompt)

    def test_prompt_sent_to_llm(self):
        llm = FakeLLM({"index.html": None, "app.js": None})
        self.run_agent(llm)
        self.assertEqual(llm.prompts[1], self.prompt)

    def test_failing_steps_are_spelled_out_with_the_failed_one_marked(self):
        report = {"passed": False, "cases": [], "errors": [{
            "case_id": "F-2:TC-1", "criterion_id": "AC-4", "message": "step[2] (assert_text): expected '100'",
            "paths": ["index.html"], "failed_step": 2,
            "steps": [{"op": "click", "test_id": "start-btn"}, {"op": "click", "test_id": "submit-btn"},
                      {"op": "assert_text", "test_id": "score", "equals": "100"}],
        }]}
        text = failed_steps_text(report)
        self.assertIn("F-2:TC-1 (AC-4): step[2] (assert_text): expected '100'", text)
        self.assertIn('step[1] {"op": "click", "test_id": "submit-btn"}\n', text)
        self.assertTrue(text.endswith('step[2] {"equals": "100", "op": "assert_text", "test_id": "score"}  >> FAILED'))
        self.assertEqual(text.count(">> FAILED"), 1)
        prompt = build_prompt(self.requirements, self.architecture, self.files, report,
                              self.review_report, path="app.js")
        self.assertIn(text, prompt)

    def test_failing_steps_without_steps_or_errors(self):
        self.assertEqual(failed_steps_text({"passed": True, "cases": [], "errors": []}),
                         "(no failing test steps reported)")
        text = failed_steps_text({"errors": [{"case_id": "TC-9", "message": "browser error: x"}]})
        self.assertEqual(text, "TC-9 (no criterion): browser error: x\n  (steps not reported)")

    def test_long_step_is_shortened(self):
        text = failed_steps_text({"errors": [{"case_id": "TC-1", "message": "m", "failed_step": 0,
                                              "steps": [{"op": "fill", "test_id": "t", "value": "x" * 1000}]}]})
        self.assertLess(len(text), 400)
        self.assertIn("...  >> FAILED", text)

    def test_passing_tests_are_listed_as_working_behavior(self):
        self.assertIn("PASSING TESTS", self.prompt)
        for case in self.test_report["cases"]:
            line = f"- {case['id']} ({case['criterion_id']}): {case['description']}"
            (self.assertIn if case["status"] == "passed" else self.assertNotIn)(line, self.prompt)
        self.assertEqual(passing_tests_text({"cases": []}), "(no passing tests)")

    def test_rule_against_satisfying_a_wrong_test(self):
        self.assertIn("A failing test can itself be wrong.", self.prompt)
        self.assertIn("answer NO CHANGE", self.prompt)

    def test_marker_like_text_kept_literal(self):
        self.files[2]["content"] = "// {{REVIEW_ISSUES}} {{TEST_REPORT}}"
        self.review_report = {"approved": False, "issues": [{"id": "RV-9", "description": "{{FILE}}"}]}
        prompt = build_prompt(self.requirements, self.architecture, self.files,
                              self.test_report, self.review_report, path="app.js")
        self.assertIn("// {{REVIEW_ISSUES}} {{TEST_REPORT}}", prompt)
        self.assertIn('"description": "{{FILE}}"', prompt)
        self.assertEqual(prompt.count('"id": "RV-9"'), 1)

    def test_invalid_inputs_rejected(self):
        for args, part in (
            (([], self.test_report, self.review_report), "non-empty list"),
            ((self.files, None, self.review_report), "test_report must be"),
            ((self.files + [self.files[0]], self.test_report, self.review_report), "Duplicate path"),
            ((self.files, self.test_report, {"issues": ["x"]}), "list of objects"),
        ):
            with self.subTest(part=part), self.assertRaises(RevisionAgentError) as ctx:
                build_prompt(self.requirements, self.architecture, args[0], args[1], args[2], path="app.js")
            self.assertIn(part, str(ctx.exception))
        with self.assertRaises(RevisionAgentError) as ctx:
            build_prompt(self.requirements, self.architecture, self.files, self.test_report, self.review_report,
                         path="server.py")
        self.assertIn("not one of the current files", str(ctx.exception))

    def test_non_serializable_report(self):
        self.test_report = dict(self.test_report, finished_at=datetime.datetime(2026, 12, 1))
        with self.assertRaises(RevisionAgentError) as ctx:
            self.run_agent(FakeLLM())
        self.assertIn("test_report cannot be serialized to JSON", str(ctx.exception))

    def test_missing_template_file(self):
        with self.assertRaises(RevisionAgentError) as ctx:
            load_prompt_template(FIXTURES / "does_not_exist.txt")
        self.assertIn("Cannot read prompt template", str(ctx.exception))


class TestBadAnswers(RevisionAgentTestBase):
    def test_invalid_answer_is_asked_once_more(self):
        llm = FakeLLM({"index.html": None, "app.js": [f"<<<FILE app.js>>>\n{FIXED_APP_JS}", FIXED_APP_JS]})
        result = self.run_agent(llm)
        self.assertEqual(llm.requested, ["index.html", "app.js", "app.js"])
        self.assertIn("cut off", llm.prompts[2])
        self.assertEqual(result["changed_paths"], ["app.js"])

    def test_still_invalid_after_retry_fails_without_partial_result(self):
        llm = FakeLLM({"index.html": FIXED_INDEX_HTML, "app.js": '{"files": []}'})
        error = self.assert_rejected(llm, "Revision of app.js failed")
        self.assertIn("raw code was requested", str(error))
        self.assertEqual(self.files, CURRENT_FILES)

    def test_wrong_file_marker(self):
        self.assert_rejected(FakeLLM({"index.html": None, "app.js": file_answer("style.css", "x")}),
                             "Wrong file")

    def test_removed_test_id_is_asked_once_more(self):
        no_ids = INDEX_HTML.replace(' data-testid="add-btn"', "")
        llm = FakeLLM({"index.html": [no_ids, FIXED_INDEX_HTML], "app.js": None})
        result = self.run_agent(llm)
        self.assertEqual(llm.requested, ["index.html", "index.html", "app.js"])
        self.assertIn('removed data-testid="add-btn"', llm.prompts[1])
        self.assertEqual(result["changed_paths"], ["index.html"])

    def test_removed_test_id_twice_fails(self):
        no_ids = INDEX_HTML.replace(' data-testid="add-btn"', "")
        self.assert_rejected(FakeLLM({"index.html": no_ids, "app.js": None}), 'removed data-testid="add-btn"')

    def test_llm_exception_wrapped(self):
        llm = FakeLLM({"index.html": ConnectionError("network down")})
        error = self.assert_rejected(llm, "Revision of index.html failed: LLM call failed: network down")
        self.assertIsInstance(error.__cause__, ConnectionError)

    def test_unsafe_current_file_paths_rejected(self):
        for path, message in {"../app.js": "path traversal", "/app.js": "absolute path",
                              "app.js:stream": "alternate data stream", "CON": "reserved Windows device name",
                              "app.js.": "ending with a space or dot"}.items():
            with self.subTest(path=path):
                self.files = copy.deepcopy(CURRENT_FILES) + [{"path": path, "content": "x"}]
                llm = FakeLLM()
                with self.assertRaises(RevisionAgentError) as ctx:
                    self.run_agent(llm)
                self.assertIn("current files[3].path", str(ctx.exception))
                self.assertIn(message, str(ctx.exception))
                self.assertEqual(llm.prompts, [])

    def test_valid_relative_paths_still_accepted(self):
        self.files = [{"path": p, "content": "old"} for p in ("index.html", "css/style.css", "js/app.js")]
        self.review_report = {"approved": False, "issues": [
            {"id": "RV-1", "file": "js/app.js", "paths": ["js/app.js", "css/style.css"]}]}
        self.test_report = PASSING
        self.architecture = dict(self.architecture, test_ids={})
        result = self.run_agent(FakeLLM({"css/style.css": "new", "js/app.js": "new"}))
        self.assertEqual(result["changed_paths"], ["css/style.css", "js/app.js"])


class TestHelpers(unittest.TestCase):
    def test_apply_updates(self):
        files = [{"path": "a.js", "content": "1"}, {"path": "b.js", "content": "2"}]
        result = apply_updates(files, {"b.js": "3"})
        self.assertEqual(result["changed_paths"], ["b.js"])
        self.assertEqual(files[1]["content"], "2")

    def test_check_revision_findings(self):
        arch = {"test_ids": {"add": "add-btn"}}
        files = [{"path": "index.html", "content": '<button data-testid="add-btn">Add</button>'},
                 {"path": "app.js", "content": ""}]
        self.assertEqual(check_revision(arch, "index.html", files[0]["content"], files), [])
        found = check_revision(arch, "index.html", '<button>Add</button><script src="x.js"></script>', files)
        self.assertEqual([f.required for f in found], [True, False])
        found = check_revision(arch, "app.js", "document.getElementById('nope');", files)
        self.assertEqual([f.required for f in found], [False])


if __name__ == "__main__":
    unittest.main()


class TestSetupGapHint(unittest.TestCase):
    """A failure from missing test setup (no login before a hidden screen) is told apart
    from an app bug in the prompt, without touching the code."""

    FILES = [
        {"path": "index.html", "content": '<section id="auth"><button data-testid="login-btn">Log in</button></section>'
                                          '<section id="dash" hidden><button data-testid="start-quiz">Start</button>'
                                          '</section><script src="app.js"></script>'},
        {"path": "app.js", "content": "document.getElementById('dash');"},
    ]

    def error(self, steps, failed=0, message=None):
        if message is None:
            message = f"step[{failed}] ({steps[failed]['op']}) timed out: Timeout 5000ms exceeded."
        return {"case_id": "F-2:TC-1", "criterion_id": "AC-4", "message": message,
                "paths": ["index.html"], "steps": steps, "failed_step": failed}

    def test_first_step_timeout_on_existing_element_gets_the_note(self):
        error = self.error([{"op": "click", "test_id": "start-quiz"}])
        hint = setup_gap_hint(error, self.FILES)
        self.assertIn('data-testid="start-quiz" exists in the app', hint)
        text = failed_steps_text({"errors": [error]}, self.FILES)
        self.assertTrue(text.endswith(hint))
        self.assertIn(">> FAILED\n  note: possible missing test setup", text)

    def test_only_goto_and_assertions_before_still_count_as_no_setup(self):
        steps = [{"op": "goto", "path": "index.html"}, {"op": "assert_visible", "test_id": "login-btn"},
                 {"op": "click", "test_id": "start-quiz"}]
        self.assertIsNotNone(setup_gap_hint(self.error(steps, failed=2), self.FILES))

    def test_no_note_when_an_earlier_step_acted(self):
        steps = [{"op": "click", "test_id": "login-btn"}, {"op": "click", "test_id": "start-quiz"}]
        self.assertIsNone(setup_gap_hint(self.error(steps, failed=1), self.FILES))

    def test_no_note_when_the_element_is_missing_from_the_app(self):
        self.assertIsNone(setup_gap_hint(self.error([{"op": "click", "test_id": "no-such-id"}]), self.FILES))

    def test_no_note_for_failed_assertions_or_assert_hidden(self):
        wrong_text = self.error([{"op": "assert_text", "test_id": "start-quiz", "equals": "Go"}],
                                message="step[0] (assert_text): expected 'Go', got 'Start'")
        self.assertIsNone(setup_gap_hint(wrong_text, self.FILES))
        self.assertIsNone(setup_gap_hint(self.error([{"op": "assert_hidden", "test_id": "start-quiz"}]), self.FILES))

    def test_no_note_without_files_or_step_index(self):
        error = self.error([{"op": "click", "test_id": "start-quiz"}])
        self.assertIsNone(setup_gap_hint(error, None))
        self.assertIsNone(setup_gap_hint(dict(error, failed_step=None), self.FILES))
        self.assertIsNone(setup_gap_hint(dict(error, failed_step=5), self.FILES))
        self.assertNotIn("note:", failed_steps_text({"errors": [error]}))

    def test_prompt_has_the_fresh_start_rule_and_the_note(self):
        requirements = {"id": "REQ-1", "acceptance_criteria": []}
        architecture = {"files": [{"path": "index.html"}, {"path": "app.js"}],
                        "test_ids": {"start": "start-quiz", "login": "login-btn"}}
        report = {"passed": False, "cases": [], "errors": [self.error([{"op": "click", "test_id": "start-quiz"}])]}
        prompt = build_prompt(requirements, architecture, self.FILES, report,
                              {"approved": True, "issues": []}, path="app.js")
        self.assertIn("Every test case starts in a fresh browser with empty storage", prompt)
        self.assertIn("note: possible missing test setup", prompt)


class TestRevisionKeepsStyles(unittest.TestCase):
    """A revised stylesheet that drops the rules of classes the app still uses gets a finding,
    so Revision asks once more, as the Developer does for an existing file."""

    CSS = ":root { --accent: #7c3aed; }\n.card { padding: 1rem; }\n.option-item { color: var(--accent); }\n" \
          ".option-item.selected { border: 2px solid var(--accent); }\n"
    FILES = [
        {"path": "index.html", "content": '<div class="card" data-testid="quiz"></div>'
                                          '<link rel="stylesheet" href="style.css"><script src="app.js"></script>'},
        {"path": "app.js", "content": "const b = document.createElement('button'); b.className = 'option-item';"
                                      " b.classList.add('selected');"},
        {"path": "style.css", "content": CSS},
    ]
    ARCH = {"files": [{"path": "index.html"}, {"path": "app.js"}, {"path": "style.css"}],
            "test_ids": {"quiz": "quiz"}}

    def test_dropped_rules_of_used_classes_are_found(self):
        dropped = ":root { --accent: #7c3aed; }\n.card { padding: 1rem; }\n.history-item { margin: 0; }\n"
        messages = [f.message for f in check_revision(self.ARCH, "style.css", dropped, self.FILES)]
        self.assertTrue(any("removed the styles of classes that are still used: option-item, selected" in m
                            for m in messages), messages)
        self.assertTrue(all(not f.required for f in check_revision(self.ARCH, "style.css", dropped, self.FILES)))

    def test_adding_rules_and_keeping_old_ones_is_fine(self):
        added = self.CSS + ".history-item { margin: 0; }\n"
        self.assertEqual(check_revision(self.ARCH, "style.css", added, self.FILES), [])

    def test_removed_custom_property_still_used(self):
        no_var = self.CSS.replace(":root { --accent: #7c3aed; }\n", "")
        messages = [f.message for f in check_revision(self.ARCH, "style.css", no_var, self.FILES)]
        self.assertTrue(any("custom properties that are still used: --accent" in m for m in messages), messages)

    def test_agent_asks_again_and_keeps_the_complete_stylesheet(self):
        dropped = ".card { padding: 1rem; }\n"
        fixed = self.CSS + ".review-item { margin: 0; }\n"
        answers = iter([f"<<<FILE style.css>>>\n{dropped}\n<<<END FILE style.css>>>",
                        f"<<<FILE style.css>>>\n{fixed}\n<<<END FILE style.css>>>"])
        prompts = []

        def llm(prompt):
            prompts.append(prompt)
            return next(answers)

        review = {"approved": False, "issues": [{"id": "RV-1", "file": "style.css", "paths": ["style.css"],
                                                 "description": "Style .review-item."}]}
        result = RevisionAgent(llm).run({"id": "REQ-1", "acceptance_criteria": []}, self.ARCH,
                                        self.FILES, {"passed": True, "cases": [], "errors": []}, review)
        self.assertEqual(len(prompts), 2)
        self.assertIn("removed the styles of classes that are still used", prompts[1])
        self.assertEqual(result["changed_paths"], ["style.css"])
        self.assertEqual(result["files"][2]["content"], fixed)
