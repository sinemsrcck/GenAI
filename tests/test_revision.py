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
    load_prompt_template,
    parse_response,
)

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


def response(files):
    return json.dumps({"files": files})


class RevisionAgentTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")
        self.test_report = load_fixture("test_report.json")
        self.review_report = load_fixture("review_report.json")
        self.files = copy.deepcopy(CURRENT_FILES)

    def run_agent(self, raw):
        llm = mock.Mock(return_value=raw)
        return RevisionAgent(llm).run(
            self.requirements, self.architecture, self.files, self.test_report, self.review_report
        )

    def assert_rejected(self, raw, message_part):
        with self.assertRaises(RevisionAgentError) as ctx:
            self.run_agent(raw)
        self.assertIn(message_part, str(ctx.exception))


class TestSuccessfulRevision(RevisionAgentTestBase):
    def test_targeted_single_file(self):
        result = self.run_agent(response([{"path": "app.js", "content": FIXED_APP_JS}]))
        self.assertEqual(result["changed_paths"], ["app.js"])
        self.assertEqual(result["files"], [
            {"path": "index.html", "content": INDEX_HTML},
            {"path": "style.css", "content": STYLE_CSS},
            {"path": "app.js", "content": FIXED_APP_JS},
        ])

    def test_multiple_files(self):
        result = self.run_agent(response([
            {"path": "app.js", "content": FIXED_APP_JS},
            {"path": "index.html", "content": FIXED_INDEX_HTML},
        ]))
        # changed_paths follows the order of the current files, not the LLM response.
        self.assertEqual(result["changed_paths"], ["index.html", "app.js"])
        contents = {f["path"]: f["content"] for f in result["files"]}
        self.assertEqual(contents, {
            "index.html": FIXED_INDEX_HTML, "style.css": STYLE_CSS, "app.js": FIXED_APP_JS,
        })

    def test_unchanged_files_preserved_exactly(self):
        result = self.run_agent(response([{"path": "app.js", "content": FIXED_APP_JS}]))
        by_path = {f["path"]: f["content"] for f in result["files"]}
        self.assertEqual(by_path["index.html"], INDEX_HTML)
        self.assertEqual(by_path["style.css"], STYLE_CSS)
        self.assertEqual([f["path"] for f in result["files"]], ["index.html", "style.css", "app.js"])

    def test_change_records(self):
        result = self.run_agent(response([
            {"path": "index.html", "content": FIXED_INDEX_HTML},
            {"path": "app.js", "content": FIXED_APP_JS},
        ]))
        self.assertEqual(result["changes"], [
            {"path": "index.html", "before": INDEX_HTML, "after": FIXED_INDEX_HTML},
            {"path": "app.js", "before": APP_JS, "after": FIXED_APP_JS},
        ])

    def test_result_shape(self):
        result = self.run_agent(response([{"path": "app.js", "content": FIXED_APP_JS}]))
        self.assertEqual(set(result), {"files", "changed_paths", "changes"})

    def test_does_not_write_to_disk(self):
        # The default prompt template is read from disk inside the guard, so reading is allowed.
        with block_disk_writes():
            result = self.run_agent(response([{"path": "app.js", "content": FIXED_APP_JS}]))
        self.assertEqual(result["changed_paths"], ["app.js"])

    def test_guard_catches_writes(self):
        target = FIXTURES / "guard_check.txt"
        for write in (lambda: target.write_text("x"), lambda: target.write_bytes(b"x"),
                      lambda: open(target, "w"), lambda: target.open("a")):
            with block_disk_writes(), self.assertRaises(AssertionError):
                write()
        self.assertFalse(target.exists())


