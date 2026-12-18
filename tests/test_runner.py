"""Tests for testing/runner.py.

REAL BROWSER: unlike the mock-LLM tests elsewhere in this repo, these tests launch
actual headless Chromium via Playwright and load real HTML/CSS/JS. Requires:
    pip install playwright && playwright install chromium
"""

import json
import unittest
from pathlib import Path
from unittest import mock

# Imported under local aliases: the public names stay TestRunner/TestRunnerError
# (other modules - core/orchestrator.py, evaluation/acceptance, etc. - depend on
# those), but binding "TestRunner" at the top level of a test_*.py file makes
# pytest try to collect it as a test class and warn about its __init__. Aliasing
# on import avoids that without renaming the shared public API.
from testing.runner import ENTRY_FILE
from testing.runner import TestRunner as PlaywrightRunner
from testing.runner import TestRunnerError as RunnerError
from testing import runner as runner_module
from core import schemas

FIXTURES = Path(__file__).resolve().parent / "fixtures"

# Keeps the "not found" cases in these tests reasonably fast without making real,
# successful steps flaky under load. 1000ms used to be tight enough that running the
# whole suite (many Chromium launches back to back) occasionally tripped it on a plain
# page.goto, even though every step passes comfortably when this file runs alone.
FAST_TIMEOUT_MS = 2500


def load_fixture(*parts):
    return json.loads((FIXTURES.joinpath(*parts)).read_text(encoding="utf-8"))


def load_app_files(*parts):
    """Read every file directly under tests/fixtures/<parts> into a files list."""
    directory = FIXTURES.joinpath(*parts)
    return [
        {"path": path.name, "content": path.read_text(encoding="utf-8")}
        for path in sorted(directory.iterdir())
    ]


def runner(**kwargs):
    kwargs.setdefault("action_timeout_ms", FAST_TIMEOUT_MS)
    return PlaywrightRunner(**kwargs)


# Same buggy/fixed to-do app content as tests/test_developer_revision_flow.py (see
# tests/fixtures/runner/{buggy,fixed}/), reused here to show the runner mechanically
# catches exactly those bugs. Kept as files on disk, not Python string constants, so
# other test modules can load them without importing this test file.
BUGGY_FILES = load_app_files("runner", "buggy")
FIXED_FILES = load_app_files("runner", "fixed")
CASES = load_fixture("qa", "test_cases.json")["cases"]


class TestRunnerAgainstFixedApp(unittest.TestCase):
    """The revised app (same content Sinem's RevisionAgent produces) should pass every case."""

    @classmethod
    def setUpClass(cls):
        cls.report = runner().run(FIXED_FILES, CASES)

    def test_overall_passed(self):
        self.assertTrue(self.report["passed"], self.report["errors"])

    def test_no_errors(self):
        self.assertEqual(self.report["errors"], [])

    def test_every_case_passed(self):
        for case in self.report["cases"]:
            with self.subTest(case=case["id"]):
                self.assertEqual(case["status"], "passed", case["message"])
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

    def case(self, case_id):
        return next(c for c in self.report["cases"] if c["id"] == case_id)

    def status(self, case_id):
        return self.case(case_id)["status"]

    def test_overall_not_passed(self):
        self.assertFalse(self.report["passed"], self.report["errors"])

    def test_valid_add_and_toggle_still_pass(self):
        self.assertEqual(self.status("TC-1"), "passed", self.case("TC-1")["message"])
        self.assertEqual(self.status("TC-3"), "passed", self.case("TC-3")["message"])

    def test_known_bugs_detected(self):
        self.assertEqual(self.status("TC-2"), "failed", self.case("TC-2")["message"])
        self.assertEqual(self.status("TC-4"), "failed", self.case("TC-4")["message"])
        self.assertEqual(self.status("TC-5"), "failed", self.case("TC-5")["message"])

    def test_errors_reference_failing_cases(self):
        self.assertEqual({e["case_id"] for e in self.report["errors"]}, {"TC-2", "TC-4", "TC-5"})

    def test_failure_messages_are_specific(self):
        messages = {c["id"]: c["message"] for c in self.report["cases"]}
        self.assertIn("assert_count", messages["TC-2"])
        self.assertIn("click", messages["TC-4"])
        self.assertIn("assert_count", messages["TC-5"])


