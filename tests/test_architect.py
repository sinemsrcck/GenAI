import json
import unittest
from pathlib import Path
from unittest import mock

from agents.architect import (
    ArchitectAgent,
    ArchitectAgentError,
    build_prompt,
    load_prompt_template,
    parse_response,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "developer"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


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
            {"path": f"part{i}.js", "purpose": "x"} for i in range(6)]
        self.assert_rejected(self.with_files(files), "Too many files")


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


class TestLLMFailure(ArchitectAgentTestBase):
    def test_llm_exception_wrapped(self):
        llm = mock.Mock(side_effect=TimeoutError("request timed out"))
        with self.assertRaises(ArchitectAgentError) as ctx:
            ArchitectAgent(llm).run(self.requirements)
        self.assertIn("LLM call failed: request timed out", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TimeoutError)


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

    def test_no_placeholders_left(self):
        self.assertNotRegex(self.prompt, r"\{\{[A-Z_]+\}\}")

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
