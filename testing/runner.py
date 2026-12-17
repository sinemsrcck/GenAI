"""Test runner: executes QA test cases against the generated app in a real browser.

Takes the Developer agent's ``files`` and the QA agent's ``cases`` (see agents/qa.py)
and produces a test_report: ``{"passed": bool, "cases": [...], "errors": [...]}``.
Unlike agents/qa.py, nothing here is LLM-generated: every case is actually executed
with Playwright in headless Chromium, so a model's own claim that "the app works" is
never taken at face value.

Safe execution rules (this module's part of the team's safe-execution policy, since
it is the only module that runs untrusted, LLM-generated HTML/CSS/JS):
  - Generated files are written to a fresh temporary directory and served only on
    127.0.0.1 (never 0.0.0.0), on an OS-assigned port, and deleted when the run ends.
  - Every network request the page makes is checked; anything that is not same-origin
    with the local server is aborted, so generated code cannot reach the real network.
  - window.alert/confirm/prompt dialogs are auto-dismissed so generated code cannot
    block the headless browser forever.
  - Every action and assertion has a short timeout, each case runs in its own fresh
    browser context, and the whole run is bounded by a total time budget: a stuck or
    infinite-looping page fails the case instead of hanging the suite.

The input/output data shapes used here are temporary, not the final shared schema.
"""

import contextlib
import functools
import http.server
import re
import tempfile
import threading
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

from core import budgets

DEFAULT_ACTION_TIMEOUT_MS = budgets.DEFAULT_TEST_STEP_TIMEOUT_MS
DEFAULT_TOTAL_TIMEOUT_SECONDS = budgets.DEFAULT_TEST_SUITE_TIMEOUT_SECONDS
ENTRY_FILE = "index.html"
# JS errors kept per failing case (uncaught exceptions and console.error), so Revision
# sees why a page broke, not only which assertion failed. Capped to keep prompts short.
MAX_CONSOLE_ERRORS = 5
MAX_CONSOLE_ERROR_CHARS = 300

_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


class TestRunnerError(Exception):
    """Raised for setup failures (bad files, server/browser launch problems).

    Not raised for a test case failing: that is reported as a "failed" entry in the
    returned test_report, not as an exception.
    """


