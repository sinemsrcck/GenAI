"""Tests for testing/runner.py.

REAL BROWSER: unlike the mock-LLM tests elsewhere in this repo, these tests launch
actual headless Chromium via Playwright and load real HTML/CSS/JS. Requires:
    pip install playwright && playwright install chromium
"""

import json
import unittest
from pathlib import Path

from testing.runner import ENTRY_FILE, TestRunner, TestRunnerError

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# A short timeout keeps the "not found" cases in these tests fast without making the
# real, successful steps flaky.
FAST_TIMEOUT_MS = 1000


def load_fixture(*parts):
    return json.loads((FIXTURES.joinpath(*parts)).read_text(encoding="utf-8"))


def runner(**kwargs):
    kwargs.setdefault("action_timeout_ms", FAST_TIMEOUT_MS)
    return TestRunner(**kwargs)


# --- Same buggy/fixed to-do app content as tests/test_developer_revision_flow.py, ---
# --- reused here to show the runner mechanically catches exactly those bugs.      ---

STYLE_CSS = """body { font-family: sans-serif; max-width: 480px; margin: 2rem auto; }
li { display: flex; gap: 0.5rem; align-items: center; }
li.done span { text-decoration: line-through; }
"""

BUGGY_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <title>To-Do List</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <h1>To-Do List</h1>
  <form id="todo-form">
    <input id="todo-input" data-testid="todo-input" type="text" placeholder="New task">
    <button type="submit" data-testid="add-btn">Add</button>
  </form>
  <ul id="todo-list" data-testid="todo-list"></ul>
  <script src="app.js"></script>
</body>
</html>
"""

BUGGY_APP_JS = """let tasks = [];

function loadTasks() {
  return JSON.parse(localStorage.getItem('todo.tasks') || '[]');
}

function saveTasks() {
  localStorage.setItem('todo.tasks', JSON.stringify(tasks));
}

function addTask(text) {
  tasks.push({ id: Date.now().toString(), text: text, completed: false });
  saveTasks();
  renderTasks();
}

function renderTasks() {
  const list = document.getElementById('todo-list');
  list.replaceChildren();
  tasks.forEach((task) => {
    const li = document.createElement('li');
    li.setAttribute('data-testid', 'todo-item');
    li.className = task.completed ? 'done' : '';

    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.checked = task.completed;
    checkbox.setAttribute('data-testid', 'todo-checkbox');
    checkbox.addEventListener('change', () => {
      task.completed = checkbox.checked;
      saveTasks();
      renderTasks();
    });

    const span = document.createElement('span');
    span.innerHTML = task.text;

    const del = document.createElement('button');
    del.textContent = 'Delete';
    del.addEventListener('click', () => {
      tasks = tasks.filter((t) => t.id !== task.id);
      saveTasks();
      renderTasks();
    });

    li.append(checkbox, span, del);
    list.appendChild(li);
  });
}

