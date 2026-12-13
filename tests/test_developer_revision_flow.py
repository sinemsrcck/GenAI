"""Integration test: app files flow into RevisionAgent, also straight from DeveloperAgent.

MOCK-BASED: both agents receive a mock LLM that returns hand-written responses.
The deliberately buggy app goes directly to RevisionAgent, because DeveloperAgent rejects it
(a required data-testid is missing). A variant with only that bug fixed covers the whole chain.
This test checks that the two agents' data contracts fit together and that the
revision result is correct. It does NOT show that a real LLM can produce or fix
the app, and it does NOT run the generated HTML/CSS/JS in a browser.
"""

import copy
import json
import re
import unittest
from pathlib import Path

from agents.developer import DeveloperAgent, DeveloperAgentError
from agents.revision import RevisionAgent
from tests.file_llm import FileLLM, file_answer

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "developer"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# --- Before: deliberately buggy app, matching the fixture reports ---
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
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>daylight. · To-Do List</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <div class="page">
    <header class="topbar">
      <div class="brand">
        <svg class="brand-icon" viewBox="0 0 32 32" width="32" height="32" aria-hidden="true" focusable="false">
          <rect width="32" height="32" rx="9" fill="#800020"/>
          <circle cx="16" cy="16" r="5" fill="#F5EBDD"/>
          <path d="M16 5v3M16 24v3M5 16h3M24 16h3M8.2 8.2l2.1 2.1M21.7 21.7l2.1 2.1M8.2 23.8l2.1-2.1M21.7 10.3l2.1-2.1" stroke="#F5EBDD" stroke-width="2" stroke-linecap="round"/>
        </svg>
        <span class="brand-name">daylight.</span>
      </div>
      <p class="tagline">Your personal planner</p>
    </header>
    <main>
      <section class="welcome" aria-labelledby="welcome-title">
        <div>
          <p class="today" id="today-date">Today</p>
          <h1 id="welcome-title">Make today count.</h1>
          <p class="subtitle">A little progress is still progress.</p>
        </div>
        <svg class="flower" viewBox="0 0 120 160" width="120" height="160" aria-hidden="true" focusable="false">
          <g fill="none" stroke="#800020" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
            <path d="M60 152V86"/>
            <path d="M60 124c-15 0-27-9-31-23 15 0 27 9 31 23z"/>
            <path d="M60 108c12 0 23-8 27-20-12 0-23 8-27 20z"/>
            <g transform="translate(60 48)">
              <ellipse cy="-20" rx="10" ry="18"/>
              <ellipse cy="-20" rx="10" ry="18" transform="rotate(72)"/>
              <ellipse cy="-20" rx="10" ry="18" transform="rotate(144)"/>
              <ellipse cy="-20" rx="10" ry="18" transform="rotate(216)"/>
              <ellipse cy="-20" rx="10" ry="18" transform="rotate(288)"/>
              <circle r="7" fill="#800020"/>
            </g>
          </g>
        </svg>
      </section>
      <section class="stats" aria-label="Task summary">
        <div class="stat stat-total">
          <p class="stat-label">Total tasks</p>
          <p class="stat-value" id="stat-total">0</p>
        </div>
        <div class="stat stat-done">
          <p class="stat-label">Completed</p>
          <p class="stat-value" id="stat-completed">0</p>
        </div>
        <div class="stat stat-left">
          <p class="stat-label">Remaining</p>
          <p class="stat-value" id="stat-remaining">0</p>
        </div>
      </section>
      <div class="board">
        <section class="card tasks-card" aria-labelledby="tasks-title">
          <h2 id="tasks-title">Today's tasks</h2>
          <p class="card-intro">Add what matters and check it off when it is done.</p>
          <form id="todo-form">
            <input id="todo-input" data-testid="todo-input" type="text" placeholder="New task" autocomplete="off">
            <button type="submit" data-testid="add-btn">Add</button>
          </form>
          <ul id="todo-list" data-testid="todo-list"></ul>
        </section>
        <aside class="side" aria-label="Progress">
          <section class="card progress-card" aria-labelledby="progress-title">
            <h2 id="progress-title">Progress</h2>
            <div class="ring" id="progress-ring" role="progressbar" aria-labelledby="progress-title" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
              <svg viewBox="0 0 120 120" aria-hidden="true" focusable="false">
                <circle class="ring-track" cx="60" cy="60" r="52" pathLength="100"/>
                <circle class="ring-fill" id="progress-fill" cx="60" cy="60" r="52" pathLength="100"/>
              </svg>
              <p class="ring-value"><span id="progress-value">0%</span><span class="ring-caption">done</span></p>
            </div>
            <p class="progress-note" id="progress-note" aria-live="polite">0 of 0 tasks done</p>
          </section>
          <section class="card motivation-card" aria-label="Motivation">
            <p class="motivation-title">Small steps, big things.</p>
            <p class="motivation-text">Finish one task, then the next. That is how good days are made.</p>
          </section>
        </aside>
      </div>
    </main>
    <footer class="footer">
      <p>Designed for a calmer day.</p>
      <p class="signature">DevCrew AI</p>
    </footer>
  </div>
  <script src="app.js"></script>