class TestInputsNotMutated(RevisionAgentTestBase):
    def test_inputs_unchanged(self):
        originals = copy.deepcopy(
            (self.requirements, self.architecture, self.files, self.test_report, self.review_report)
        )
        result = self.run_agent(response([{"path": "app.js", "content": FIXED_APP_JS}]))
        self.assertEqual(
            (self.requirements, self.architecture, self.files, self.test_report, self.review_report),
            originals,
        )
        self.assertEqual(self.files[2]["content"], APP_JS)
        self.assertIsNot(result["files"], self.files)

    def test_result_does_not_share_file_dicts(self):
        result = self.run_agent(response([]))
        for new, old in zip(result["files"], self.files):
            self.assertIsNot(new, old)
        result["files"][0]["content"] = "changed"
        self.assertEqual(self.files[0]["content"], INDEX_HTML)


class TestNoChanges(RevisionAgentTestBase):
    def test_empty_files_list(self):
        result = self.run_agent(response([]))
        self.assertEqual(result["changed_paths"], [])
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["files"], CURRENT_FILES)

    def test_same_content_not_recorded(self):
        result = self.run_agent(response([{"path": "app.js", "content": APP_JS}]))
        self.assertEqual(result["changed_paths"], [])
        self.assertEqual(result["changes"], [])
        self.assertEqual(result["files"], CURRENT_FILES)

    def test_same_content_mixed_with_real_change(self):
        result = self.run_agent(response([
            {"path": "style.css", "content": STYLE_CSS},
            {"path": "app.js", "content": FIXED_APP_JS},
        ]))
        self.assertEqual(result["changed_paths"], ["app.js"])
        self.assertEqual(len(result["changes"]), 1)


class TestInvalidJson(RevisionAgentTestBase):
    def test_not_json(self):
        self.assert_rejected("I fixed app.js.", "not valid JSON")

    def test_markdown_fenced_json(self):
        self.assert_rejected("```json\n" + response([]) + "\n```", "not valid JSON")

    def test_empty_string(self):
        self.assert_rejected("", "not valid JSON")

    def test_non_string_response(self):
        self.assert_rejected(None, "must be a string")


class TestFieldValidation(RevisionAgentTestBase):
    def test_top_level_not_object(self):
        self.assert_rejected(json.dumps([]), "JSON object")

    def test_missing_files_key(self):
        self.assert_rejected(json.dumps({"changes": []}), "missing the 'files' key")

    def test_files_not_list(self):
        self.assert_rejected(json.dumps({"files": {"app.js": FIXED_APP_JS}}), "'files' must be a list")

    def test_entry_not_object(self):
        self.assert_rejected(response(["app.js"]), "files[0] must be an object")

    def test_missing_path(self):
        self.assert_rejected(response([{"content": FIXED_APP_JS}]), "missing the 'path' field")

    def test_missing_content(self):
        self.assert_rejected(response([{"path": "app.js"}]), "missing the 'content' field")

    def test_path_wrong_type(self):
        self.assert_rejected(response([{"path": ["app.js"], "content": "x"}]), "files[0].path must be a string")

    def test_content_wrong_type(self):
        self.assert_rejected(response([{"path": "app.js", "content": None}]), "files[0].content must be a string")

    def test_empty_path(self):
        self.assert_rejected(response([{"path": "", "content": "x"}]), "path is empty")


class TestFilePaths(RevisionAgentTestBase):
    def test_unknown_file(self):
        self.assert_rejected(response([{"path": "utils.js", "content": "x"}]), "not in current files: 'utils.js'")

    def test_duplicate_file(self):
        entry = {"path": "app.js", "content": FIXED_APP_JS}
        self.assert_rejected(response([entry, entry]), "Duplicate file")

    def test_posix_absolute(self):
        self.assert_rejected(response([{"path": "/app.js", "content": "x"}]), "absolute path")

    def test_windows_absolute(self):
        self.assert_rejected(response([{"path": "C:\\app.js", "content": "x"}]), "absolute path")

    def test_unc_path(self):
        self.assert_rejected(response([{"path": "\\\\server\\share\\app.js", "content": "x"}]), "absolute path")

    def test_traversal(self):
        self.assert_rejected(response([{"path": "../app.js", "content": "x"}]), "path traversal")

    def test_traversal_windows(self):
        self.assert_rejected(response([{"path": "assets\\..\\..\\app.js", "content": "x"}]), "path traversal")