class TestInputValidation(unittest.TestCase):
    def test_empty_cases_rejected(self):
        with self.assertRaises(RunnerError) as ctx:
            runner().run(FIXED_FILES, [])
        self.assertIn("cases must be a non-empty list", str(ctx.exception))

    def test_missing_entry_file_rejected(self):
        files = [{"path": "style.css", "content": "body{}"}]
        with self.assertRaises(RunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn(f"must include a {ENTRY_FILE!r} entry point", str(ctx.exception))

    def test_duplicate_path_rejected(self):
        files = FIXED_FILES + [{"path": "index.html", "content": "<html></html>"}]
        with self.assertRaises(RunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("Duplicate path", str(ctx.exception))

    def test_path_traversal_rejected(self):
        files = FIXED_FILES + [{"path": "../evil.js", "content": "x"}]
        with self.assertRaises(RunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("path traversal", str(ctx.exception))

    def test_absolute_path_rejected(self):
        files = FIXED_FILES + [{"path": "/etc/passwd", "content": "x"}]
        with self.assertRaises(RunnerError) as ctx:
            runner().run(files, CASES)
        self.assertIn("absolute path", str(ctx.exception))

    def test_missing_content_field_rejected(self):
        files = [{"path": "index.html"}]
        with self.assertRaises(RunnerError) as ctx:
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
<ul>
  <li data-testid="item">a</li>
  <li data-testid="item">b</li>
  <li data-testid="item">c</li>
</ul>
<select data-testid="category">
  <option value="fiction">Fiction</option>
  <option value="nonfiction">Non-fiction</option>
</select>
<button data-testid="borrow-btn" disabled>Borrow</button>
<button data-testid="enabled-btn">Return</button>
<style>.tooltip { display: none; } .hover-area:hover + .tooltip { display: block; }</style>
<span data-testid="hover-area" class="hover-area">hover me</span>
<span data-testid="tooltip" class="tooltip">tooltip text</span>
</body></html>
"""

ABOUT_PAGE_HTML = """<!DOCTYPE html>
<html><body><p data-testid="about-text">About this app</p></body></html>
"""

OPS_FILES = [
    {"path": "index.html", "content": OPS_PAGE_HTML},
    {"path": "about.html", "content": ABOUT_PAGE_HTML},
]


class TestEveryOpAgainstStaticPage(unittest.TestCase):
    def run_case(self, steps):
        case = {"id": "TC-OPS", "criterion_id": "AC-1", "description": "op coverage", "steps": steps}
        return runner().run(OPS_FILES, [case])

    def test_fill_and_press_do_not_error(self):
        report = self.run_case([
            {"op": "fill", "test_id": "name-input", "value": "hello"},
            {"op": "press", "test_id": "name-input", "key": "Enter"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_click_updates_output_text(self):
        report = self.run_case([
            {"op": "click", "test_id": "submit-btn"},
            {"op": "assert_text", "test_id": "output", "equals": "clicked"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_check_and_uncheck(self):
        report = self.run_case([
            {"op": "check", "test_id": "agree-checkbox"},
            {"op": "assert_checked", "test_id": "agree-checkbox", "checked": True},
            {"op": "uncheck", "test_id": "agree-checkbox"},
            {"op": "assert_checked", "test_id": "agree-checkbox", "checked": False},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_visible_and_hidden(self):
        report = self.run_case([
            {"op": "assert_visible", "test_id": "visible-box"},
            {"op": "assert_hidden", "test_id": "hidden-box"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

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
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_unknown_test_id_fails_the_case_not_the_suite(self):
        report = self.run_case([{"op": "click", "test_id": "does-not-exist"}])
        self.assertFalse(report["passed"])
        self.assertEqual(report["cases"][0]["status"], "failed")
        self.assertIn("timed out", report["cases"][0]["message"])

    def test_assert_count_counts_every_match_not_just_the_first(self):
        # Regression: assert_count used to run on a .first-narrowed locator, so it
        # always reported 0 or 1 no matter how many elements actually matched.
        report = self.run_case([{"op": "assert_count", "test_id": "item", "equals": 3}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_count_rejects_wrong_total_with_multiple_matches(self):
        # With the .first bug this incorrectly passed, since .first.count() is 1
        # whenever at least one "item" exists, even though 3 actually match.
        report = self.run_case([{"op": "assert_count", "test_id": "item", "equals": 1}])
        self.assertFalse(report["passed"])
        self.assertIn("expected 1 matching element(s), got 3", report["cases"][0]["message"])

    def test_assert_text_only_checks_the_first_match(self):
        # Demonstrates why assert_any_text/assert_no_text exist: a seed/pre-existing
        # item ("a") sits before the one actually being checked ("b"), and assert_text
        # (positional, .first) cannot see past it.
        report = self.run_case([{"op": "assert_text", "test_id": "item", "equals": "b"}])
        self.assertFalse(report["passed"])
        self.assertIn("expected text 'b', got 'a'", report["cases"][0]["message"])

    def test_assert_any_text_finds_content_regardless_of_position(self):
        report = self.run_case([{"op": "assert_any_text", "test_id": "item", "equals": "b"}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_any_text_fails_when_nothing_matches(self):
        report = self.run_case([{"op": "assert_any_text", "test_id": "item", "equals": "z"}])
        self.assertFalse(report["passed"])
        self.assertIn("expected some element to have text 'z'", report["cases"][0]["message"])

    def test_assert_no_text_passes_when_nothing_matches(self):
        report = self.run_case([{"op": "assert_no_text", "test_id": "item", "equals": "z"}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_no_text_fails_when_something_still_matches(self):
        # The exact bug Zehra reported: deleting/renaming one item away is not enough
        # to prove its content is gone if other same-test_id items remain (seed data).
        report = self.run_case([{"op": "assert_no_text", "test_id": "item", "equals": "b"}])
        self.assertFalse(report["passed"])
        self.assertIn("expected no element to have text 'b', but 1 did", report["cases"][0]["message"])

    def test_select_chooses_dropdown_option(self):
        # <select>.text_content() returns every <option>'s text, not just the selected
        # one, so this only confirms select_option() itself ran without error (unlike
        # "fill", see the regression test below).
        report = self.run_case([{"op": "select", "test_id": "category", "value": "nonfiction"}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_fill_on_a_select_element_is_a_real_browser_error(self):
        # Regression: a QA case that uses "fill" on a <select> (instead of "select")
        # used to produce a "browser error:" message, which core/orchestrator.py
        # treats as a fatal project failure instead of an ordinary failed case.
        # prompts/qa.txt now tells the model to use "select" for dropdowns instead.
        report = self.run_case([{"op": "fill", "test_id": "category", "value": "nonfiction"}])
        self.assertFalse(report["passed"])
        self.assertIn("browser error:", report["cases"][0]["message"])
        self.assertEqual(report["errors"][0]["case_id"], "TC-OPS")

    def test_assert_disabled_and_assert_enabled(self):
        report = self.run_case([
            {"op": "assert_disabled", "test_id": "borrow-btn"},
            {"op": "assert_enabled", "test_id": "enabled-btn"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_disabled_fails_on_an_enabled_element(self):
        report = self.run_case([{"op": "assert_disabled", "test_id": "enabled-btn"}])
        self.assertFalse(report["passed"])
        self.assertIn("expected the element to be disabled", report["cases"][0]["message"])

    def test_assert_enabled_fails_on_a_disabled_element(self):
        report = self.run_case([{"op": "assert_enabled", "test_id": "borrow-btn"}])
        self.assertFalse(report["passed"])
        self.assertIn("expected the element to be enabled", report["cases"][0]["message"])

    def test_hover_reveals_tooltip(self):
        report = self.run_case([
            {"op": "assert_hidden", "test_id": "tooltip"},
            {"op": "hover", "test_id": "hover-area"},
            {"op": "assert_visible", "test_id": "tooltip"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_value_reads_live_value_not_rendered_text(self):
        # The <select>'s rendered text_content() is every option concatenated (see
        # test_select_chooses_dropdown_option above); assert_value reads the actual
        # selected value instead.
        report = self.run_case([
            {"op": "assert_value", "test_id": "category", "equals": "fiction"},
            {"op": "select", "test_id": "category", "value": "nonfiction"},
            {"op": "assert_value", "test_id": "category", "equals": "nonfiction"},
            {"op": "fill", "test_id": "name-input", "value": "hello"},
            {"op": "assert_value", "test_id": "name-input", "equals": "hello"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_value_rejects_wrong_value(self):
        report = self.run_case([{"op": "assert_value", "test_id": "category", "equals": "nonfiction"}])
        self.assertFalse(report["passed"])
        self.assertIn("expected value 'nonfiction', got 'fiction'", report["cases"][0]["message"])

    def test_goto_navigates_to_another_page(self):
        report = self.run_case([
            {"op": "goto", "path": "about.html"},
            {"op": "assert_text", "test_id": "about-text", "equals": "About this app"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_failing_case_reports_visited_pages_in_errors(self):
        report = self.run_case([
            {"op": "goto", "path": "about.html"},
            {"op": "assert_text", "test_id": "about-text", "equals": "wrong text"},
        ])
        self.assertFalse(report["passed"])
        self.assertEqual(report["errors"][0]["paths"], ["index.html", "about.html"])

    def test_failing_case_without_goto_reports_only_entry_page(self):
        report = self.run_case([{"op": "assert_text", "test_id": "output", "equals": "wrong"}])
        self.assertFalse(report["passed"])
        self.assertEqual(report["errors"][0]["paths"], ["index.html"])

    def test_failing_case_reports_steps_and_failed_step_index(self):
        # Seray's finding: Revision only ever saw the assertion message ("step[1]
        # (assert_text): expected text 'wrong text', got '...'"), never the steps
        # that produced it, so it had no way to tell a bad test from a bad app.
        steps = [
            {"op": "goto", "path": "about.html"},
            {"op": "assert_text", "test_id": "about-text", "equals": "wrong text"},
        ]
        report = self.run_case(steps)
        self.assertFalse(report["passed"])
        self.assertEqual(report["errors"][0]["steps"], steps)
        self.assertEqual(report["errors"][0]["failed_step"], 1)

    def test_browser_error_has_no_failed_step_index(self):
        # A browser-level error ("browser error: ...", see
        # test_fill_on_a_select_element_is_a_real_browser_error above) is not tied to
        # one step's own "step[i] (...)" message, so there is no index to report.
        steps = [{"op": "fill", "test_id": "category", "value": "nonfiction"}]
        report = self.run_case(steps)
        self.assertFalse(report["passed"])
        self.assertIsNone(report["errors"][0]["failed_step"])
        self.assertEqual(report["errors"][0]["steps"], steps)


# --- "within": the same seed-data bug as assert_any_text/assert_no_text, but for
# --- actions (click, fill, ...), which still always hit the *first* test_id match.

BOOK_ROWS_HTML = """<!DOCTYPE html>
<html><body>
<div data-testid="book-row"><span data-testid="book-title">Dune</span>
  <button data-testid="delete-btn" onclick="this.closest('[data-testid=book-row]').remove()">Delete</button></div>
<div data-testid="book-row"><span data-testid="book-title">1984</span>
  <button data-testid="delete-btn" onclick="this.closest('[data-testid=book-row]').remove()">Delete</button></div>
<div data-testid="book-row"><span data-testid="book-title">Brave New World</span>
  <button data-testid="delete-btn" onclick="this.closest('[data-testid=book-row]').remove()">Delete</button></div>
</body></html>
"""

BOOK_ROWS_FILES = [{"path": "index.html", "content": BOOK_ROWS_HTML}]


class TestWithinScopesActionsToOneRow(unittest.TestCase):
    """Zehra's second finding: assert_any_text/assert_no_text fixed assertions, but a
    bare action (click, fill, ...) still reaches the first test_id match - "within"
    scopes it to the one row/card that has specific text instead."""

    def run_case(self, steps):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}
        return runner().run(BOOK_ROWS_FILES, [case])

    def test_click_without_within_deletes_the_first_row(self):
        # The bug as reported: a plain click on "delete-btn" always removes Dune
        # (the first row), never the book the case actually meant to delete.
        report = self.run_case([
            {"op": "click", "test_id": "delete-btn"},
            {"op": "assert_no_text", "test_id": "book-title", "equals": "Dune"},
            {"op": "assert_any_text", "test_id": "book-title", "equals": "1984"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_click_within_deletes_the_matching_row_only(self):
        report = self.run_case([
            {"op": "click", "test_id": "delete-btn",
             "within": {"test_id": "book-row", "has_text": "1984"}},
            {"op": "assert_no_text", "test_id": "book-title", "equals": "1984"},
            {"op": "assert_any_text", "test_id": "book-title", "equals": "Dune"},
            {"op": "assert_any_text", "test_id": "book-title", "equals": "Brave New World"},
            {"op": "assert_count", "test_id": "book-row", "equals": 2},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_within_no_container_match_fails_the_case_not_the_suite(self):
        report = self.run_case([
            {"op": "click", "test_id": "delete-btn",
             "within": {"test_id": "book-row", "has_text": "Nonexistent Title"}},
        ])
        self.assertFalse(report["passed"])
        self.assertEqual(report["cases"][0]["status"], "failed")


EDIT_FORM_HTML = """<!DOCTYPE html>
<html><body>
<div data-testid="admin-book-item"></div>
<script>
  var author = "Original Author";
  var item = document.querySelector('[data-testid=admin-book-item]');

  function renderDisplay() {
    item.innerHTML =
      '<span data-testid="admin-book-author">' + author + '</span>' +
      '<button data-testid="edit-btn">Edit</button>';
    item.querySelector('[data-testid=edit-btn]').onclick = renderEdit;
  }

  function renderEdit() {
    // Mirrors admin.js: editing mode renders ONLY the form, the display
    // elements (admin-book-author) are removed from the DOM entirely,
    // not merely hidden, until Save or Cancel.
    item.innerHTML =
      '<input data-testid="edit-author-input" value="' + author + '">' +
      '<div data-testid="edit-error-msg"></div>' +
      '<button data-testid="save-btn">Save</button>' +
      '<button data-testid="cancel-btn">Cancel</button>';
    item.querySelector('[data-testid=save-btn]').onclick = function () {
      var val = item.querySelector('[data-testid=edit-author-input]').value.trim();
      if (!val) {
        item.querySelector('[data-testid=edit-error-msg]').textContent = 'Author cannot be empty.';
        return;
      }
      author = val;
      renderDisplay();
    };
    item.querySelector('[data-testid=cancel-btn]').onclick = renderDisplay;
  }

  renderDisplay();
</script>
</body></html>
"""

EDIT_FORM_FILES = [{"path": "index.html", "content": EDIT_FORM_HTML}]


class TestClosedFormBeforeDisplayAssertion(unittest.TestCase):
    """Sinem's library-app finding (F-1:TC-4): the edit form stays on the page (with
    display-mode hidden, not removed) after a rejected save. Asserting on the display
    test_id while the form is still open finds it but it is hidden, so assert_any_text
    still fails for admin.js's real pattern (the element is removed outright, not just
    hidden) - either way, the fix is the same: close the form before asserting on the
    display element, per prompts/qa.txt rule 7."""

    def run_case(self, steps):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}
        return runner().run(EDIT_FORM_FILES, [case])

    def test_asserting_display_text_while_form_open_fails(self):
        report = self.run_case([
            {"op": "click", "test_id": "edit-btn"},
            {"op": "fill", "test_id": "edit-author-input", "value": ""},
            {"op": "click", "test_id": "save-btn"},
            {"op": "assert_visible", "test_id": "edit-error-msg"},
            {"op": "assert_any_text", "test_id": "admin-book-author", "equals": "Original Author"},
        ])
        self.assertFalse(report["passed"])
        self.assertEqual(report["cases"][0]["status"], "failed")

    def test_cancel_then_assert_display_text_passes(self):
        report = self.run_case([
            {"op": "click", "test_id": "edit-btn"},
            {"op": "fill", "test_id": "edit-author-input", "value": ""},
            {"op": "click", "test_id": "save-btn"},
            {"op": "assert_visible", "test_id": "edit-error-msg"},
            {"op": "click", "test_id": "cancel-btn"},
            {"op": "assert_any_text", "test_id": "admin-book-author", "equals": "Original Author"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_value_on_edit_input_passes_without_closing_form(self):
        report = self.run_case([
            {"op": "click", "test_id": "edit-btn"},
            {"op": "fill", "test_id": "edit-author-input", "value": ""},
            {"op": "click", "test_id": "save-btn"},
            {"op": "assert_visible", "test_id": "edit-error-msg"},
            {"op": "assert_value", "test_id": "edit-author-input", "equals": ""},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])


# --- JS errors in the test report: a failing case's error carries what the page
# --- threw or logged with console.error, so Revision sees why a page broke.

JS_ERROR_FILES = [
    {"path": "index.html", "content": (
        '<!DOCTYPE html><html><body>'
        '<button data-testid="go-btn">Go</button><p data-testid="out"></p>'
        '<script src="app.js"></script></body></html>')},
    {"path": "app.js", "content": (
        'console.log("ready");\n'
        'console.error("store failed to load");\n'
        'document.querySelector(\'[data-testid="go-btn"]\').addEventListener("click", () => {\n'
        '  undefinedFunction();\n'
        '});\n')},
]


class TestConsoleErrorsInReport(unittest.TestCase):
    def run_case(self, steps, files=JS_ERROR_FILES):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}
        return runner().run(files, [case])

    def test_failing_case_reports_uncaught_error_and_console_error(self):
        report = self.run_case([
            {"op": "click", "test_id": "go-btn"},
            {"op": "assert_text", "test_id": "out", "equals": "done"},
        ])
        self.assertFalse(report["passed"])
        logged = report["errors"][0]["console_errors"]
        self.assertTrue(any("store failed to load" in e for e in logged), logged)
        self.assertTrue(any("undefinedFunction" in e for e in logged), logged)
        self.assertFalse(any("ready" in e for e in logged), logged)  # console.log is not an error
        schemas.validate_output("test_report", report)

    def test_js_error_alone_does_not_fail_a_case(self):
        report = self.run_case([
            {"op": "click", "test_id": "go-btn"},
            {"op": "assert_visible", "test_id": "go-btn"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])
        self.assertEqual(report["errors"], [])

    def test_no_console_errors_key_when_the_page_logged_none(self):
        files = [{"path": "index.html", "content": '<p data-testid="out">hi</p>'}]
        report = self.run_case([{"op": "assert_text", "test_id": "out", "equals": "bye"}], files)
        self.assertFalse(report["passed"])
        self.assertNotIn("console_errors", report["errors"][0])

    def test_errors_are_capped_and_deduplicated(self):
        files = [{"path": "index.html", "content": (
            '<p data-testid="out"></p><script>'
            'for (let i = 0; i < 20; i++) console.error("same");'
            'for (let i = 0; i < 20; i++) console.error("err " + i + " " + "x".repeat(1000));'
            '</script>')}]
        report = self.run_case([{"op": "assert_text", "test_id": "out", "equals": "x"}], files)
        logged = report["errors"][0]["console_errors"]
        self.assertEqual(len(logged), runner_module.MAX_CONSOLE_ERRORS)
        self.assertEqual(sum("same" in e for e in logged), 1)
        self.assertTrue(all(len(e) <= runner_module.MAX_CONSOLE_ERROR_CHARS for e in logged))


class TestSuiteTimeoutScalesWithCaseCount(unittest.TestCase):
    """The total time budget comes from core.budgets when not overridden explicitly
    (Seray's core/budgets.py wiring), including TEST_SUITE_SECONDS_PER_CASE scaling."""

    def test_default_total_timeout_uses_budgets_per_case(self):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d",
                "steps": [{"op": "assert_visible", "test_id": "visible-box"}]}
        with mock.patch("testing.runner.budgets.test_suite_timeout_seconds") as scaled:
            scaled.return_value = 999.0
            report = PlaywrightRunner(action_timeout_ms=FAST_TIMEOUT_MS).run(OPS_FILES, [case, case, case])
        scaled.assert_called_once_with(3)
        self.assertTrue(report["passed"])

    def test_explicit_total_timeout_overrides_budgets(self):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d",
                "steps": [{"op": "assert_visible", "test_id": "visible-box"}]}
        with mock.patch("testing.runner.budgets.test_suite_timeout_seconds") as scaled:
            PlaywrightRunner(action_timeout_ms=FAST_TIMEOUT_MS, total_timeout_seconds=42.0).run(OPS_FILES, [case])
        scaled.assert_not_called()


