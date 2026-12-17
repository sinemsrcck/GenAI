import json
import unittest
from pathlib import Path

from core.revision_policy import (
    DEFAULT_MAX_REVISIONS,
    no_progress_reason,
    DEFAULT_TIMEOUT_SECONDS,
    RevisionPolicy,
    RevisionPolicyError,
    decide_revision,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "revision_policy"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class RevisionPolicyTestBase(unittest.TestCase):
    def setUp(self):
        self.passing_tests = load_fixture("test_report_passing.json")
        self.failing_tests = load_fixture("test_report_failing.json")
        self.approved_review = load_fixture("review_report_approved.json")
        self.rejected_review = load_fixture("review_report_rejected.json")


class TestDecideRevisionSuccess(RevisionPolicyTestBase):
    def test_passing_and_approved_stops(self):
        decision = decide_revision(self.passing_tests, self.approved_review, 0)
        self.assertEqual(decision, {"retry": False, "reason": "All tests passed and the review was approved."})

    def test_failing_tests_retries(self):
        decision = decide_revision(self.failing_tests, self.approved_review, 0)
        self.assertTrue(decision["retry"])
        self.assertIn("TC-2", decision["reason"])
        self.assertIn("TC-4", decision["reason"])
        self.assertIn("TC-5", decision["reason"])
        self.assertNotIn("TC-1", decision["reason"])

    def test_review_not_approved_retries(self):
        decision = decide_revision(self.passing_tests, self.rejected_review, 0)
        self.assertTrue(decision["retry"])
        self.assertIn("RV-1", decision["reason"])
        self.assertIn("RV-2", decision["reason"])
        self.assertIn("RV-3", decision["reason"])

    def test_both_failing_retries_with_combined_reason(self):
        decision = decide_revision(self.failing_tests, self.rejected_review, 0)
        self.assertTrue(decision["retry"])
        self.assertIn("failing test cases", decision["reason"])
        self.assertIn("unresolved review issues", decision["reason"])

    def test_review_not_approved_no_issues_listed(self):
        review = {"approved": False, "issues": []}
        decision = decide_revision(self.passing_tests, review, 0)
        self.assertTrue(decision["retry"])
        self.assertIn("review not approved", decision["reason"])


class TestMaxRevisions(RevisionPolicyTestBase):
    def test_default_max_revisions_is_two(self):
        self.assertEqual(DEFAULT_MAX_REVISIONS, 2)

    def test_stops_at_max_revisions(self):
        decision = decide_revision(self.failing_tests, self.rejected_review, 2, max_revisions=2)
        self.assertEqual(decision["retry"], False)
        self.assertIn("maximum of 2 revision(s)", decision["reason"])

    def test_retries_below_max_revisions(self):
        decision = decide_revision(self.failing_tests, self.rejected_review, 1, max_revisions=2)
        self.assertTrue(decision["retry"])

    def test_zero_max_revisions_never_retries(self):
        decision = decide_revision(self.failing_tests, self.rejected_review, 0, max_revisions=0)
        self.assertFalse(decision["retry"])


class TestTimeout(RevisionPolicyTestBase):
    def test_default_timeout_is_300(self):
        self.assertEqual(DEFAULT_TIMEOUT_SECONDS, 300.0)

    def test_stops_when_timeout_exceeded(self):
        decision = decide_revision(
            self.failing_tests, self.rejected_review, 0,
            elapsed_seconds=301, timeout_seconds=300,
        )
        self.assertFalse(decision["retry"])
        self.assertIn("time budget", decision["reason"])

    def test_timeout_checked_before_max_revisions(self):
        # Even with revisions left, an exceeded time budget still stops the loop.
        decision = decide_revision(
            self.failing_tests, self.rejected_review, 0,
            max_revisions=5, elapsed_seconds=999, timeout_seconds=300,
        )
        self.assertFalse(decision["retry"])
        self.assertIn("time budget", decision["reason"])

    def test_within_timeout_still_retries(self):
        decision = decide_revision(
            self.failing_tests, self.rejected_review, 0,
            elapsed_seconds=10, timeout_seconds=300,
        )
        self.assertTrue(decision["retry"])


class TestInputValidation(RevisionPolicyTestBase):
    def test_test_report_not_dict(self):
        with self.assertRaises(RevisionPolicyError) as ctx:
            decide_revision([], self.approved_review, 0)
        self.assertIn("test_report must be a JSON object", str(ctx.exception))

    def test_test_report_passed_missing(self):
        with self.assertRaises(RevisionPolicyError) as ctx:
            decide_revision({"cases": []}, self.approved_review, 0)
        self.assertIn("test_report.passed must be a boolean", str(ctx.exception))

    def test_test_report_case_missing_status(self):
        report = {"passed": False, "cases": [{"id": "TC-1"}]}
        with self.assertRaises(RevisionPolicyError) as ctx:
            decide_revision(report, self.approved_review, 0)
        self.assertIn("status must be 'passed' or 'failed'", str(ctx.exception))

    def test_review_report_not_dict(self):
        with self.assertRaises(RevisionPolicyError):
            decide_revision(self.passing_tests, None, 0)

    def test_review_report_approved_wrong_type(self):
        with self.assertRaises(RevisionPolicyError) as ctx:
            decide_revision(self.passing_tests, {"approved": "yes", "issues": []}, 0)
        self.assertIn("review_report.approved must be a boolean", str(ctx.exception))

    def test_negative_revision_count_rejected(self):
        with self.assertRaises(RevisionPolicyError):
            decide_revision(self.passing_tests, self.approved_review, -1)

    def test_bool_rejected_as_revision_count(self):
        with self.assertRaises(RevisionPolicyError):
            decide_revision(self.passing_tests, self.approved_review, True)

    def test_negative_elapsed_seconds_rejected(self):
        with self.assertRaises(RevisionPolicyError):
            decide_revision(self.passing_tests, self.approved_review, 0, elapsed_seconds=-1)


class TestRevisionPolicyStateful(RevisionPolicyTestBase):
    def test_tracks_revision_count_across_calls(self):
        policy = RevisionPolicy(max_revisions=2, clock=lambda: 0.0)
        d1 = policy.decide(self.failing_tests, self.rejected_review)
        self.assertTrue(d1["retry"])
        self.assertEqual(policy.revision_count, 1)
        d2 = policy.decide(self.failing_tests, self.rejected_review)
        self.assertTrue(d2["retry"])
        self.assertEqual(policy.revision_count, 2)
        d3 = policy.decide(self.failing_tests, self.rejected_review)
        self.assertFalse(d3["retry"])
        self.assertIn("maximum of 2 revision(s)", d3["reason"])
        self.assertEqual(policy.revision_count, 2)

    def test_does_not_increment_on_success(self):
        policy = RevisionPolicy(clock=lambda: 0.0)
        decision = policy.decide(self.passing_tests, self.approved_review)
        self.assertFalse(decision["retry"])
        self.assertEqual(policy.revision_count, 0)

    def test_clock_drives_timeout(self):
        times = iter([0.0, 400.0])
        policy = RevisionPolicy(timeout_seconds=300, clock=lambda: next(times))
        decision = policy.decide(self.failing_tests, self.rejected_review)
        self.assertFalse(decision["retry"])
        self.assertIn("time budget", decision["reason"])

    def test_start_resets_count_and_clock(self):
        times = iter([0.0, 0.0, 100.0, 100.0])
        policy = RevisionPolicy(max_revisions=1, clock=lambda: next(times))
        policy.decide(self.failing_tests, self.rejected_review)
        self.assertEqual(policy.revision_count, 1)
        policy.start()
        self.assertEqual(policy.revision_count, 0)
        decision = policy.decide(self.failing_tests, self.rejected_review)
        self.assertTrue(decision["retry"])

    def test_invalid_constructor_args_rejected(self):
        with self.assertRaises(RevisionPolicyError):
            RevisionPolicy(max_revisions=-1)
        with self.assertRaises(RevisionPolicyError):
            RevisionPolicy(timeout_seconds=-1)




class TestNoProgress(RevisionPolicyTestBase):
    def decide(self, tests, review, **last):
        return decide_revision(tests, review, 1, max_revisions=5, **last)

    def test_same_failures_with_approved_reviews_stop(self):
        decision = self.decide(self.failing_tests, self.approved_review,
                               previous_test_report=self.failing_tests,
                               previous_review_report=self.approved_review, last_revision_changed=True)
        self.assertFalse(decision["retry"])
        self.assertIn("did not change the failing tests", decision["reason"])

    def test_changed_message_is_progress(self):
        previous = json.loads(json.dumps(self.failing_tests))
        for case in previous["cases"]:
            if case["status"] == "failed":
                case["message"] = "an earlier, different failure"
        decision = self.decide(self.failing_tests, self.approved_review, previous_test_report=previous,
                               previous_review_report=self.approved_review, last_revision_changed=True)
        self.assertTrue(decision["retry"])

    def test_review_fixed_counts_as_progress(self):
        decision = self.decide(self.failing_tests, self.approved_review,
                               previous_test_report=self.failing_tests,
                               previous_review_report=self.rejected_review, last_revision_changed=True)
        self.assertTrue(decision["retry"])

    def test_revision_without_changes_stops(self):
        decision = self.decide(self.failing_tests, self.rejected_review, last_revision_changed=False)
        self.assertFalse(decision["retry"])
        self.assertIn("changed no file", decision["reason"])

    def test_success_is_not_a_stall(self):
        self.assertIsNone(no_progress_reason(self.passing_tests, self.approved_review,
                                             previous_test_report=self.passing_tests,
                                             previous_review_report=self.approved_review,
                                             last_revision_changed=False))
        decision = self.decide(self.passing_tests, self.approved_review, last_revision_changed=False)
        self.assertEqual(decision["reason"], "All tests passed and the review was approved.")

    def test_limits_come_first(self):
        decision = decide_revision(self.failing_tests, self.approved_review, 2, max_revisions=2,
                                   last_revision_changed=False)
        self.assertIn("maximum", decision["reason"])

    def test_without_history_nothing_changes(self):
        self.assertTrue(self.decide(self.failing_tests, self.approved_review)["retry"])

    def test_stateful_policy_passes_history(self):
        policy = RevisionPolicy(max_revisions=5, clock=lambda: 0.0)
        self.assertTrue(policy.decide(self.failing_tests, self.approved_review)["retry"])
        decision = policy.decide(self.failing_tests, self.approved_review,
                                 previous_test_report=self.failing_tests,
                                 previous_review_report=self.approved_review)
        self.assertFalse(decision["retry"])
        self.assertEqual(policy.revision_count, 1)

if __name__ == "__main__":
    unittest.main()