def _check_safe_path(path: str, field: str) -> None:
    """Reject paths that are unsafe on Windows or POSIX. `field` names the path in error messages."""
    if "\x00" in path:
        raise TestRunnerError(f"{field} contains a NUL character: {path!r}")
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).anchor:
        raise TestRunnerError(f"{field} is an absolute path: {path!r}")
    if ":" in path:
        raise TestRunnerError(f"{field} contains ':' (NTFS alternate data stream): {path!r}")
    parts = re.split(r"[\\/]", path)
    if ".." in parts:
        raise TestRunnerError(f"{field} contains path traversal ('..'): {path!r}")
    for part in parts:
        if part in ("", "."):
            continue
        if part[-1] in " .":
            raise TestRunnerError(f"{field} has a path component ending with a space or dot: {path!r}")
        if part.split(".")[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            raise TestRunnerError(f"{field} uses a reserved Windows device name: {path!r}")


def _write_files(files: list, directory: Path) -> None:
    if not isinstance(files, list) or not files:
        raise TestRunnerError("files must be a non-empty list.")
    paths = set()
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise TestRunnerError(f"files[{i}] must be an object with 'path' and 'content'.")
        path, content = entry.get("path"), entry.get("content")
        if not isinstance(path, str) or not path.strip():
            raise TestRunnerError(f"files[{i}].path must be a non-empty string.")
        if not isinstance(content, str):
            raise TestRunnerError(f"files[{i}].content must be a string.")
        _check_safe_path(path, f"files[{i}].path")
        if path in paths:
            raise TestRunnerError(f"Duplicate path in files: {path!r}")
        paths.add(path)

        target = (directory / path).resolve()
        if directory.resolve() not in target.parents:
            raise TestRunnerError(f"files[{i}].path escapes the serving directory: {path!r}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    if ENTRY_FILE not in paths:
        raise TestRunnerError(f"files must include a {ENTRY_FILE!r} entry point.")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # pragma: no cover - silences per-request access logs
        pass


@contextlib.contextmanager
def _serve_directory(directory: Path):
    handler = functools.partial(_QuietHandler, directory=str(directory))
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        port = httpd.server_address[1]
        yield f"http://127.0.0.1:{port}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def _selector(test_id: str) -> str:
    return f'[data-testid="{test_id}"]'


def _exact_text_pattern(text: str) -> "re.Pattern":
    """A pattern for an element whose whole trimmed text is ``text`` (case-sensitive).
    Every character is escaped; runs of whitespace match any run of whitespace."""
    return re.compile(r"^\s*" + r"\s+".join(re.escape(part) for part in text.split()) + r"\s*$")


def _check_single_text_match(locator, step: dict, timeout_ms: int) -> None:
    """A single-element step with has_text must reach exactly one element. Waits for the
    first match like every other step (dynamic content), then fails on several matches
    instead of silently using the first. assert_hidden does not wait: no match passes."""
    if step["op"] != "assert_hidden":
        locator.first.wait_for(state="attached", timeout=timeout_ms)
    count = locator.count()
    if count > 1:
        raise AssertionError(
            f"has_text {step['has_text']!r} is ambiguous: {count} elements with test_id "
            f"{step['test_id']!r} have exactly this text, but this step needs exactly one. "
            "Add \"within\" to pick the surrounding container, or check several elements "
            "with assert_count, assert_any_text or assert_no_text."
        )


def _case_paths(case: dict) -> list:
    """Every page a failing case touches: the entry page plus each "goto" target, in
    order, each once. Static (from the case's steps, not execution), so it is always
    available for test_report.errors[].paths regardless of which step actually failed.
    """
    paths = [ENTRY_FILE]
    for step in case["steps"]:
        if step.get("op") == "goto" and step.get("path") not in paths:
            paths.append(step["path"])
    return paths


_STEP_INDEX_RE = re.compile(r"^step\[(\d+)\]")


def _failed_step_index(message: str) -> Optional[int]:
    """The index parsed back out of a failing case's message (see _run_case's
    "step[{i}] (...)" prefix), or None for a message with no step of its own (a
    suite-level timeout, or a browser-level error not tied to one assertion).
    Parsed rather than returned directly by _run_case, which keeps _run_case's
    (status, message) return unchanged - tests/test_budgets.py monkeypatches it with
    a fake that only returns that 2-tuple.
    """
    match = _STEP_INDEX_RE.match(message)
    return int(match.group(1)) if match else None


def _wait_for_count(locator, expected: int, timeout_ms: int) -> int:
    """locator.count() does not auto-wait/retry, so poll it until it matches or times out."""
    deadline = time.monotonic() + timeout_ms / 1000
    actual = locator.count()
    while actual != expected and time.monotonic() < deadline:
        time.sleep(0.1)
        actual = locator.count()
    return actual


def _matching_text_count(locator, expected: str) -> int:
    """How many elements matching the locator have trimmed text content exactly equal
    to `expected` - a content-based check, unlike assert_count's plain element count."""
    count = locator.count()
    return sum(1 for i in range(count) if (locator.nth(i).text_content() or "").strip() == expected)


def _wait_for_text(locator, expected: str, want_match: bool, timeout_ms: int) -> int:
    """Poll _matching_text_count until it is > 0 (want_match=True) or == 0
    (want_match=False), or timeout. Returns the final count either way."""
    deadline = time.monotonic() + timeout_ms / 1000
    actual = _matching_text_count(locator, expected)
    while ((actual == 0) if want_match else (actual != 0)) and time.monotonic() < deadline:
        time.sleep(0.1)
        actual = _matching_text_count(locator, expected)
    return actual


def _run_step(page, step: dict, timeout_ms: int, base_url: str) -> None:
    op = step["op"]
    if op == "reload":
        page.reload(timeout=timeout_ms)
        return
    if op == "goto":
        # agents/qa.py already rejects absolute/protocol-relative paths, so this always
        # stays within the served app's own origin.
        page.goto(f"{base_url}/{step['path']}", timeout=timeout_ms)
        return

    if "within" in step:
        # Scopes every lookup below to the container row/card that has this text, so an
        # action or assertion reaches the one matching item (e.g. the newly added or
        # specifically-named one) instead of always the first test_id match on the page
        # (which could be seed/pre-existing data).
        within = step["within"]
        container = page.locator(_selector(within["test_id"])).filter(has_text=within["has_text"])
        base_locator = container.locator(_selector(step["test_id"]))
    else:
        base_locator = page.locator(_selector(step["test_id"]))
    own_text = step.get("has_text")
    if own_text is not None:
        # Keeps only the step's own matches whose text is exactly has_text: trimmed,
        # case-sensitive, any run of whitespace counted as one space. Unlike "within",
        # which picks a surrounding container, this picks among the elements themselves.
        base_locator = base_locator.filter(has_text=_exact_text_pattern(own_text))
    if op == "assert_count":
        # Must count every match, not just the first: .first below would always
        # report 0 or 1 regardless of how many elements actually matched.
        actual = _wait_for_count(base_locator, step["equals"], timeout_ms)
        if actual != step["equals"]:
            raise AssertionError(f"expected {step['equals']} matching element(s), got {actual}")
        return
    if op == "assert_any_text":
        # Content-based, not positional: passes if any matching element has this text,
        # regardless of where it sits among others (e.g. pre-existing/seed items).
        actual = _wait_for_text(base_locator, step["equals"], want_match=True, timeout_ms=timeout_ms)
        if actual == 0:
            raise AssertionError(f"expected some element to have text {step['equals']!r}, none did")
        return
    if op == "assert_no_text":
        actual = _wait_for_text(base_locator, step["equals"], want_match=False, timeout_ms=timeout_ms)
        if actual != 0:
            raise AssertionError(f"expected no element to have text {step['equals']!r}, but {actual} did")
        return

    if own_text is not None:
        _check_single_text_match(base_locator, step, timeout_ms)
    locator = base_locator.first
    if op == "click":
        locator.click(timeout=timeout_ms)
    elif op == "fill":
        locator.fill(step["value"], timeout=timeout_ms)
    elif op == "select":
        locator.select_option(step["value"], timeout=timeout_ms)
    elif op == "check":
        locator.check(timeout=timeout_ms)
    elif op == "uncheck":
        locator.uncheck(timeout=timeout_ms)
    elif op == "hover":
        locator.hover(timeout=timeout_ms)
    elif op == "press":
        locator.press(step["key"], timeout=timeout_ms)
    elif op == "assert_visible":
        locator.wait_for(state="visible", timeout=timeout_ms)
    elif op == "assert_hidden":
        locator.wait_for(state="hidden", timeout=timeout_ms)
    elif op == "assert_enabled":
        actual = locator.is_enabled(timeout=timeout_ms)
        if not actual:
            raise AssertionError("expected the element to be enabled, it was disabled")
    elif op == "assert_disabled":
        actual = locator.is_enabled(timeout=timeout_ms)
        if actual:
            raise AssertionError("expected the element to be disabled, it was enabled")
    elif op == "assert_checked":
        actual = locator.is_checked(timeout=timeout_ms)
        if actual != step["checked"]:
            raise AssertionError(f"expected checked={step['checked']!r}, got {actual!r}")
    elif op == "assert_text":
        locator.wait_for(state="visible", timeout=timeout_ms)
        actual = (locator.text_content(timeout=timeout_ms) or "").strip()
        if actual != step["equals"]:
            raise AssertionError(f"expected text {step['equals']!r}, got {actual!r}")
    elif op == "assert_value":
        # Unlike assert_text, this reads the live value of an <input>/<textarea>/<select>
        # (what the user typed or picked), not its rendered text content.
        actual = locator.input_value(timeout=timeout_ms)
        if actual != step["equals"]:
            raise AssertionError(f"expected value {step['equals']!r}, got {actual!r}")
    else:
        raise TestRunnerError(f"Unsupported op: {op!r}")


def _record_console_error(errors: list, text: str) -> None:
    """Add one JS error line, trimmed, once, up to MAX_CONSOLE_ERRORS."""
    text = " ".join(str(text).split())[:MAX_CONSOLE_ERROR_CHARS]
    if text and text not in errors and len(errors) < MAX_CONSOLE_ERRORS:
        errors.append(text)


class TestRunner:
    def __init__(
        self,
        *,
        action_timeout_ms: Optional[int] = None,
        total_timeout_seconds: Optional[float] = None,
        browser_type: str = "chromium",
    ):
        # None = read from the environment (core/budgets.py): TEST_STEP_TIMEOUT_MS, and
        # TEST_SUITE_TIMEOUT_SECONDS / TEST_SUITE_SECONDS_PER_CASE when run() knows the case count.
        self.action_timeout_ms = budgets.test_step_timeout_ms() if action_timeout_ms is None else action_timeout_ms
        self.total_timeout_seconds = total_timeout_seconds
        self.browser_type = browser_type

    def run(self, files: list, cases: list) -> dict:
        """Run every case against the given files in a real headless browser.

        Returns a test_report ``{"passed", "cases", "errors"}``. Raises TestRunnerError
        for setup problems (bad input, failure to launch); a case that fails during
        execution is reported with status "failed", not raised.
        """
        if not isinstance(cases, list) or not cases:
            raise TestRunnerError("cases must be a non-empty list.")

        with tempfile.TemporaryDirectory(prefix="devcrew_qa_") as tmp:
            directory = Path(tmp)
            _write_files(files, directory)
            with _serve_directory(directory) as base_url:
                return self._run_all(base_url, cases)

    def _run_all(self, base_url: str, cases: list) -> dict:
        result_cases = []
        errors = []
        start = time.monotonic()
        total_timeout = self.total_timeout_seconds
        if total_timeout is None:
            total_timeout = budgets.test_suite_timeout_seconds(len(cases))
        with sync_playwright() as p:
            browser = getattr(p, self.browser_type).launch(headless=True)
            try:
                for case in cases:
                    self._console_errors = []
                    if time.monotonic() - start >= total_timeout:
                        status, message = "failed", "Skipped: total test suite time budget exceeded."
                    else:
                        status, message = self._run_case(browser, base_url, case)
                    result_cases.append({
                        "id": case["id"],
                        "criterion_id": case["criterion_id"],
                        "description": case["description"],
                        "status": status,
                        "message": message,
                    })
                    if status == "failed":
                        error = {
                            "case_id": case["id"], "criterion_id": case["criterion_id"],
                            "message": message, "paths": _case_paths(case),
                            "steps": case["steps"], "failed_step": _failed_step_index(message),
                        }
                        # Read from self, not returned by _run_case, so its (status, message)
                        # return stays as tests/test_budgets.py expects.
                        if self._console_errors:
                            error["console_errors"] = list(self._console_errors)
                        errors.append(error)
            finally:
                browser.close()
        return {
            "passed": all(c["status"] == "passed" for c in result_cases),
            "cases": result_cases,
            "errors": errors,
        }

    def _run_case(self, browser, base_url: str, case: dict):
        context = browser.new_context()
        context.set_default_timeout(self.action_timeout_ms)
        context.on("dialog", lambda dialog: dialog.dismiss())
        # Safety: generated code can only reach the local app, never the real network.
        context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base_url)
                       else route.abort())
        page = context.new_page()
        # Collected for the test report only: a JS error does not fail a case by itself.
        console_errors = self._console_errors = []
        page.on("pageerror", lambda exc: _record_console_error(console_errors, f"Uncaught {exc}"))
        page.on("console", lambda msg: msg.type == "error"
                and _record_console_error(console_errors, f"console.error: {msg.text}"))
        try:
            page.goto(f"{base_url}/{ENTRY_FILE}", timeout=self.action_timeout_ms)
            for i, step in enumerate(case["steps"]):
                try:
                    _run_step(page, step, self.action_timeout_ms, base_url)
                except PlaywrightTimeoutError as exc:
                    return "failed", f"step[{i}] ({step['op']}) timed out: {str(exc).splitlines()[0]}"
                except AssertionError as exc:
                    return "failed", f"step[{i}] ({step['op']}): {exc}"
            return "passed", ""
        except PlaywrightError as exc:
            return "failed", f"browser error: {exc}"
        finally:
            context.close()
