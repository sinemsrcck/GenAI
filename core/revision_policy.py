"""Revision policy: decides whether to send the app back to the Developer agent.

Reads the QA test_report and the Reviewer's review_report and returns a
revision_decision ``{"retry": bool, "reason": str}``. This module does not run
tests or generate code; it only decides whether another revision pass is
worthwhile, enforcing two safety limits so the test/fix loop cannot run forever:

- at most ``max_revisions`` retries,
- at most ``timeout_seconds`` of wall-clock time since the loop started,
- no retry after a revision that made no progress: it changed no file, or the tests fail
  exactly as before it (same cases, same messages) while the review was approved both times. Another
  pass would get the same inputs again; the failure is often in the test itself.

The input/output data shapes used here are temporary, not the final shared schema.
"""

import time
from numbers import Real
from typing import Callable, Optional

DEFAULT_MAX_REVISIONS = 2
DEFAULT_TIMEOUT_SECONDS = 300.0


class RevisionPolicyError(Exception):
    """Raised when a report is malformed or policy parameters are invalid."""


def _validate_test_report(test_report: dict) -> None:
    if not isinstance(test_report, dict):
        raise RevisionPolicyError("test_report must be a JSON object (dict).")
    if not isinstance(test_report.get("passed"), bool):
        raise RevisionPolicyError("test_report.passed must be a boolean.")
    cases = test_report.get("cases")
    if not isinstance(cases, list):
        raise RevisionPolicyError("test_report.cases must be a list.")
    for i, case in enumerate(cases):
        if not isinstance(case, dict) or not isinstance(case.get("id"), str) or not case["id"].strip():
            raise RevisionPolicyError(f"test_report.cases[{i}] must have a non-empty string 'id'.")
        if case.get("status") not in ("passed", "failed"):
            raise RevisionPolicyError(f"test_report.cases[{i}].status must be 'passed' or 'failed'.")


def _validate_review_report(review_report: dict) -> None:
    if not isinstance(review_report, dict):
        raise RevisionPolicyError("review_report must be a JSON object (dict).")
    if not isinstance(review_report.get("approved"), bool):
        raise RevisionPolicyError("review_report.approved must be a boolean.")
    issues = review_report.get("issues")
    if not isinstance(issues, list):
        raise RevisionPolicyError("review_report.issues must be a list.")
    for i, issue in enumerate(issues):
        if not isinstance(issue, dict) or not isinstance(issue.get("id"), str) or not issue["id"].strip():
            raise RevisionPolicyError(f"review_report.issues[{i}] must have a non-empty string 'id'.")


def _validate_non_negative_number(value, field: str) -> None:
    if not isinstance(value, Real) or isinstance(value, bool) or value < 0:
        raise RevisionPolicyError(f"{field} must be a non-negative number.")


def _validate_non_negative_int(value, field: str) -> None:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise RevisionPolicyError(f"{field} must be a non-negative integer.")


def _failures(test_report: dict) -> set:
    return {(c["id"], c.get("message", "")) for c in test_report["cases"] if c["status"] == "failed"}


def no_progress_reason(
    test_report: dict,
    review_report: dict,
    *,
    previous_test_report: Optional[dict] = None,
    previous_review_report: Optional[dict] = None,
    last_revision_changed: Optional[bool] = None,
) -> Optional[str]:
    """Why the last revision made no progress, or None. The ``previous_*`` reports are the
    ones the last revision was asked to fix, ``last_revision_changed`` whether it changed any
    file; None means there was no revision yet (or the caller does not track it)."""
    if test_report["passed"] and review_report["approved"]:
        return None
    if last_revision_changed is False:
        return "Stopping: the last revision changed no file."
    if previous_test_report is not None and previous_review_report is not None:
        _validate_test_report(previous_test_report)
        _validate_review_report(previous_review_report)
        failures = _failures(test_report)
        reviews_approved = review_report["approved"] and previous_review_report["approved"]
        if reviews_approved and failures and failures == _failures(previous_test_report):
            return "Stopping: the last revision did not change the failing tests (same cases, same messages)."
    return None