document.getElementById('todo-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const input = document.getElementById('todo-input');
  addTask(input.value);
  input.value = '';
});
"""

FIXED_INDEX_HTML = BUGGY_INDEX_HTML.replace(
    '    <input id="todo-input"',
    '    <label for="todo-input">New task</label>\n    <input id="todo-input"',
)

FIXED_APP_JS = (
    BUGGY_APP_JS
    .replace("let tasks = [];", "const STORAGE_KEY = 'todo.tasks';\nlet tasks = [];")
    .replace("localStorage.getItem('todo.tasks')", "localStorage.getItem(STORAGE_KEY)")
    .replace("localStorage.setItem('todo.tasks',", "localStorage.setItem(STORAGE_KEY,")
    .replace(
        "function addTask(text) {\n  tasks.push({ id: Date.now().toString(), text: text, completed: false });",
        "function addTask(text) {\n  const trimmed = text.trim();\n  if (!trimmed) {\n    return;\n  }\n"
        "  tasks.push({ id: Date.now().toString(), text: trimmed, completed: false });",
    )
    .replace("span.innerHTML = task.text;", "span.textContent = task.text;")
    .replace(
        "del.textContent = 'Delete';",
        "del.textContent = 'Delete';\n    del.setAttribute('data-testid', 'delete-btn');",
    )
    + "\ndocument.addEventListener('DOMContentLoaded', () => {\n"
      "  tasks = loadTasks();\n  renderTasks();\n});\n"
)


def files_for(index_html, app_js):
    return [
        {"path": "index.html", "content": index_html},
        {"path": "style.css", "content": STYLE_CSS},
        {"path": "app.js", "content": app_js},
    ]


BUGGY_FILES = files_for(BUGGY_INDEX_HTML, BUGGY_APP_JS)
FIXED_FILES = files_for(FIXED_INDEX_HTML, FIXED_APP_JS)
CASES = load_fixture("qa", "test_cases.json")["cases"]


class TestRunnerAgainstFixedApp(unittest.TestCase):
    """The revised app (same content Sinem's RevisionAgent produces) should pass every case."""

    @classmethod
    def setUpClass(cls):
        cls.report = runner().run(FIXED_FILES, CASES)

    def test_overall_passed(self):
        self.assertTrue(self.report["passed"])

    def test_no_errors(self):
        self.assertEqual(self.report["errors"], [])

    def test_every_case_passed(self):
        for case in self.report["cases"]:
            with self.subTest(case=case["id"]):
                self.assertEqual(case["status"], "passed")
                self.assertEqual(case["message"], "")

    def test_all_criteria_represented(self):
        self.assertEqual({c["criterion_id"] for c in self.report["cases"]},
                          {f"AC-{i}" for i in range(1, 6)})


class TestRunnerAgainstBuggyApp(unittest.TestCase):
    """The pre-revision app should fail exactly the cases tests/fixtures/developer/test_report.json
    says it fails: TC-2 (empty input), TC-4 (missing delete-btn testid), TC-5 (no reload-from-storage)."""

    @classmethod
    def setUpClass(cls):
        cls.report = runner().run(BUGGY_FILES, CASES)

    def status(self, case_id):
        return next(c for c in self.report["cases"] if c["id"] == case_id)["status"]

    def test_overall_not_passed(self):
        self.assertFalse(self.report["passed"])

    def test_valid_add_and_toggle_still_pass(self):
        self.assertEqual(self.status("TC-1"), "passed")
        self.assertEqual(self.status("TC-3"), "passed")

    def test_known_bugs_detected(self):
        self.assertEqual(self.status("TC-2"), "failed")
        self.assertEqual(self.status("TC-4"), "failed")
        self.assertEqual(self.status("TC-5"), "failed")

    def test_errors_reference_failing_cases(self):
        self.assertEqual({e["case_id"] for e in self.report["errors"]}, {"TC-2", "TC-4", "TC-5"})

    def test_failure_messages_are_specific(self):
        messages = {c["id"]: c["message"] for c in self.report["cases"]}
        self.assertIn("assert_count", messages["TC-2"])
        self.assertIn("click", messages["TC-4"])
        self.assertIn("assert_count", messages["TC-5"])


class TestInputValidation(unittest.TestCase):
    def test_empty_cases_rejected(self):
        with self.assertRaises(TestRunnerError) as ctx:
            runner().run(FIXED_FILES, [])
        self.assertIn("cases must be a non-empty list", str(ctx.exception))

    def test_missing_entry_file_rejected(self):
        files = [{"path": "style.css", "content": "body{}"}]
        with self.assertRaises(TestRunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn(f"must include a {ENTRY_FILE!r} entry point", str(ctx.exception))

    def test_duplicate_path_rejected(self):
        files = FIXED_FILES + [{"path": "index.html", "content": "<html></html>"}]
        with self.assertRaises(TestRunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("Duplicate path", str(ctx.exception))

    def test_path_traversal_rejected(self):
        files = FIXED_FILES + [{"path": "../evil.js", "content": "x"}]
        with self.assertRaises(TestRunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("path traversal", str(ctx.exception))

    def test_absolute_path_rejected(self):
        files = FIXED_FILES + [{"path": "/etc/passwd", "content": "x"}]
        with self.assertRaises(TestRunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("absolute path", str(ctx.exception))

    def test_missing_content_field_rejected(self):
        files = [{"path": "index.html"}]
        with self.assertRaises(TestRunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("files[0].content must be a string", str(ctx.exception))


# --- A tiny static page exercises every op once, independent of the to-do app's logic. ---

OPS_PAGE_HTML = """<!DOCTYPE html>
<html><body>
<input data-testid="name-input" type="text">
<button data-testid="submit-btn"
        onclick="document.querySelector('[data-testid=output]').textContent='clicked'">Go</button>
<span data-testid="output">idle</span>
<input type="checkbox" data-testid="agree-checkbox">
<div data-testid="hidden-box" style="display:none">secret</div>
<div data-testid="visible-box">shown</div>
</body></html>
"""

OPS_FILES = [{"path": "index.html", "content": OPS_PAGE_HTML}]


class TestEveryOpAgainstStaticPage(unittest.TestCase):
    def run_case(self, steps):
        case = {"id": "TC-OPS", "criterion_id": "AC-1", "description": "op coverage", "steps": steps}
        return runner().run(OPS_FILES, [case])

    def test_fill_and_press_do_not_error(self):
        report = self.run_case([
            {"op": "fill", "test_id": "name-input", "value": "hello"},
            {"op": "press", "test_id": "name-input", "key": "Enter"},
        ])
        self.assertTrue(report["passed"])

    def test_click_updates_output_text(self):
        report = self.run_case([
            {"op": "click", "test_id": "submit-btn"},
            {"op": "assert_text", "test_id": "output", "equals": "clicked"},
        ])
        self.assertTrue(report["passed"])

    def test_check_and_uncheck(self):
        report = self.run_case([
            {"op": "check", "test_id": "agree-checkbox"},
            {"op": "assert_checked", "test_id": "agree-checkbox", "checked": True},
            {"op": "uncheck", "test_id": "agree-checkbox"},
            {"op": "assert_checked", "test_id": "agree-checkbox", "checked": False},
        ])
        self.assertTrue(report["passed"])

    def test_visible_and_hidden(self):
        report = self.run_case([
            {"op": "assert_visible", "test_id": "visible-box"},
            {"op": "assert_hidden", "test_id": "hidden-box"},
        ])
        self.assertTrue(report["passed"])

    def test_wrong_assertion_fails_with_clear_message(self):
        report = self.run_case([{"op": "assert_visible", "test_id": "hidden-box"}])
        self.assertFalse(report["passed"])
        self.assertIn("assert_visible", report["cases"][0]["message"])

    def test_reload_resets_in_memory_state(self):
        report = self.run_case([
            {"op": "click", "test_id": "submit-btn"},
            {"op": "assert_text", "test_id": "output", "equals": "clicked"},
            {"op": "reload"},
            {"op": "assert_text", "test_id": "output", "equals": "idle"},
        ])
        self.assertTrue(report["passed"])

    def test_unknown_test_id_fails_the_case_not_the_suite(self):
        report = self.run_case([{"op": "click", "test_id": "does-not-exist"}])
        self.assertFalse(report["passed"])
        self.assertEqual(report["cases"][0]["status"], "failed")
        self.assertIn("timed out", report["cases"][0]["message"])


if __name__ == "__main__":
    unittest.main()