</body>
</html>
"""

# Shared by both versions: the revision fixes behavior only, so style.css stays unchanged.
STYLE_CSS = """:root {
  --mint: #DDF3E8;
  --mint-support: #C4E8D5;
  --burgundy: #800020;
  --burgundy-dark: #590016;
  --cream: #F5EBDD;
  --cream-light: #FAF1E5;
  --cream-dark: #F0E4D4;
  --text: #292929;
  --text-secondary: #52705F;
  --line: rgba(128, 0, 32, 0.15);
  --radius-lg: 28px;
  --radius-md: 18px;
  --radius-sm: 12px;
  --shadow: 0 1px 2px rgba(41, 41, 41, 0.05), 0 18px 40px -20px rgba(82, 112, 95, 0.45);
  --font-display: "Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif;
  --font-body: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}

*,
*::before,
*::after {
  box-sizing: border-box;
}

body {
  margin: 0;
  min-height: 100vh;
  background: var(--mint);
  color: var(--text);
  font-family: var(--font-body);
  font-size: 1rem;
  line-height: 1.5;
}

svg {
  display: block;
}

.page {
  max-width: 1240px;
  margin: 0 auto;
  padding: 1.5rem 2rem 2.5rem;
}

/* Top bar */

.topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1.5rem;
  padding-bottom: 1.25rem;
  border-bottom: 1px solid var(--line);
}

.brand {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}

.brand-name {
  font-family: var(--font-display);
  font-size: 1.6rem;
  font-weight: 700;
  letter-spacing: -0.01em;
  color: var(--burgundy);
}

.tagline {
  margin: 0;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--text-secondary);
}

/* Welcome */

.welcome {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 2rem;
  padding: 2.5rem 0 2rem;
}

.today {
  margin: 0 0 0.5rem;
  font-size: 0.85rem;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--burgundy);
}

.welcome h1 {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(2.25rem, 5vw, 3.75rem);
  font-weight: 700;
  line-height: 1.05;
  letter-spacing: -0.02em;
}

.subtitle {
  margin: 0.75rem 0 0;
  font-size: 1.125rem;
  color: var(--text-secondary);
}

.flower {
  flex-shrink: 0;
  width: 120px;
  height: auto;
}

/* Bento stats */

.stats {
  display: grid;
  grid-template-columns: 1.3fr 1fr 1fr;
  gap: 1.25rem;
  margin-bottom: 1.25rem;
}

.stat {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 1rem;
  min-height: 150px;
  padding: 1.5rem 1.75rem;
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
}

.stat-label {
  margin: 0;
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.stat-value {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(2.75rem, 5vw, 4rem);
  font-weight: 700;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.stat-total {
  background: var(--burgundy);
  color: var(--cream);
}

.stat-done {
  background: var(--cream);
  color: var(--burgundy);
}

.stat-done .stat-label {
  color: var(--text-secondary);
}

.stat-left {
  background: var(--mint-support);
  color: var(--text);
}

.stat-left .stat-value {
  color: var(--burgundy);
}

/* Board */

.board {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(280px, 1fr);
  gap: 1.25rem;
  align-items: start;
}

.card {
  padding: 1.75rem;
  background: var(--cream-light);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
}

.card h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 1.5rem;
  font-weight: 700;
}

.card-intro {
  margin: 0.25rem 0 1.25rem;
  font-size: 0.95rem;
  color: var(--text-secondary);
}

#todo-form {
  display: flex;
  gap: 0.75rem;
  margin-bottom: 1.25rem;
}

