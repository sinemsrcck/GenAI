import json
import unittest
from pathlib import Path
from unittest import mock

from core.llm import LLMRequestError, LLMTruncatedResponseError
from agents.architect import (
    ArchitectAgent,
    ArchitectAgentError,
    build_prompt,
    load_prompt_template,
    parse_response,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "developer"


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "architect"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def load_example(name):
    return json.loads((EXAMPLES / name).read_text(encoding="utf-8"))


class ArchitectAgentTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")

    def run_agent(self, raw):
        llm = mock.Mock(return_value=raw)
        return ArchitectAgent(llm).run(self.requirements)

    def assert_rejected(self, raw, message_part):
        with self.assertRaises(ArchitectAgentError) as ctx:
            self.run_agent(raw)
        self.assertIn(message_part, str(ctx.exception))

    def with_files(self, files):
        return json.dumps(dict(self.architecture, files=files))


class TestSuccess(ArchitectAgentTestBase):
    def test_valid_response_returns_architecture(self):
        llm = mock.Mock(return_value=json.dumps(self.architecture))
        result = ArchitectAgent(llm).run(self.requirements)
        self.assertEqual(result, self.architecture)
        llm.assert_called_once()
        self.assertIsInstance(llm.call_args.args[0], str)

    def test_parse_response_direct(self):
        self.assertEqual(parse_response(json.dumps(self.architecture), self.requirements), self.architecture)


class TestInvalidJson(ArchitectAgentTestBase):
    def test_not_json(self):
        self.assert_rejected("Here is the plan!", "not valid JSON")

    def test_code_fences(self):
        self.assert_rejected("```json\n" + json.dumps(self.architecture) + "\n```", "not valid JSON")

    def test_duplicate_keys(self):
        raw = json.dumps(self.architecture)[:-1] + ', "test_ids": {}}'
        self.assert_rejected(raw, "duplicate key: 'test_ids'")

    def test_non_string_response(self):
        self.assert_rejected(None, "must be a string")


class TestSchemaAndRules(ArchitectAgentTestBase):
    def test_missing_test_ids(self):
        data = {k: v for k, v in self.architecture.items() if k != "test_ids"}
        self.assert_rejected(json.dumps(data), "architecture schema")

    def test_empty_test_ids(self):
        self.assert_rejected(json.dumps(dict(self.architecture, test_ids={})), "test_ids must not be empty")

    def test_python_file_rejected(self):
        files = self.architecture["files"] + [{"path": "server.py", "purpose": "Backend."}]
        self.assert_rejected(self.with_files(files), "File type not allowed")

    def test_missing_index_html(self):
        files = [f for f in self.architecture["files"] if f["path"] != "index.html"]
        self.assert_rejected(self.with_files(files), "must include 'index.html'")

    def test_duplicate_path(self):
        files = self.architecture["files"] + [self.architecture["files"][1]]
        self.assert_rejected(self.with_files(files), "Duplicate file path")

    def test_too_many_files(self):
        files = [{"path": "index.html", "purpose": "x"}] + [
            {"path": f"part{i}.js", "purpose": "x"} for i in range(10)]
        self.assert_rejected(self.with_files(files), "Too many files")

    def test_ten_files_accepted(self):
        files = [{"path": "index.html", "purpose": "x"}] + [
            {"path": f"part{i}.js", "purpose": "x"} for i in range(9)]
        self.assertEqual(len(self.run_agent(self.with_files(files))["files"]), 10)


class TestRequiredTestIds(ArchitectAgentTestBase):
    def setUp(self):
        super().setUp()
        self.requirements = dict(self.requirements, required_test_ids=["bill-input", "calc-btn"])

    def arch_with(self, test_ids):
        return json.dumps(dict(self.architecture, test_ids=test_ids))

    def test_present_passes(self):
        result = parse_response(self.arch_with({"bill_input": "bill-input", "calc_button": "calc-btn"}),
                                self.requirements)
        self.assertEqual(result["test_ids"]["calc_button"], "calc-btn")

    def test_missing_rejected(self):
        self.assert_rejected(self.arch_with({"bill_input": "bill-input"}), "calc-btn")

    def test_renamed_rejected(self):
        self.assert_rejected(
            self.arch_with({"bill_input": "bill-input", "calc_button": "calculate-btn"}), "calc-btn")


class TestMultiPage(ArchitectAgentTestBase):
    def setUp(self):
        super().setUp()
        self.requirements = load_example("catalog_requirements.json")
        self.architecture = load_example("catalog_architecture.json")

    def changed(self, **changes):
        return json.dumps(dict(self.architecture, **changes))

    def test_valid_plan(self):
        self.assertEqual(self.run_agent(self.changed()), self.architecture)

    def test_pages_required(self):
        data = {k: v for k, v in self.architecture.items() if k != "pages"}
        self.assert_rejected(json.dumps(data), "pages is required")
        self.assert_rejected(self.changed(pages=[]), "pages is required")

    def test_html_file_missing_from_pages(self):
        self.assert_rejected(self.changed(pages=self.architecture["pages"][:1]),
                             "missing HTML files: ['admin.html']")

    def test_test_id_on_no_page(self):
        test_ids = dict(self.architecture["test_ids"], extra="extra-btn")
        self.assert_rejected(self.changed(test_ids=test_ids), "on no page: ['extra-btn']")

    def test_single_page_may_list_pages_partially(self):
        architecture = load_fixture("architecture.json")
        architecture["pages"] = [{"path": "index.html", "title": "To-Do"}]
        requirements = load_fixture("requirements.json")
        self.assertEqual(parse_response(json.dumps(architecture), requirements), architecture)


class TestCriteriaCoverage(ArchitectAgentTestBase):
    def with_coverage(self, coverage):
        design = dict(self.architecture["design"], criteria_coverage=coverage)
        return json.dumps(dict(self.architecture, design=design))

    def coverage(self, **changes):
        base = {c["id"]: ["add-btn"] for c in self.requirements["acceptance_criteria"]}
        return dict(base, **changes)

    def test_old_single_page_fixture_still_passes(self):
        self.assertNotIn("criteria_coverage", self.architecture["design"])
        self.assertNotIn("pages", self.architecture)
        self.assertEqual(self.run_agent(json.dumps(self.architecture)), self.architecture)

    def test_valid_with_empty_list(self):
        result = self.run_agent(self.with_coverage(self.coverage(**{"AC-2": []})))
        self.assertEqual(result["design"]["criteria_coverage"]["AC-2"], [])

    def test_missing_criterion(self):
        coverage = self.coverage()
        del coverage["AC-3"]
        self.assert_rejected(self.with_coverage(coverage), "missing acceptance criteria: ['AC-3']")

    def test_unknown_criterion(self):
        self.assert_rejected(self.with_coverage(self.coverage(**{"AC-99": []})),
                             "unknown acceptance criteria: ['AC-99']")

    def test_unknown_test_id(self):
        # Element names are not test ids.
        for bad in ("nope", "add_button"):
            self.assert_rejected(self.with_coverage(self.coverage(**{"AC-1": [bad]})),
                                 f"unknown test ids: ['{bad}']")

    def test_wrong_types(self):
        for coverage in (None, [], "AC-1"):
            self.assert_rejected(self.with_coverage(coverage), "must be an object")
        for value in ("add-btn", None, [1], [{}], [["add-btn"]]):
            self.assert_rejected(self.with_coverage(self.coverage(**{"AC-1": value})),
                                 "must be a list of test id strings")


class TestExamples(ArchitectAgentTestBase):
    def test_example_files_pass(self):
        for architecture, requirements in (
            ("todo_architecture.json", load_fixture("requirements.json")),
            ("catalog_architecture.json", load_example("catalog_requirements.json")),
        ):
            with self.subTest(architecture):
                data = load_example(architecture)
                self.assertEqual(parse_response(json.dumps(data), requirements), data)

    def test_prompt_examples_pass(self):
        lines = load_prompt_template().splitlines()
        examples = [lines[i + 1] for i, line in enumerate(lines) if line.startswith("EXAMPLE OUTPUT")]
        self.assertEqual(len(examples), 2)
        for raw in examples:
            ids = json.loads(raw)["design"]["criteria_coverage"]
            requirements = {"acceptance_criteria": [{"id": i, "text": "x"} for i in ids]}
            parse_response(raw, requirements)


class TestLLMFailure(ArchitectAgentTestBase):
    def test_llm_exception_wrapped(self):
        llm = mock.Mock(side_effect=TimeoutError("request timed out"))
        with self.assertRaises(ArchitectAgentError) as ctx:
            ArchitectAgent(llm).run(self.requirements)
        self.assertIn("LLM call failed: request timed out", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TimeoutError)


class TestRetry(ArchitectAgentTestBase):
    def setUp(self):
        super().setUp()
        self.valid = json.dumps(self.architecture)
        self.invalid = json.dumps(dict(self.architecture, test_ids={}))

    def test_valid_answer_is_not_retried(self):
        llm = mock.Mock(return_value=self.valid)
        ArchitectAgent(llm).run(self.requirements)
        llm.assert_called_once()

    def test_retry_sends_the_error_and_succeeds(self):
        llm = mock.Mock(side_effect=[self.invalid, self.valid])
        self.assertEqual(ArchitectAgent(llm).run(self.requirements), self.architecture)
        self.assertEqual(llm.call_count, 2)
        first, second = (call.args[0] for call in llm.call_args_list)
        self.assertTrue(second.startswith(first))
        self.assertIn("test_ids must not be empty", second[len(first):])

    def test_second_failure_reports_both_errors(self):
        llm = mock.Mock(side_effect=[self.invalid, "not json", self.valid])
        with self.assertRaises(ArchitectAgentError) as ctx:
            ArchitectAgent(llm).run(self.requirements)
        self.assertEqual(llm.call_count, 2)
        self.assertIn("test_ids must not be empty", str(ctx.exception))
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_llm_errors_are_not_retried(self):
        for error in (TimeoutError("timed out"), LLMRequestError("HTTP 413"),
                      LLMRequestError("HTTP 429"), LLMTruncatedResponseError("cut off")):
            with self.subTest(error=error):
                llm = mock.Mock(side_effect=[error, self.valid])
                with self.assertRaises(ArchitectAgentError) as ctx:
                    ArchitectAgent(llm).run(self.requirements)
                llm.assert_called_once()
                self.assertIs(ctx.exception.__cause__, error)

    def test_llm_error_on_retry_is_raised(self):
        error = LLMRequestError("HTTP 429")
        llm = mock.Mock(side_effect=[self.invalid, error])
        with self.assertRaises(ArchitectAgentError) as ctx:
            ArchitectAgent(llm).run(self.requirements)
        self.assertEqual(llm.call_count, 2)
        self.assertIs(ctx.exception.__cause__, error)


class TestPrompt(ArchitectAgentTestBase):
    def setUp(self):
        super().setUp()
        self.prompt = build_prompt(self.requirements)

    def test_template_has_placeholder(self):
        self.assertIn("{{REQUIREMENTS}}", load_prompt_template())

    def test_contains_requirements(self):
        self.assertIn(self.requirements["id"], self.prompt)
        self.assertIn(self.requirements["description"], self.prompt)
        for criterion in self.requirements["acceptance_criteria"]:
            self.assertIn(criterion["text"], self.prompt)

    def test_contains_test_id_rules(self):
        self.assertIn("share ONE data-testid", self.prompt)
        self.assertIn("appears N times", self.prompt)

    def test_contains_required_test_ids_rule(self):
        self.assertIn("10. If REQUIREMENTS.required_test_ids is given", self.prompt)
        self.assertIn("use those values exactly, unchanged", self.prompt)

    def test_first_line_is_unchanged(self):
        self.assertEqual(load_prompt_template().splitlines()[0],
                         "You are the Software Architect in a multi-agent web-app builder.")

    def test_contains_purpose_and_depends_on_rules(self):
        for rule in ("every JavaScript file that creates elements or adds",
                     "names, by file name, the page or pages that load it",
                     "a shared data module that touches no page needs",
                     "Every navigation link test id appears in the list of at least one criterion",
                     "lists the test ids of the elements that must not be there",
                     "QA checks them with assert_hidden or assert_count 0"):
            with self.subTest(rule):
                self.assertIn(rule, self.prompt)

    def test_no_placeholders_left(self):
        self.assertNotRegex(self.prompt, r"\{\{[A-Z_]+\}\}")

    def test_contains_distinct_visible_text_rule(self):
        text = " ".join(self.prompt.split())
        self.assertIn("each of those elements shows its own distinct visible text", text)
        self.assertNotIn("a choice button, a tab", text)
        self.assertIn("is not a repeated element", text)
        self.assertIn("give each one its own test id", text)

    def test_contains_pick_by_visible_text_capability(self):
        text = " ".join(self.prompt.split())
        self.assertIn("share a test id by picking it by its visible text", text)

    def test_contains_on_demand_controls_rule(self):
        text = " ".join(self.prompt.split())
        self.assertIn("Tabs, modals and screens shown on demand", text)
        self.assertIn("also lists the test id of the control that shows it", text)
        self.assertIn("when the criterion closes or cancels it, the test id of that control too", text)

    def test_prompt_sent_to_llm(self):
        llm = mock.Mock(return_value=json.dumps(self.architecture))
        ArchitectAgent(llm).run(self.requirements)
        llm.assert_called_once_with(self.prompt)

    def test_marker_in_requirements_kept_literal(self):
        requirements = dict(self.requirements, description="Show {{REQUIREMENTS}} as text.")
        prompt = build_prompt(requirements, template="R: {{REQUIREMENTS}}")
        self.assertIn("Show {{REQUIREMENTS}} as text.", prompt)


if __name__ == "__main__":
    unittest.main()
