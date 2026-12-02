"""Integration test: DeveloperAgent output flows into RevisionAgent.

MOCK-BASED: both agents receive a mock LLM that returns hand-written responses.
This test checks that the two agents' data contracts fit together and that the
revision result is correct. It does NOT show that a real LLM can produce or fix
the app, and it does NOT run the generated HTML/CSS/JS in a browser.
"""

import copy
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from agents.developer import DeveloperAgent
from agents.revision import RevisionAgent

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "developer"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# --- Developer output: deliberately buggy, matching the fixture reports ---
# TC-2: addTask() does not reject empty input
# TC-4 / missing_test_id: Delete button has no data-testid="delete-btn"
# TC-5: loadTasks() is never called on page load
# RV-1: task text inserted with innerHTML
# RV-2: input has no label
# RV-3: storage key repeated as a literal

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

STYLE_CSS = """body { font-family: sans-serif; max-width: 480px; margin: 2rem auto; }
li { display: flex; gap: 0.5rem; align-items: center; }
li.done span { text-decoration: line-through; }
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

# --- Revision output: targeted fixes for index.html and app.js; style.css untouched ---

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

TESTID_PATTERN = re.compile(
    r"""data-testid="([^"]+)"|setAttribute\('data-testid',\s*'([^']+)'\)"""
)


def _testids_in(files):
    found = set()
    for f in files:
        for html_value, js_value in TESTID_PATTERN.findall(f["content"]):
            found.add(html_value or js_value)
    return found


class TestDeveloperRevisionFlow(unittest.TestCase):
    """Mock-based flow: DeveloperAgent -> RevisionAgent, no real LLM, no browser."""

    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")
        self.test_report = load_fixture("test_report.json")
        self.review_report = load_fixture("review_report.json")
        self.planned_paths = [f["path"] for f in self.architecture["files"]]
        self.expected_testids = set(self.architecture["test_ids"].values())

        dev_llm = mock.Mock(return_value=json.dumps({"files": [
            {"path": "index.html", "content": BUGGY_INDEX_HTML},
            {"path": "style.css", "content": STYLE_CSS},
            {"path": "app.js", "content": BUGGY_APP_JS},
        ]}))
        self.dev_files = DeveloperAgent(dev_llm).run(self.requirements, self.architecture)
        self.dev_files_snapshot = copy.deepcopy(self.dev_files)

        self.rev_llm = mock.Mock(return_value=json.dumps({"files": [
            {"path": "app.js", "content": FIXED_APP_JS},
            {"path": "index.html", "content": FIXED_INDEX_HTML},
        ]}))
        # Developer output is passed to RevisionAgent as-is, without any conversion.
        self.result = RevisionAgent(self.rev_llm).run(
            self.requirements, self.architecture, self.dev_files, self.test_report, self.review_report
        )

    def test_mock_fixes_are_real_edits(self):
        # Guards against a .replace() in the fixed sources silently matching nothing.
        self.assertEqual(FIXED_INDEX_HTML.count("<label"), 1)
        for snippet in ("STORAGE_KEY", "trimmed", "span.textContent",
                        "'delete-btn'", "tasks = loadTasks();"):
            self.assertIn(snippet, FIXED_APP_JS)
        self.assertNotIn("innerHTML", FIXED_APP_JS)
        self.assertEqual(FIXED_APP_JS.count("'todo.tasks'"), 1)

    def test_developer_output_is_buggy_as_reported(self):
        self.assertNotIn("delete-btn", _testids_in(self.dev_files))
        app_js = next(f["content"] for f in self.dev_files if f["path"] == "app.js")
        self.assertIn("innerHTML", app_js)

    def test_file_contracts_compatible(self):
        for files in (self.dev_files, self.result["files"]):
            for entry in files:
                self.assertEqual(set(entry), {"path", "content"})
                self.assertIsInstance(entry["path"], str)
                self.assertIsInstance(entry["content"], str)
        self.assertEqual(set(self.result), {"files", "changed_paths", "changes"})

    def test_revision_prompt_contains_developer_files(self):
        prompt = self.rev_llm.call_args.args[0]
        for entry in self.dev_files:
            self.assertIn(json.dumps(entry["content"], ensure_ascii=False), prompt)

    def test_architecture_file_set_preserved(self):
        self.assertEqual([f["path"] for f in self.dev_files], self.planned_paths)
        self.assertEqual([f["path"] for f in self.result["files"]], self.planned_paths)

    def test_only_needed_files_changed(self):
        self.assertEqual(self.result["changed_paths"], ["index.html", "app.js"])

    def test_unchanged_file_preserved_exactly(self):
        css = next(f for f in self.result["files"] if f["path"] == "style.css")
        self.assertEqual(css["content"], STYLE_CSS)

    def test_before_and_after_recorded(self):
        self.assertEqual(self.result["changes"], [
            {"path": "index.html", "before": BUGGY_INDEX_HTML, "after": FIXED_INDEX_HTML},
            {"path": "app.js", "before": BUGGY_APP_JS, "after": FIXED_APP_JS},
        ])

    def test_missing_testids_fixed(self):
        self.assertEqual(self.expected_testids - _testids_in(self.dev_files), {"delete-btn"})
        self.assertEqual(self.expected_testids - _testids_in(self.result["files"]), set())

    def test_developer_output_not_mutated(self):
        self.assertEqual(self.dev_files, self.dev_files_snapshot)
        for new, old in zip(self.result["files"], self.dev_files):
            self.assertIsNot(new, old)


if __name__ == "__main__":
    unittest.main()