/* Visually hidden, still read by screen readers. */
#todo-form label {
  position: absolute;
  width: 1px;
  height: 1px;
  margin: -1px;
  padding: 0;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}

#todo-input {
  flex: 1;
  min-width: 0;
  width: 100%;
  padding: 0.85rem 1.1rem;
  font: inherit;
  color: inherit;
  background: #FFFFFF;
  border: 1.5px solid var(--cream-dark);
  border-radius: var(--radius-sm);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

#todo-input::placeholder {
  color: var(--text-secondary);
}

#todo-input:hover {
  border-color: rgba(128, 0, 32, 0.35);
}

#todo-input:focus {
  outline: none;
  border-color: var(--burgundy);
  box-shadow: 0 0 0 3px rgba(128, 0, 32, 0.18);
}

button {
  font: inherit;
  font-weight: 600;
  border-radius: var(--radius-sm);
  cursor: pointer;
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}

button:focus-visible,
input[type="checkbox"]:focus-visible {
  outline: 3px solid var(--burgundy);
  outline-offset: 2px;
}

#todo-form button {
  padding: 0.85rem 1.5rem;
  background: var(--burgundy);
  color: var(--cream-light);
  border: none;
}

#todo-form button:hover {
  background: var(--burgundy-dark);
}

#todo-list {
  display: grid;
  gap: 0.6rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

#todo-list:empty::before {
  content: "No tasks yet. Add your first one above.";
  display: block;
  padding: 2rem 1rem;
  text-align: center;
  color: var(--text-secondary);
  background: var(--cream);
  border: 1.5px dashed var(--cream-dark);
  border-radius: var(--radius-md);
}

#todo-list li {
  display: flex;
  align-items: center;
  gap: 0.85rem;
  padding: 0.85rem 1rem;
  background: var(--cream);
  border: 1px solid var(--cream-dark);
  border-radius: var(--radius-md);
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

#todo-list li:hover {
  border-color: rgba(128, 0, 32, 0.3);
}

#todo-list li.done {
  background: var(--mint);
  border-color: var(--mint-support);
}

#todo-list li input[type="checkbox"] {
  flex-shrink: 0;
  width: 1.25rem;
  height: 1.25rem;
  margin: 0;
  accent-color: var(--burgundy);
  cursor: pointer;
}

#todo-list li span {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

#todo-list li.done span {
  text-decoration: line-through;
  color: var(--text-secondary);
}

#todo-list li button {
  padding: 0.4rem 0.9rem;
  font-size: 0.85rem;
  background: transparent;
  color: var(--burgundy);
  border: 1.5px solid var(--burgundy);
}

#todo-list li button:hover {
  background: var(--burgundy);
  color: var(--cream-light);
}

/* Side column */

.side {
  display: grid;
  gap: 1.25rem;
}

.progress-card {
  text-align: center;
}

.ring {
  position: relative;
  width: 180px;
  max-width: 100%;
  aspect-ratio: 1;
  margin: 1.25rem auto 1rem;
}

.ring svg {
  width: 100%;
  height: 100%;
  transform: rotate(-90deg);
}

.ring-track,
.ring-fill {
  fill: none;
  stroke-width: 12;
}

.ring-track {
  stroke: var(--cream-dark);
}

.ring-fill {
  stroke: var(--burgundy);
  stroke-linecap: round;
  stroke-dasharray: 100;
  stroke-dashoffset: 100;
  transition: stroke-dashoffset 0.4s ease;
}

.ring-value {
  position: absolute;
  inset: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  margin: 0;
}

#progress-value {
  font-family: var(--font-display);
  font-size: 2.5rem;
  font-weight: 700;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.ring-caption {
  margin-top: 0.25rem;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: var(--text-secondary);
}

.progress-note {
  margin: 0;
  color: var(--text-secondary);
}