class TestEmptyContent(RevisionAgentTestBase):
    def test_empty_content(self):
        self.assert_rejected(response([{"path": "app.js", "content": ""}]), "File content is empty: 'app.js'")

    def test_whitespace_content(self):
        self.assert_rejected(response([{"path": "style.css", "content": " \n"}]), "File content is empty")


class TestNoPartialResult(RevisionAgentTestBase):
    def test_valid_entry_followed_by_invalid(self):
        raw = response([
            {"path": "app.js", "content": FIXED_APP_JS},
            {"path": "new.js", "content": "x"},
        ])
        self.assert_rejected(raw, "not in current files")
        self.assertEqual(self.files, CURRENT_FILES)


class TestLLMFailure(RevisionAgentTestBase):
    def test_llm_exception_wrapped(self):
        llm = mock.Mock(side_effect=ConnectionError("network down"))
        with self.assertRaises(RevisionAgentError) as ctx:
            RevisionAgent(llm).run(
                self.requirements, self.architecture, self.files, self.test_report, self.review_report
            )
        self.assertIn("LLM call failed: network down", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, ConnectionError)


class TestPrompt(RevisionAgentTestBase):
    def setUp(self):
        super().setUp()
        self.prompt = build_prompt(
            self.requirements, self.architecture, self.files, self.test_report, self.review_report
        )

    def test_contains_requirements(self):
        self.assertIn(self.requirements["id"], self.prompt)
        for criterion in self.requirements["acceptance_criteria"]:
            self.assertIn(criterion["text"], self.prompt)

    def test_contains_architecture(self):
        for entry in self.architecture["files"]:
            self.assertIn(entry["purpose"], self.prompt)
        self.assertIn(self.architecture["design"]["storage_key"], self.prompt)

    def test_contains_test_ids(self):
        for name, value in self.architecture["test_ids"].items():
            self.assertIn(f"- {name}: {value}", self.prompt)

    def test_contains_current_files(self):
        self.assertIn(json.dumps(APP_JS), self.prompt)
        self.assertIn(json.dumps(INDEX_HTML), self.prompt)

    def test_contains_test_report(self):
        for case in self.test_report["cases"]:
            if case["message"]:
                self.assertIn(case["message"], self.prompt)
        for error in self.test_report["errors"]:
            self.assertIn(error["message"], self.prompt)

    def test_contains_review_report(self):
        for issue in self.review_report["issues"]:
            self.assertIn(issue["id"], self.prompt)
            # Reports are embedded as JSON, so quotes inside strings are escaped.
            self.assertIn(json.dumps(issue["description"]), self.prompt)
            self.assertIn(json.dumps(issue["suggestion"]), self.prompt)

    def test_no_placeholders_left(self):
        self.assertNotIn("{{", self.prompt)

    def test_design_preservation_rule_in_prompt(self):
        self.assertIn("Keep the existing visual design", self.prompt)
        self.assertIn("Do not change the design unless TEST REPORT or REVIEW REPORT reports", self.prompt)
        self.assertIn("When you fix a functional bug, keep the color palette, the card layout", self.prompt)

    def test_prompt_sent_to_llm(self):
        llm = mock.Mock(return_value=response([]))
        RevisionAgent(llm).run(
            self.requirements, self.architecture, self.files, self.test_report, self.review_report
        )
        llm.assert_called_once_with(self.prompt)

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(RevisionAgentError):
            build_prompt(self.requirements, self.architecture, [], self.test_report, self.review_report)
        with self.assertRaises(RevisionAgentError):
            build_prompt(self.requirements, self.architecture, self.files, None, self.review_report)
        with self.assertRaises(RevisionAgentError):
            build_prompt(self.requirements, self.architecture, self.files + [self.files[0]],
                         self.test_report, self.review_report)