# --- Step-level "has_text": picks among the elements of the step's own test_id by their
# --- exact text. Generic elements only: repeated buttons that share one test id.

CHOICES_HTML = """<!DOCTYPE html>
<html><body>
<p data-testid="result"></p>
<button data-testid="choice" data-v="alpha-beta">Alpha Beta</button>
<button data-testid="choice" data-v="alpha-lower">alpha</button>
<button data-testid="choice" data-v="alpha">Alpha</button>
<button data-testid="choice" data-v="gamma">
    Gamma
</button>
<button data-testid="choice" data-v="delta-epsilon">Delta
   Epsilon</button>
<button data-testid="choice" data-v="special">a+b (c)? [d] $1.00 .* ^x|y \\z</button>
<button data-testid="choice" data-v="same-1">Same</button>
<button data-testid="choice" data-v="same-2">Same</button>
<button data-testid="choice" data-v="hidden" hidden>Hidden</button>
<div data-testid="group"><h2>First</h2>
  <button data-testid="group-choice" data-v="first-yes">Yes</button>
  <button data-testid="group-choice" data-v="first-no">No</button></div>
<div data-testid="group"><h2>Second</h2>
  <button data-testid="group-choice" data-v="second-yes">Yes</button>
  <button data-testid="group-choice" data-v="second-no">No</button></div>
<script>
  document.addEventListener('click', function (event) {
    var button = event.target.closest('button');
    if (button) document.querySelector('[data-testid=result]').textContent = button.dataset.v;
  });
  setTimeout(function () {
    var late = document.createElement('button');
    late.setAttribute('data-testid', 'choice');
    late.dataset.v = 'late';
    late.textContent = 'Late';
    document.body.appendChild(late);
  }, 600);
</script>
</body></html>
"""

