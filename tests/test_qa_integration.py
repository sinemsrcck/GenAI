"""Integration test for İrem's own module: QAAgent -> TestRunner -> RevisionPolicy.

REAL BROWSER for the TestRunner step (see tests/test_runner.py); QAAgent uses a mock
LLM, the same approach Sinem's tests/test_developer_revision_flow.py uses for
DeveloperAgent/RevisionAgent. This shows the three QA-owned pieces fit together:
QAAgent's cases are exactly what TestRunner can execute, and TestRunner's test_report
is exactly what RevisionPolicy expects.
"""

import json
import unittest
from pathlib import Path
from unittest import mock

from agents.qa import QAAgent
from core.revision_policy import RevisionPolicy
from testing.runner import TestRunner
from tests.test_runner import BUGGY_FILES, FIXED_FILES

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_fixture(*parts):
    return json.loads((FIXTURES.joinpath(*parts)).read_text(encoding="utf-8"))


class TestQARevisionFlow(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("qa", "requirements.json")
        self.architecture = load_fixture("qa", "architecture.json")
        self.raw_cases = load_fixture("qa", "test_cases.json")
        self.rejected_review = load_fixture("revision_policy", "review_report_rejected.json")
        self.approved_review = load_fixture("revision_policy", "review_report_approved.json")

        qa_llm = mock.Mock(return_value=json.dumps(self.raw_cases))
        self.cases = QAAgent(qa_llm).run(self.requirements, self.architecture)
        self.qa_llm = qa_llm
        self.runner = TestRunner(action_timeout_ms=1000)
        self.policy = RevisionPolicy(max_revisions=2, clock=lambda: 0.0)

    def test_qa_prompt_uses_real_test_ids(self):
        prompt = self.qa_llm.call_args.args[0]
        for value in self.architecture["test_ids"].values():
            self.assertIn(value, prompt)

    def test_qa_cases_feed_runner_directly(self):
        # No conversion between QAAgent's output and TestRunner's input.
        report = self.runner.run(FIXED_FILES, self.cases)
        self.assertTrue(report["passed"])

    def test_buggy_app_triggers_retry(self):
        test_report = self.runner.run(BUGGY_FILES, self.cases)
        self.assertFalse(test_report["passed"])

        decision = self.policy.decide(test_report, self.rejected_review)
        self.assertTrue(decision["retry"])
        self.assertIn("TC-2", decision["reason"])
        self.assertEqual(self.policy.revision_count, 1)

    def test_fixed_app_stops_the_loop(self):
        test_report = self.runner.run(FIXED_FILES, self.cases)
        self.assertTrue(test_report["passed"])

        decision = self.policy.decide(test_report, self.approved_review)
        self.assertFalse(decision["retry"])
        self.assertEqual(self.policy.revision_count, 0)

    def test_full_loop_retries_then_stops(self):
        """Simulates the real orchestration: buggy app fails once, then the (mock) fix passes."""
        first = self.runner.run(BUGGY_FILES, self.cases)
        d1 = self.policy.decide(first, self.rejected_review)
        self.assertTrue(d1["retry"])

        second = self.runner.run(FIXED_FILES, self.cases)
        d2 = self.policy.decide(second, self.approved_review)
        self.assertFalse(d2["retry"])
        self.assertEqual(self.policy.revision_count, 1)


if __name__ == "__main__":
    unittest.main()