# --- Regression tests for the technical audit findings ---

class TestPathSafetyHardening(RevisionAgentTestBase):
    """Finding 1: Windows/POSIX path safety for LLM output and current file paths."""

    UNSAFE_PATHS = {
        "\\app.js": "absolute path",
        "app.js:stream": "alternate data stream",
        "app\x00.js": "NUL character",
        "CON": "reserved Windows device name",
        "prn.html": "reserved Windows device name",
        "js/com1.js": "reserved Windows device name",
        "app.js ": "ending with a space or dot",
        "app.js.": "ending with a space or dot",
        "js./app.js": "ending with a space or dot",
    }

    def test_unsafe_llm_paths_rejected(self):
        for path, message in self.UNSAFE_PATHS.items():
            with self.subTest(path=path):
                self.assert_rejected(response([{"path": path, "content": "x"}]), message)

    def test_unsafe_current_file_paths_rejected(self):
        for path, message in dict(self.UNSAFE_PATHS, **{"../app.js": "path traversal",
                                                      "/app.js": "absolute path"}).items():
            with self.subTest(path=path):
                self.files = copy.deepcopy(CURRENT_FILES) + [{"path": path, "content": "x"}]
                llm = mock.Mock(return_value=response([]))
                with self.assertRaises(RevisionAgentError) as ctx:
                    RevisionAgent(llm).run(self.requirements, self.architecture, self.files,
                                           self.test_report, self.review_report)
                self.assertIn("current files[3].path", str(ctx.exception))
                self.assertIn(message, str(ctx.exception))
                llm.assert_not_called()

    def test_valid_relative_paths_still_accepted(self):
        self.files = [{"path": p, "content": "old"} for p in
                      ("index.html", "css/style.css", "js\\app.js", "console.js", "com10.js")]
        result = self.run_agent(response([{"path": "css/style.css", "content": "new"},
                                          {"path": "js\\app.js", "content": "new"}]))
        self.assertEqual(result["changed_paths"], ["css/style.css", "js\\app.js"])


class TestErrorWrapping(RevisionAgentTestBase):
    """Finding 2: serialization, recursion and template read errors become RevisionAgentError."""

    def test_non_serializable_report(self):
        self.test_report = dict(self.test_report, finished_at=datetime.datetime(2026, 12, 1))
        with self.assertRaises(RevisionAgentError) as ctx:
            self.run_agent(response([]))
        self.assertIn("test_report cannot be serialized to JSON", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TypeError)

    def test_deeply_nested_response(self):
        with self.assertRaises(RevisionAgentError) as ctx:
            self.run_agent("[" * 100000 + "]" * 100000)
        self.assertIn("nested too deeply", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, RecursionError)

    def test_missing_template_file(self):
        with self.assertRaises(RevisionAgentError) as ctx:
            load_prompt_template(FIXTURES / "does_not_exist.txt")
        self.assertIn("Cannot read prompt template", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, FileNotFoundError)


class TestPlaceholderInjection(RevisionAgentTestBase):
    """Finding 3: markers are replaced in one pass; marker-like text in data is kept."""

    def test_marker_in_file_content_kept_literal(self):
        self.files[2]["content"] = "// {{REVIEW_REPORT}} {{TEST_REPORT}}"
        prompt = build_prompt(self.requirements, self.architecture, self.files,
                              self.test_report, self.review_report)
        self.assertIn("// {{REVIEW_REPORT}} {{TEST_REPORT}}", prompt)
        self.assertEqual(prompt.count('"id": "RV-1"'), 1)
        self.assertEqual(prompt.count('"id": "TC-1"'), 1)

    def test_marker_in_report_kept_literal(self):
        self.review_report = {"approved": False, "issues": [{"id": "RV-9", "description": "{{FILES}}"}]}
        prompt = build_prompt(self.requirements, self.architecture, self.files,
                              self.test_report, self.review_report)
        self.assertIn('"description": "{{FILES}}"', prompt)
        self.assertEqual(prompt.count(json.dumps(APP_JS)), 1)