CHOICES_FILES = [{"path": "index.html", "content": CHOICES_HTML}]


class TestStepHasText(unittest.TestCase):
    """Real Chromium: exact, trimmed, case-sensitive text matching on the step's own
    elements, alone and together with "within"."""

    def run_steps(self, steps):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}
        return runner().run(CHOICES_FILES, [case])

    def assert_picks(self, has_text, expected, **extra):
        report = self.run_steps([
            {"op": "click", "test_id": "choice", "has_text": has_text, **extra},
            {"op": "assert_text", "test_id": "result", "equals": expected},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_without_has_text_the_first_element_is_used_as_before(self):
        report = self.run_steps([
            {"op": "click", "test_id": "choice"},
            {"op": "assert_text", "test_id": "result", "equals": "alpha-beta"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_none_is_the_same_as_no_has_text(self):
        self.assert_picks(None, "alpha-beta")

    def test_exact_match_not_substring(self):
        self.assert_picks("Alpha", "alpha")  # not "Alpha Beta", which comes first

    def test_case_sensitive(self):
        self.assert_picks("alpha", "alpha-lower")

    def test_surrounding_whitespace_is_trimmed(self):
        self.assert_picks("Gamma", "gamma")
        self.assert_picks("  Gamma ", "gamma")

    def test_inner_whitespace_runs_match_one_space(self):
        self.assert_picks("Delta Epsilon", "delta-epsilon")

    def test_regex_special_characters_are_literal(self):
        self.assert_picks("a+b (c)? [d] $1.00 .* ^x|y \\z", "special")
        report = self.run_steps([{"op": "assert_count", "test_id": "choice", "has_text": ".*", "equals": 0}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_waits_for_an_element_added_later(self):
        self.assert_picks("Late", "late")

    def test_works_inside_within(self):
        report = self.run_steps([
            {"op": "click", "test_id": "group-choice", "has_text": "No",
             "within": {"test_id": "group", "has_text": "Second"}},
            {"op": "assert_text", "test_id": "result", "equals": "second-no"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_several_exact_matches_make_a_single_element_step_fail_as_ambiguous(self):
        for step in ({"op": "click", "test_id": "choice", "has_text": "Same"},
                     {"op": "assert_visible", "test_id": "choice", "has_text": "Same"},
                     {"op": "click", "test_id": "group-choice", "has_text": "Yes"}):
            with self.subTest(step=step):
                report = self.run_steps([step])
                self.assertFalse(report["passed"])
                message = report["cases"][0]["message"]
                self.assertIn("is ambiguous: 2 elements", message)
                self.assertTrue(message.startswith("step[0] ("), message)
                self.assertEqual(report["errors"][0]["failed_step"], 0)

    def test_collection_assertions_accept_several_matches(self):
        report = self.run_steps([
            {"op": "assert_count", "test_id": "choice", "has_text": "Same", "equals": 2},
            {"op": "assert_count", "test_id": "choice", "has_text": "Alpha", "equals": 1},
            {"op": "assert_any_text", "test_id": "choice", "has_text": "Same", "equals": "Same"},
            {"op": "assert_no_text", "test_id": "choice", "has_text": "Alpha", "equals": "Alpha Beta"},
            {"op": "assert_count", "test_id": "group-choice", "has_text": "Yes", "equals": 2},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_single_element_assertions_on_the_filtered_element(self):
        report = self.run_steps([
            {"op": "assert_text", "test_id": "choice", "has_text": "Gamma", "equals": "Gamma"},
            {"op": "assert_visible", "test_id": "choice", "has_text": "Alpha"},
            {"op": "assert_enabled", "test_id": "choice", "has_text": "Alpha"},
            {"op": "assert_hidden", "test_id": "choice", "has_text": "Hidden"},
            {"op": "assert_hidden", "test_id": "choice", "has_text": "No such text"},
        ])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_no_match_fails_the_case_not_the_suite(self):
        missing = {"id": "TC-1", "criterion_id": "AC-1", "description": "d",
                   "steps": [{"op": "click", "test_id": "choice", "has_text": "No such text"}]}
        fine = {"id": "TC-2", "criterion_id": "AC-1", "description": "d",
                "steps": [{"op": "click", "test_id": "choice", "has_text": "Alpha"}]}
        report = runner().run(CHOICES_FILES, [missing, fine])
        self.assertEqual([c["status"] for c in report["cases"]], ["failed", "passed"])
        self.assertIn("step[0] (click) timed out", report["cases"][0]["message"])


def _options_page(markup):
    """A radio group built from ``markup`` (with {text}) and a task row with a plain checkbox."""
    options = "".join(markup.format(text=text) for text in ("Earth", "Mars"))
    return [{"path": "index.html", "content": f"""<!DOCTYPE html><html><body>
<fieldset><legend>Planet</legend>{options}</fieldset><p data-testid="picked"></p>
<ul><li data-testid="task-item"><label><input type="checkbox" data-testid="task-check"><span>Buy milk</span></label></li></ul>
<script>
  document.querySelector('fieldset').addEventListener('change', function (event) {{
    document.querySelector('[data-testid=picked]').textContent = event.target.value;
  }});
</script></body></html>"""}]


class TestOptionTextPlacement(unittest.TestCase):
    """Real Chromium: where the Developer prompts put the test id of an option with its own
    text (developer_html.txt, developer_js.txt), so that has_text finds it."""

    INPUT = '<input type="radio" name="planet" value="{text}">'
    PICK = [{"op": "click", "test_id": "option", "has_text": "Mars"},
            {"op": "assert_text", "test_id": "picked", "equals": "Mars"},
            {"op": "assert_checked", "test_id": "option", "has_text": "Mars", "checked": True},
            {"op": "assert_checked", "test_id": "option", "has_text": "Earth", "checked": False}]

    def run_steps(self, markup, steps):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}
        return runner().run(_options_page(markup), [case])["cases"][0]

    def test_id_on_the_label_or_its_text_selects_the_native_radio(self):
        for markup in ('<label data-testid="option">' + self.INPUT + "<span>{text}</span></label>",
                       "<label>" + self.INPUT + '<span data-testid="option">{text}</span></label>',
                       "<label>" + self.INPUT + '<b>A</b> <span data-testid="option">{text}</span></label>'):
            with self.subTest(markup=markup):
                case = self.run_steps(markup, self.PICK)
                self.assertEqual(case["status"], "passed", case["message"])

    def test_id_on_the_input_or_next_to_a_prefix_is_not_found(self):
        for markup in ("<label>" + self.INPUT.replace("<input", '<input data-testid="option"') + "{text}</label>",
                       '<label data-testid="option">' + self.INPUT + "<b>A</b> {text}</label>"):
            with self.subTest(markup=markup):
                case = self.run_steps(markup, [{"op": "assert_count", "test_id": "option", "equals": 2},
                                               {"op": "assert_count", "test_id": "option", "has_text": "Mars", "equals": 0}])
                self.assertEqual(case["status"], "passed", case["message"])

    def test_checkbox_in_a_list_row_keeps_its_id_on_the_input(self):
        row = {"test_id": "task-item", "has_text": "Buy milk"}
        case = self.run_steps("{text}", [
            {"op": "check", "test_id": "task-check", "within": row},
            {"op": "assert_checked", "test_id": "task-check", "checked": True},
            {"op": "uncheck", "test_id": "task-check", "within": row},
            {"op": "assert_checked", "test_id": "task-check", "checked": False},
            {"op": "press", "test_id": "task-check", "key": "Space"},
            {"op": "assert_checked", "test_id": "task-check", "checked": True}])
        self.assertEqual(case["status"], "passed", case["message"])


DISABLED_HTML = """<!DOCTYPE html>
<html><body>
<button data-testid="submit-btn" disabled>Submit</button>
<input data-testid="locked-input" disabled>
<input type="checkbox" data-testid="locked-check" disabled>
<a data-testid="nav-link" hidden>Dashboard</a>
</body></html>
"""

DISABLED_FILES = [{"path": "index.html", "content": DISABLED_HTML}]


class TestActionTimesOutOnHiddenOrDisabled(unittest.TestCase):
    """Self-audit, prompted by the AC-8 finding (clicking a hidden nav link instead of
    asserting its absence): the same false-alarm timeout happens for a *disabled*
    control, since Playwright's click()/fill()/check() also wait for actionability.
    prompts/qa.txt rule 13 now names assert_disabled for this case too."""

    def run_case(self, steps):
        case = {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}
        return runner().run(DISABLED_FILES, [case])

    def test_clicking_a_disabled_button_times_out(self):
        report = self.run_case([{"op": "click", "test_id": "submit-btn"}])
        self.assertFalse(report["passed"])
        self.assertIn("timed out", report["cases"][0]["message"])

    def test_filling_a_disabled_input_times_out(self):
        report = self.run_case([{"op": "fill", "test_id": "locked-input", "value": "x"}])
        self.assertFalse(report["passed"])
        self.assertIn("timed out", report["cases"][0]["message"])

    def test_checking_a_disabled_checkbox_times_out(self):
        report = self.run_case([{"op": "check", "test_id": "locked-check"}])
        self.assertFalse(report["passed"])
        self.assertIn("timed out", report["cases"][0]["message"])

    def test_assert_disabled_is_the_correct_check_instead(self):
        report = self.run_case([{"op": "assert_disabled", "test_id": "submit-btn"}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])

    def test_assert_hidden_is_the_correct_check_for_a_hidden_link(self):
        report = self.run_case([{"op": "assert_hidden", "test_id": "nav-link"}])
        self.assertTrue(report["passed"], report["cases"][0]["message"])


if __name__ == "__main__":
    unittest.main()
