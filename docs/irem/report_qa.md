# QA Engineering and Revision Control (İrem)

## 1. Test strategy

The QA Engineer owns three modules: `agents/qa.py` (test case generation), `testing/runner.py`
(real browser execution), and `core/revision_policy.py` (the retry/stop decision). None of them run or
generate application code; they only check it and decide what happens next.

**Test case generation.** `QAAgent` turns `requirements.acceptance_criteria` and
`architecture.test_ids` into Playwright-style test cases. Every step targets an element only by its
`data-testid` value — never a CSS class, an element id, or visible text — so a test cannot break just
because the Developer agent chose different styling or wording. Ten operations cover what a small web
app needs: `click`, `fill`, `check`, `uncheck`, `press`, `reload`, and the assertions `assert_visible`,
`assert_hidden`, `assert_checked`, `assert_count`, `assert_text`. The agent's output is rejected if any
step uses a `test_id` outside `architecture.test_ids`, or if any acceptance criterion ends up with zero
test cases.

**Real execution, not a model's opinion.** `TestRunner` is the part that keeps the system honest: it
writes the generated files to a temporary directory, serves them on `127.0.0.1` with Python's own
`http.server`, and runs every case in headless Chromium through Playwright. A model's own claim that
"the tests passed" is never accepted — the browser either does what the case describes or it does not.

**Safe execution.** Since this is the only module that executes untrusted, LLM-generated HTML/CSS/JS,
it runs under several constraints:

- requests to anything other than the local server are aborted (`context.route`), so generated code
  cannot reach the real network;
- `alert`/`confirm`/`prompt` dialogs are auto-dismissed, so generated code cannot block the headless
  browser;
- every action and assertion has a timeout (default 5s), every case runs in its own fresh browser
  context, and the whole run is bounded by a total time budget (default 120s) — a stuck or
  infinite-looping page fails that one case instead of hanging the suite;
- file paths from the Developer agent are checked the same way as in `agents/developer.py` (no
  absolute paths, no `..` traversal, no writing outside the temp directory) before anything is written
  to disk.

## 2. Example run: known bugs, caught mechanically

The same to-do app Sinem's `DeveloperAgent`/`RevisionAgent` examples use
(`tests/fixtures/runner/{buggy,fixed}/`) was run through the QA pipeline both before and after revision,
using the acceptance criteria's five generated test cases.

**Before revision** (`tests/fixtures/runner/buggy/`) — `passed: false`:

| Case | Criterion | Result | Why |
|---|---|---|---|
| TC-1 Add a task | AC-1 | passed | — |
| TC-2 Reject empty input | AC-2 | **failed** | input not trimmed/checked; an empty task is added |
| TC-3 Mark completed | AC-3 | passed | — |
| TC-4 Delete a task | AC-4 | **failed** | Delete button has no `data-testid="delete-btn"` |
| TC-5 Keep tasks after reload | AC-5 | **failed** | `loadTasks()` is defined but never called on page load |

**After revision** (`tests/fixtures/runner/fixed/`) — `passed: true`, all 5 cases pass, 0 errors.

This is the same set of three bugs Sinem's `test_report.json` fixture describes — the browser-level
result and the hand-written fixture agree, which is the point: the runner finds real behavior, not a
guess about the code.

## 3. Revision loop

`core/revision_policy.py` turns the QA `test_report` and the Reviewer's `review_report` into a
`revision_decision` (`{"retry": bool, "reason": str}`). It is a pure function
(`decide_revision`) plus a small stateful wrapper (`RevisionPolicy`) that the orchestrator calls once
per round:

1. If every test passed **and** the review was approved, stop — the reason names that.
2. Otherwise, if the time budget (default 300s) is already used up, stop and say so, regardless of
   how many revisions are left.
3. Otherwise, if the revision count has reached the limit (default **2**), stop and say so.
4. Otherwise, retry, and the reason lists exactly which test case ids failed and which review issue
   ids are unresolved — so the Developer agent's next prompt can point at specifics instead of
   "something is wrong."

Applied to the example above: round 1 (buggy app, review not approved) → `retry: true`, reason names
`TC-2`, `TC-4`, `TC-5`. Round 2 (fixed app, review approved) → `retry: false`. The two-revision cap and
the time budget exist so a model that cannot fix an issue does not turn into an unbounded loop — this
is the module's part of the team's safe-execution policy.

## How to reproduce

```
source .venv/bin/activate
pytest tests/test_qa.py tests/test_revision_policy.py -q          # mock-based, no browser
pytest tests/test_runner.py tests/test_qa_integration.py -q       # real headless Chromium
```