class TestDuplicateJsonKeys(RevisionAgentTestBase):
    """Finding 4: duplicate keys are rejected at every nesting level."""

    def test_duplicate_top_level_key(self):
        raw = '{"files": [{"path": "app.js", "content": "fixed"}], "files": []}'
        self.assert_rejected(raw, "duplicate key: 'files'")

    def test_duplicate_key_in_file_entry(self):
        raw = '{"files": [{"path": "app.js", "content": "a", "content": "b"}]}'
        self.assert_rejected(raw, "duplicate key: 'content'")

    def test_duplicate_key_deeply_nested(self):
        raw = '{"files": [], "notes": [{"x": {"y": 1, "y": 1}}]}'
        self.assert_rejected(raw, "duplicate key: 'y'")


class TestInvalidJsonNumbers(RevisionAgentTestBase):
    """NaN/Infinity constants, out-of-range floats and over-long integers become RevisionAgentError."""

    def with_extra(self, literal):
        return '{"files": [{"path": "app.js", "content": "fixed"}], "meta": {"value": %s}}' % literal

    def test_valid_extra_numbers_still_accepted(self):
        result = self.run_agent(self.with_extra("[1, -2.5, 3e10]"))
        self.assertEqual(result["changed_paths"], ["app.js"])

    def test_constants_rejected(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(literal=literal):
                self.assert_rejected(self.with_extra(literal), f"invalid constant: {literal}")

    def test_float_overflow_rejected(self):
        for literal in ("1e999", "-1e999"):
            with self.subTest(literal=literal):
                self.assert_rejected(self.with_extra(literal), "number out of range")

    def test_overlong_integer_wrapped(self):
        with self.assertRaises(RevisionAgentError) as ctx:
            self.run_agent(self.with_extra("1" * 5000))
        self.assertIn("could not be decoded", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, ValueError)

    def test_no_partial_result_on_invalid_number(self):
        self.assert_rejected(self.with_extra("NaN"), "invalid constant")
        self.assertEqual(self.files, CURRENT_FILES)


class TestUtf8Validation(RevisionAgentTestBase):
    """Finding 5: content and paths that cannot be encoded as UTF-8 are rejected."""

    def test_lone_surrogate_llm_content(self):
        self.assert_rejected(response([{"path": "app.js", "content": "x = '\udfff';"}]),
                             "File content of 'app.js' is not valid UTF-8")

    def test_lone_surrogate_llm_path(self):
        self.assert_rejected(response([{"path": "app\ud800.js", "content": "x"}]),
                             "files[0].path is not valid UTF-8")

    def test_lone_surrogate_current_content(self):
        self.files[1]["content"] = "body { content: '\ud800'; }"
        self.assert_rejected(response([]), "current files[1].content is not valid UTF-8")

    def test_non_ascii_content_accepted(self):
        result = self.run_agent(response([{"path": "app.js", "content": "alert('Görev silindi ✓');"}]))
        self.assertEqual(result["changes"][0]["after"], "alert('Görev silindi ✓');")


class TestHelpers(unittest.TestCase):
    def test_parse_response_returns_updates(self):
        updates = parse_response(response([{"path": "app.js", "content": "x"}]), ["index.html", "app.js"])
        self.assertEqual(updates, {"app.js": "x"})

    def test_apply_updates(self):
        result = apply_updates(CURRENT_FILES, {"style.css": "body {}"})
        self.assertEqual(result["changed_paths"], ["style.css"])
        self.assertEqual(result["changes"], [{"path": "style.css", "before": STYLE_CSS, "after": "body {}"}])


if __name__ == "__main__":
    unittest.main()