.motivation-card {
  display: flex;
  flex-direction: column;
  justify-content: center;
  background: var(--burgundy);
  color: var(--cream);
}

.motivation-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: 1.6rem;
  font-weight: 700;
  line-height: 1.2;
}

.motivation-text {
  margin: 0.5rem 0 0;
  font-size: 0.95rem;
  color: var(--cream-dark);
}

/* Footer */

.footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1.5rem;
  margin-top: 2.5rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--line);
  font-size: 0.9rem;
  color: var(--text-secondary);
}

.footer p {
  margin: 0;
}

.signature {
  font-family: var(--font-display);
  font-weight: 700;
  color: var(--burgundy);
}

/* Responsive */

@media (max-width: 960px) {
  .board {
    grid-template-columns: 1fr;
  }

  .side {
    grid-template-columns: 1fr 1fr;
  }
}

@media (max-width: 640px) {
  .page {
    padding: 1rem 1rem 2rem;
  }

  .welcome {
    gap: 1rem;
    padding: 1.75rem 0 1.5rem;
  }

  .flower {
    width: 72px;
  }

  .stats {
    grid-template-columns: 1fr;
    gap: 0.9rem;
  }

  .stat {
    flex-direction: row;
    align-items: center;
    min-height: 0;
    padding: 1.1rem 1.25rem;
    border-radius: var(--radius-md);
  }

  .stat-value {
    font-size: 2.25rem;
  }

  .side {
    grid-template-columns: 1fr;
  }

  .card {
    padding: 1.25rem;
    border-radius: var(--radius-md);
  }

  #todo-form {
    flex-direction: column;
  }

  #todo-form button {
    width: 100%;
  }
}

@media (prefers-reduced-motion: reduce) {
  *,
  *::before,
  *::after {
    transition: none !important;
  }
}
"""

BUGGY_APP_JS = """let tasks = [];

function loadTasks() {
  return JSON.parse(localStorage.getItem('todo.tasks') || '[]');
}

function saveTasks() {
  localStorage.setItem('todo.tasks', JSON.stringify(tasks));
}

// Date.now() alone repeats when two tasks are added in the same millisecond.
// Ids stay strings, so tasks saved by earlier versions still load.
function createTaskId() {
  const base = Date.now().toString();
  let id = base;
  for (let n = 1; tasks.some((t) => t.id === id); n += 1) {
    id = base + '-' + n;
  }
  return id;
}

function addTask(text) {
  tasks.push({ id: createTaskId(), text: text, completed: false });
  saveTasks();
  renderTasks();
}

function updateStats() {
  const total = tasks.length;
  const completed = tasks.filter((t) => t.completed).length;
  const percent = total === 0 ? 0 : Math.round((completed / total) * 100);
  document.getElementById('stat-total').textContent = String(total);
  document.getElementById('stat-completed').textContent = String(completed);
  document.getElementById('stat-remaining').textContent = String(total - completed);
  document.getElementById('progress-value').textContent = percent + '%';
  document.getElementById('progress-fill').style.strokeDashoffset = String(100 - percent);
  document.getElementById('progress-ring').setAttribute('aria-valuenow', String(percent));
  document.getElementById('progress-note').textContent = completed + ' of ' + total + ' tasks done';
}

function showToday() {
  const today = new Date().toLocaleDateString('en-US', {
    weekday: 'long', month: 'long', day: 'numeric', year: 'numeric',
  });
  document.getElementById('today-date').textContent = today;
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
    checkbox.setAttribute('aria-label', 'Mark task as done');
    checkbox.addEventListener('change', () => {
      task.completed = checkbox.checked;
      saveTasks();
      renderTasks();
    });

    const span = document.createElement('span');
    span.setAttribute('data-testid', 'todo-text');
    span.innerHTML = task.text;

    const del = document.createElement('button');
    del.textContent = 'Delete';
    del.addEventListener('click', () => {
      // Remove this task object only, even if older saved data has duplicate ids.
      tasks = tasks.filter((t) => t !== task);
      saveTasks();
      renderTasks();
    });

    li.append(checkbox, span, del);
    list.appendChild(li);
  });
  updateStats();
}