def decide_revision(
    test_report: dict,
    review_report: dict,
    revision_count: int,
    *,
    max_revisions: int = DEFAULT_MAX_REVISIONS,
    elapsed_seconds: float = 0.0,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    previous_test_report: Optional[dict] = None,
    previous_review_report: Optional[dict] = None,
    last_revision_changed: Optional[bool] = None,
) -> dict:
    """Decide whether to retry. Pure function; does not track state across calls.

    ``previous_test_report``, ``previous_review_report`` and ``last_revision_changed`` are optional: pass them after a
    revision so that a pass without progress is not repeated."""
    _validate_test_report(test_report)
    _validate_review_report(review_report)
    _validate_non_negative_int(revision_count, "revision_count")
    _validate_non_negative_int(max_revisions, "max_revisions")
    _validate_non_negative_number(elapsed_seconds, "elapsed_seconds")
    _validate_non_negative_number(timeout_seconds, "timeout_seconds")

    passed = test_report["passed"]
    approved = review_report["approved"]
    if passed and approved:
        return {"retry": False, "reason": "All tests passed and the review was approved."}

    if elapsed_seconds >= timeout_seconds:
        return {
            "retry": False,
            "reason": f"Stopping: time budget of {timeout_seconds}s exceeded ({elapsed_seconds}s elapsed).",
        }

    if revision_count >= max_revisions:
        return {
            "retry": False,
            "reason": f"Stopping: reached the maximum of {max_revisions} revision(s).",
        }

    stuck = no_progress_reason(test_report, review_report, previous_test_report=previous_test_report,
                               previous_review_report=previous_review_report,
                               last_revision_changed=last_revision_changed)
    if stuck:
        return {"retry": False, "reason": stuck}

    reasons = []
    failing = [c["id"] for c in test_report["cases"] if c["status"] == "failed"]
    if failing:
        reasons.append(f"failing test cases: {', '.join(failing)}")
    if not approved:
        issue_ids = [i["id"] for i in review_report["issues"]]
        if issue_ids:
            reasons.append(f"unresolved review issues: {', '.join(issue_ids)}")
        else:
            reasons.append("review not approved")
    if not reasons:
        reasons.append("test_report.passed is false")
    return {"retry": True, "reason": "Retrying: " + "; ".join(reasons) + "."}


class RevisionPolicy:
    """Stateful wrapper: tracks revision_count and elapsed time across a test/fix loop."""

    def __init__(
        self,
        max_revisions: int = DEFAULT_MAX_REVISIONS,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        clock: Optional[Callable[[], float]] = None,
    ):
        _validate_non_negative_int(max_revisions, "max_revisions")
        _validate_non_negative_number(timeout_seconds, "timeout_seconds")
        self.max_revisions = max_revisions
        self.timeout_seconds = timeout_seconds
        self._clock = clock or time.monotonic
        self._start: Optional[float] = None
        self.revision_count = 0

    def start(self) -> None:
        """Reset the clock and revision count. Called automatically by the first decide()."""
        self._start = self._clock()
        self.revision_count = 0

    def decide(self, test_report: dict, review_report: dict, *,
               previous_test_report: Optional[dict] = None,
               previous_review_report: Optional[dict] = None,
               last_revision_changed: Optional[bool] = None) -> dict:
        if self._start is None:
            self.start()
        elapsed = self._clock() - self._start
        decision = decide_revision(
            test_report,
            review_report,
            self.revision_count,
            max_revisions=self.max_revisions,
            elapsed_seconds=elapsed,
            timeout_seconds=self.timeout_seconds,
            previous_test_report=previous_test_report,
            previous_review_report=previous_review_report,
            last_revision_changed=last_revision_changed,
        )
        if decision["retry"]:
            self.revision_count += 1
        return decision