document.getElementById('todo-form').addEventListener('submit', (event) => {
  event.preventDefault();
  const input = document.getElementById('todo-input');
  addTask(input.value);
  input.value = '';
});

showToday();
"""

# --- Revision output: targeted fixes for index.html and app.js; style.css untouched ---

FIXED_INDEX_HTML = BUGGY_INDEX_HTML.replace(
    '            <input id="todo-input"',
    '            <label for="todo-input">New task</label>\n            <input id="todo-input"',
)

FIXED_APP_JS = (
    BUGGY_APP_JS
    .replace("let tasks = [];", "const STORAGE_KEY = 'todo.tasks';\nlet tasks = [];")
    .replace("localStorage.getItem('todo.tasks')", "localStorage.getItem(STORAGE_KEY)")
    .replace("localStorage.setItem('todo.tasks',", "localStorage.setItem(STORAGE_KEY,")
    .replace(
        "function addTask(text) {\n  tasks.push({ id: createTaskId(), text: text, completed: false });",
        "function addTask(text) {\n  const trimmed = text.trim();\n  if (!trimmed) {\n    return;\n  }\n"
        "  tasks.push({ id: createTaskId(), text: trimmed, completed: false });",
    )
    .replace("span.innerHTML = task.text;", "span.textContent = task.text;")
    .replace(
        "del.textContent = 'Delete';",
        "del.textContent = 'Delete';\n    del.setAttribute('data-testid', 'delete-btn');",
    )
    + "\ndocument.addEventListener('DOMContentLoaded', () => {\n"
      "  tasks = loadTasks();\n  renderTasks();\n});\n"
)

BUGGY_FILES = [
    {"path": "index.html", "content": BUGGY_INDEX_HTML},
    {"path": "style.css", "content": STYLE_CSS},
    {"path": "app.js", "content": BUGGY_APP_JS},
]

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
    """Mock-based flow: buggy app -> RevisionAgent, no real LLM, no browser."""

    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")
        self.test_report = load_fixture("test_report.json")
        self.review_report = load_fixture("review_report.json")
        self.planned_paths = [f["path"] for f in self.architecture["files"]]
        self.expected_testids = set(self.architecture["test_ids"].values())

        self.before_files = copy.deepcopy(BUGGY_FILES)

        # Revision answers file by file with raw code, like the Developer.
        self.rev_llm = FileLLM([
            {"path": "index.html", "content": FIXED_INDEX_HTML},
            {"path": "style.css", "content": STYLE_CSS},
            {"path": "app.js", "content": FIXED_APP_JS},
        ])
        self.result = RevisionAgent(self.rev_llm).run(
            self.requirements, self.architecture, self.before_files, self.test_report, self.review_report
        )

    def test_mock_fixes_are_real_edits(self):
        # Guards against a .replace() in the fixed sources silently matching nothing.
        self.assertEqual(FIXED_INDEX_HTML.count("<label"), 1)
        for snippet in ("STORAGE_KEY", "trimmed", "span.textContent",
                        "'delete-btn'", "tasks = loadTasks();"):
            self.assertIn(snippet, FIXED_APP_JS)
        self.assertNotIn("innerHTML", FIXED_APP_JS)
        self.assertEqual(FIXED_APP_JS.count("'todo.tasks'"), 1)

    def test_both_versions_share_the_design(self):
        for color in ("#DDF3E8", "#800020", "#F5EBDD", "#C4E8D5", "#FAF1E5", "#F0E4D4", "#52705F"):
            self.assertIn(color, STYLE_CSS)
        self.assertIn("max-width: 1240px", STYLE_CSS)
        self.assertIn("@media (max-width: 640px)", STYLE_CSS)
        self.assertNotIn("http", STYLE_CSS + BUGGY_INDEX_HTML)  # no external fonts, icons or styles
        for html in (BUGGY_INDEX_HTML, FIXED_INDEX_HTML):
            self.assertIn('<meta name="viewport" content="width=device-width, initial-scale=1">', html)
            for element_id in ("today-date", "stat-total", "stat-completed", "stat-remaining",
                               "progress-ring", "progress-fill", "progress-value", "progress-note"):
                self.assertIn(f'id="{element_id}"', html)
        for js in (BUGGY_APP_JS, FIXED_APP_JS):
            self.assertIn("  updateStats();\n}", js)  # counters follow every render
            self.assertIn("\nshowToday();\n", js)
        # The revision adds only the label; the rest of the markup is unchanged.
        self.assertEqual(FIXED_INDEX_HTML.replace('            <label for="todo-input">New task</label>\n', ""),
                         BUGGY_INDEX_HTML)

    def test_before_files_are_buggy_as_reported(self):
        self.assertNotIn("delete-btn", _testids_in(self.before_files))
        app_js = next(f["content"] for f in self.before_files if f["path"] == "app.js")
        self.assertIn("innerHTML", app_js)

    def test_file_contracts_compatible(self):
        for files in (self.before_files, self.result["files"]):
            for entry in files:
                self.assertEqual(set(entry), {"path", "content"})
                self.assertIsInstance(entry["path"], str)
                self.assertIsInstance(entry["content"], str)
        self.assertEqual(set(self.result), {"files", "changed_paths", "changes"})

    def test_revision_prompt_contains_current_files(self):
        # Only the reported files are revised (index.html, app.js), each with its full current code.
        self.assertEqual(self.rev_llm.requested, ["index.html", "app.js"])
        for prompt, path in zip(self.rev_llm.prompts, self.rev_llm.requested):
            content = next(e["content"] for e in self.before_files if e["path"] == path)
            self.assertIn(f"=== {path} ===\n{content}\n=== end of {path} ===", prompt)

    def test_architecture_file_set_preserved(self):
        self.assertEqual([f["path"] for f in self.before_files], self.planned_paths)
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
        self.assertEqual(self.expected_testids - _testids_in(self.before_files), {"delete-btn"})
        self.assertEqual(self.expected_testids - _testids_in(self.result["files"]), set())

    def test_before_files_not_mutated(self):
        self.assertEqual(self.before_files, BUGGY_FILES)
        for new, old in zip(self.result["files"], self.before_files):
            self.assertIsNot(new, old)

    # The chain that starts with DeveloperAgent

    def test_developer_output_flows_into_revision_unchanged(self):
        js = BUGGY_APP_JS.replace("del.textContent = 'Delete';",
                                  "del.textContent = 'Delete';\n    del.setAttribute('data-testid', 'delete-btn');")
        self.assertNotEqual(js, BUGGY_APP_JS)
        generated = [dict(f, content=js) if f["path"] == "app.js" else f for f in BUGGY_FILES]
        dev_llm = FileLLM(generated)
        dev_files = DeveloperAgent(dev_llm).run(self.requirements, self.architecture)
        self.assertEqual(dev_files, generated)  # planned order, content unchanged
        self.assertEqual(len(dev_llm.prompts), 3)

        # Developer output is passed to RevisionAgent as-is, without any conversion.
        snapshot = copy.deepcopy(dev_files)
        rev_llm = FileLLM([{"path": "index.html", "content": FIXED_INDEX_HTML},
                           {"path": "app.js", "content": FIXED_APP_JS}])
        result = RevisionAgent(rev_llm).run(
            self.requirements, self.architecture, dev_files, self.test_report, self.review_report)
        self.assertEqual(rev_llm.requested, ["index.html", "app.js"])
        for entry in dev_files:
            self.assertEqual(set(entry), {"path", "content"})
        self.assertIn(js, rev_llm.prompts[1])  # the Developer's app.js, as-is
        self.assertEqual(dev_files, snapshot)
        self.assertEqual(result["files"], self.result["files"])
        self.assertEqual(result["changed_paths"], ["index.html", "app.js"])

    def test_developer_rejects_the_buggy_app(self):
        broken = file_answer("app.js", BUGGY_APP_JS)
        with self.assertRaises(DeveloperAgentError) as ctx:
            DeveloperAgent(FileLLM(BUGGY_FILES, {"app.js": [broken, broken]})).run(self.requirements, self.architecture)
        self.assertIn('data-testid="delete-btn"', str(ctx.exception))
        self.assertEqual(ctx.exception.failed_path, "app.js")


if __name__ == "__main__":
    unittest.main()
