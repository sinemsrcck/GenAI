import datetime
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents.qa import (
    ALLOWED_OPS,
    QAAgent,
    QAAgentError,
    build_prompt,
    load_prompt_template,
    parse_response,
    qa_error_category,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "qa"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def response(cases):
    return json.dumps({"cases": cases})


class QAAgentTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")
        self.valid_cases = load_fixture("test_cases.json")["cases"]

    def run_agent(self, raw):
        llm = mock.Mock(return_value=raw)
        return QAAgent(llm).run(self.requirements, self.architecture)

    def assert_rejected(self, raw, message_part):
        with self.assertRaises(QAAgentError) as ctx:
            self.run_agent(raw)
        self.assertIn(message_part, str(ctx.exception))


class TestSuccess(QAAgentTestBase):
    def test_returns_parsed_cases(self):
        llm = mock.Mock(return_value=response(self.valid_cases))
        cases = QAAgent(llm).run(self.requirements, self.architecture)
        self.assertEqual(cases, self.valid_cases)
        llm.assert_called_once()
        self.assertIsInstance(llm.call_args.args[0], str)

    def test_case_order_does_not_matter(self):
        cases = self.run_agent(response(list(reversed(self.valid_cases))))
        self.assertEqual({c["id"] for c in cases}, {c["id"] for c in self.valid_cases})

    def test_extra_case_for_same_criterion_allowed(self):
        extra = dict(self.valid_cases[0], id="TC-1b", description="Add via Enter key")
        extra["steps"] = [
            {"op": "fill", "test_id": "todo-input", "value": "Buy milk"},
            {"op": "press", "test_id": "todo-input", "key": "Enter"},
            {"op": "assert_count", "test_id": "todo-item", "equals": 1},
        ]
        cases = self.run_agent(response(self.valid_cases + [extra]))
        self.assertEqual(len(cases), len(self.valid_cases) + 1)

    def test_does_not_write_to_disk(self):
        import contextlib
        import io

        @contextlib.contextmanager
        def block_disk_writes():
            real_open = io.open

            def guarded_open(file, mode="r", *args, **kwargs):
                if any(flag in mode for flag in "wax+"):
                    raise AssertionError(f"File opened for writing: {file!r} (mode {mode!r})")
                return real_open(file, mode, *args, **kwargs)

            with mock.patch("io.open", guarded_open), mock.patch("builtins.open", guarded_open), \
                    mock.patch("pathlib.Path.write_text", side_effect=AssertionError("write attempted")), \
                    mock.patch("pathlib.Path.write_bytes", side_effect=AssertionError("write attempted")):
                yield

        with block_disk_writes():
            cases = self.run_agent(response(self.valid_cases))
        self.assertEqual(cases, self.valid_cases)


class TestPrompt(QAAgentTestBase):
    def setUp(self):
        super().setUp()
        self.prompt = build_prompt(self.requirements, self.architecture)

    def test_contains_requirements(self):
        self.assertIn(self.requirements["id"], self.prompt)
        for criterion in self.requirements["acceptance_criteria"]:
            self.assertIn(criterion["id"], self.prompt)
            self.assertIn(criterion["text"], self.prompt)

    def test_explains_step_level_has_text(self):
        text = " ".join(self.prompt.split())
        for part in ('also accepts an optional step-level "has_text"',
                     "whose whole rendered text, trimmed, is exactly",
                     "case-sensitive",
                     '"within" picks a *surrounding* container by text it *contains*',
                     '"has_text" picks among the elements *themselves* by their *exact* text',
                     "the step fails as ambiguous",
                     '"assert_count" counts only the elements with that exact text',
                     'use the step-level "has_text" instead'):
            self.assertIn(part, text)

    def test_contains_test_ids(self):
        for name, value in self.architecture["test_ids"].items():
            self.assertIn(f"- {name}: {value}", self.prompt)

    def test_no_placeholders_left(self):
        self.assertNotIn("{{", self.prompt)

    def test_prompt_warns_about_open_edit_forms(self):
        self.assertIn("replaces that row's normal display elements in the DOM", self.prompt)
        self.assertIn("use assert_value on the edit input itself", self.prompt)

    def test_prompt_tells_qa_to_use_criteria_coverage(self):
        self.assertIn("criteria_coverage", self.prompt)
        self.assertIn("rather than a different, similar-looking one named under another criterion", self.prompt)
        # Zehra's point: a missing/incomplete criteria_coverage entry must not box QA in.
        self.assertIn("criteria_coverage is a starting point, not an exhaustive list", self.prompt)

    def test_prompt_warns_cases_do_not_share_a_session(self):
        # Quizora's real finding: F-2's cases assumed F-1's registration/login was
        # still in effect and clicked straight to a dashboard-only button, timing
        # out every time - each case gets its own fresh, empty browser context.
        self.assertIn("fresh, empty browser session", self.prompt)
        self.assertIn("not even one from an earlier feature", self.prompt)
        self.assertIn("create that state yourself with this case's own steps first", self.prompt)

    def test_prompt_warns_about_derived_displays_elsewhere(self):
        # Quizora's other real finding: AC-6 requires the new display name to update
        # "across the profile and the welcome header", but QA's case only checked
        # assert_visible on the header, never its actual text.
        self.assertIn("summary-like display", self.prompt)
        self.assertIn("not assert_visible, which passes even if that display is still showing the old or wrong value", self.prompt)
        self.assertIn("needs this at every place it names, not only the one you directly edited", self.prompt)

    def test_prompt_warns_against_clicking_a_hidden_element(self):
        # Quizora's AC-8 finding: QA clicked a nav link that is correctly hidden for a
        # logged-out user instead of asserting its absence, so the case just timed out.
        self.assertIn('never "click", "fill", "check", "uncheck", "press" or any other action', self.prompt)
        self.assertIn("in neither case is it evidence of a bug", self.prompt)
        # Self-audit: the same failure mode happens for a disabled control, not just a
        # hidden one - Playwright's click()/fill() also times out waiting for it to
        # become actionable. assert_disabled must be named as the correct check for it.
        self.assertIn('"assert_disabled".', self.prompt)
        self.assertIn("Present but disabled", self.prompt)

    def test_prompt_sent_to_llm(self):
        llm = mock.Mock(return_value=response(self.valid_cases))
        QAAgent(llm).run(self.requirements, self.architecture)
        llm.assert_called_once_with(self.prompt)

    def test_custom_template(self):
        prompt = build_prompt(self.requirements, self.architecture, template="T: {{TEST_IDS}}")
        self.assertTrue(prompt.startswith("T: - task_input: todo-input"))

    def test_missing_acceptance_criteria_rejected(self):
        with self.assertRaises(QAAgentError):
            build_prompt({"id": "x"}, self.architecture)

    def test_missing_test_ids_rejected(self):
        # build_prompt itself does not require test_ids to be non-empty, only well-typed;
        # the stricter check lives in parse_response, exercised below via run().
        architecture = dict(self.architecture)
        architecture.pop("test_ids")
        prompt = build_prompt(self.requirements, architecture)
        self.assertIn("(none)", prompt)

        llm = mock.Mock(return_value=response(self.valid_cases))
        with self.assertRaises(QAAgentError) as ctx:
            QAAgent(llm).run(self.requirements, architecture)
        self.assertIn("architecture.test_ids must be a non-empty object", str(ctx.exception))


class TestInvalidJson(QAAgentTestBase):
    def test_not_json(self):
        self.assert_rejected("Here are your tests!", "not valid JSON")

    def test_markdown_fenced_json(self):
        self.assert_rejected("```json\n" + response(self.valid_cases) + "\n```", "not valid JSON")

    def test_empty_string(self):
        self.assert_rejected("", "not valid JSON")

    def test_non_string_response(self):
        self.assert_rejected(None, "must be a string")


class TestFieldValidation(QAAgentTestBase):
    def test_top_level_not_object(self):
        self.assert_rejected(json.dumps(self.valid_cases), "JSON object")

    def test_missing_cases_key(self):
        self.assert_rejected(json.dumps({"output": self.valid_cases}), "missing the 'cases' key")

    def test_cases_not_list(self):
        self.assert_rejected(json.dumps({"cases": {"TC-1": {}}}), "'cases' must be a non-empty list")

    def test_empty_cases_list(self):
        self.assert_rejected(response([]), "'cases' must be a non-empty list")

    def test_entry_not_object(self):
        self.assert_rejected(response(["TC-1"]), "cases[0] must be an object")

    def test_missing_id(self):
        case = {k: v for k, v in self.valid_cases[0].items() if k != "id"}
        self.assert_rejected(response([case] + self.valid_cases[1:]), "missing the 'id' field")

    def test_missing_criterion_id(self):
        case = {k: v for k, v in self.valid_cases[0].items() if k != "criterion_id"}
        self.assert_rejected(response([case] + self.valid_cases[1:]), "missing the 'criterion_id' field")

    def test_missing_description(self):
        case = {k: v for k, v in self.valid_cases[0].items() if k != "description"}
        self.assert_rejected(response([case] + self.valid_cases[1:]), "missing the 'description' field")

    def test_missing_steps(self):
        case = {k: v for k, v in self.valid_cases[0].items() if k != "steps"}
        self.assert_rejected(response([case] + self.valid_cases[1:]), "missing the 'steps' field")

    def test_empty_description(self):
        case = dict(self.valid_cases[0], description="  ")
        self.assert_rejected(response([case] + self.valid_cases[1:]), "description must be a non-empty string")

    def test_empty_steps_list(self):
        case = dict(self.valid_cases[0], steps=[])
        self.assert_rejected(response([case] + self.valid_cases[1:]), "must have a non-empty 'steps' list")


class TestCriterionCoverage(QAAgentTestBase):
    def test_unknown_criterion_rejected(self):
        case = dict(self.valid_cases[0], id="TC-X", criterion_id="AC-999")
        self.assert_rejected(response(self.valid_cases + [case]), "unknown criterion_id: 'AC-999'")

    def test_missing_coverage_rejected(self):
        self.assert_rejected(response(self.valid_cases[:-1]), "No test case covers acceptance criteria: AC-5")

    def test_duplicate_case_id_rejected(self):
        dup = dict(self.valid_cases[1], id=self.valid_cases[0]["id"])
        self.assert_rejected(response(self.valid_cases + [dup]), "Duplicate test case id: 'TC-1'")


class TestStepValidation(QAAgentTestBase):
    def replace_steps(self, steps):
        case = dict(self.valid_cases[0], steps=steps)
        return response([case] + self.valid_cases[1:])

    def test_step_not_object(self):
        self.assert_rejected(self.replace_steps(["click todo-input"]), "step[0] must be an object")

    def test_missing_op(self):
        self.assert_rejected(self.replace_steps([{"test_id": "todo-input"}]), "missing a string 'op' field")

    def test_unknown_op(self):
        self.assert_rejected(self.replace_steps([{"op": "double_click", "test_id": "todo-input"}]),
                              "unknown op: 'double_click'")

    def test_missing_test_id(self):
        self.assert_rejected(self.replace_steps([{"op": "click"}]), "missing a non-empty 'test_id'")

    def test_blank_test_id(self):
        self.assert_rejected(self.replace_steps([{"op": "click", "test_id": "  "}]),
                              "missing a non-empty 'test_id'")

    def test_unknown_test_id_rejected(self):
        self.assert_rejected(self.replace_steps([{"op": "click", "test_id": "submit-btn"}]),
                              "unknown test id: 'submit-btn'")

    def test_reload_does_not_require_test_id(self):
        cases = self.run_agent(self.replace_steps([
            {"op": "fill", "test_id": "todo-input", "value": "x"},
            {"op": "click", "test_id": "add-btn"},
            {"op": "reload"},
            {"op": "assert_count", "test_id": "todo-item", "equals": 1},
        ]))
        self.assertEqual(cases[0]["steps"][2], {"op": "reload"})

    def test_fill_missing_value(self):
        self.assert_rejected(self.replace_steps([{"op": "fill", "test_id": "todo-input"}]),
                              "missing the 'value' field")

    def test_fill_value_wrong_type(self):
        self.assert_rejected(self.replace_steps([{"op": "fill", "test_id": "todo-input", "value": 5}]),
                              "value must be of type str")

    def test_assert_count_equals_wrong_type(self):
        self.assert_rejected(
            self.replace_steps([{"op": "assert_count", "test_id": "todo-item", "equals": "1"}]),
            "equals must be of type int",
        )

    def test_assert_count_rejects_bool_as_int(self):
        self.assert_rejected(
            self.replace_steps([{"op": "assert_count", "test_id": "todo-item", "equals": True}]),
            "equals must be of type int",
        )

    def test_assert_checked_requires_bool(self):
        self.assert_rejected(
            self.replace_steps([{"op": "assert_checked", "test_id": "todo-checkbox", "checked": "yes"}]),
            "checked must be of type bool",
        )

    def test_press_requires_key(self):
        self.assert_rejected(self.replace_steps([{"op": "press", "test_id": "todo-input"}]),
                              "missing the 'key' field")

    EXTRA_FIELD_FOR_OP = {"fill": ("value", "x"), "select": ("value", "x"), "press": ("key", "Enter"),
                          "goto": ("path", "about.html"),
                          "assert_checked": ("checked", True), "assert_count": ("equals", 1),
                          "assert_text": ("equals", "x"), "assert_value": ("equals", "x"),
                          "assert_any_text": ("equals", "x"), "assert_no_text": ("equals", "x")}

    def test_goto_rejects_absolute_url(self):
        self.assert_rejected(self.replace_steps([{"op": "goto", "path": "https://evil.example/"}]),
                              "alternate data stream")

    def test_goto_rejects_protocol_relative_path(self):
        self.assert_rejected(self.replace_steps([{"op": "goto", "path": "//evil.example/"}]),
                              "must be relative")

    def test_goto_rejects_path_traversal(self):
        self.assert_rejected(self.replace_steps([{"op": "goto", "path": "../secret.html"}]),
                              "must not contain '..'")

    def test_goto_rejects_blank_path(self):
        self.assert_rejected(self.replace_steps([{"op": "goto", "path": "   "}]),
                              "ending with a space or dot")

    def test_goto_accepts_relative_path(self):
        cases = self.run_agent(self.replace_steps([{"op": "goto", "path": "pages/about.html"}]))
        self.assertEqual(cases[0]["steps"][0], {"op": "goto", "path": "pages/about.html"})

    def test_within_accepts_valid_container(self):
        step = {"op": "click", "test_id": "delete-btn",
                "within": {"test_id": "todo-item", "has_text": "Buy milk"}}
        cases = self.run_agent(self.replace_steps([step]))
        self.assertEqual(cases[0]["steps"][0], step)

    def test_within_rejects_non_object(self):
        self.assert_rejected(
            self.replace_steps([{"op": "click", "test_id": "delete-btn", "within": "todo-item"}]),
            "within must be an object",
        )

    def test_within_rejects_missing_test_id(self):
        self.assert_rejected(
            self.replace_steps([{"op": "click", "test_id": "delete-btn",
                                  "within": {"has_text": "Buy milk"}}]),
            "within.test_id must be a non-empty string",
        )

    def test_within_rejects_blank_has_text(self):
        self.assert_rejected(
            self.replace_steps([{"op": "click", "test_id": "delete-btn",
                                  "within": {"test_id": "todo-item", "has_text": "  "}}]),
            "within.has_text must be a non-empty string",
        )

    def test_within_rejects_unknown_container_test_id(self):
        self.assert_rejected(
            self.replace_steps([{"op": "click", "test_id": "delete-btn",
                                  "within": {"test_id": "not-a-real-id", "has_text": "x"}}]),
            "within uses an unknown test id: 'not-a-real-id'",
        )

    def test_within_rejects_self_scoping(self):
        # Real bug from a paid-API run: QA scoped "member-book-item" within a container
        # of test_id "member-book-item" itself. container.locator(selector) only
        # searches descendants, never the container element, so this can never match
        # anything and the case times out waiting for an element that cannot exist.
        self.assert_rejected(
            self.replace_steps([{"op": "assert_visible", "test_id": "todo-item",
                                  "within": {"test_id": "todo-item", "has_text": "Buy milk"}}]),
            "within.test_id must not be the same as the step's own test_id ('todo-item')",
        )

    def test_within_not_allowed_on_reload_or_goto(self):
        # Neither op targets a single element, so "within" (silently) has nothing to
        # scope - it is only validated (and used) for ops that take a "test_id".
        cases = self.run_agent(self.replace_steps([{"op": "reload", "within": {"test_id": "x", "has_text": "y"}}]))
        self.assertEqual(cases[0]["steps"][0]["op"], "reload")

    def test_has_text_accepted_on_its_own_and_with_within(self):
        for step in ({"op": "click", "test_id": "todo-item", "has_text": "Buy milk"},
                     {"op": "assert_count", "test_id": "todo-item", "has_text": "Buy milk", "equals": 2},
                     {"op": "click", "test_id": "delete-btn", "has_text": "Delete",
                      "within": {"test_id": "todo-item", "has_text": "Buy milk"}}):
            with self.subTest(step=step):
                cases = self.run_agent(self.replace_steps([step]))
                self.assertEqual(cases[0]["steps"][0], step)

    def test_has_text_none_is_the_same_as_leaving_it_out(self):
        step = {"op": "click", "test_id": "todo-item", "has_text": None}
        cases = self.run_agent(self.replace_steps([step]))
        self.assertEqual(cases[0]["steps"][0], step)

    def test_has_text_rejects_invalid_values(self):
        for value in ("", "   ", "\t\n", 5, True, ["Buy milk"], {"text": "Buy milk"}):
            with self.subTest(value=value):
                self.assert_rejected(
                    self.replace_steps([{"op": "click", "test_id": "todo-item", "has_text": value}]),
                    "step[0].has_text must be a non-empty string",
                )

    def test_has_text_rejects_invalid_utf8(self):
        self.assert_rejected(
            self.replace_steps([{"op": "click", "test_id": "todo-item", "has_text": "bad \ud800"}]),
            "step[0].has_text is not valid UTF-8 text",
        )

    def test_has_text_not_allowed_on_reload_or_goto(self):
        for step in ({"op": "reload", "has_text": "x"}, {"op": "goto", "path": "index.html", "has_text": "x"}):
            with self.subTest(op=step["op"]):
                self.assert_rejected(self.replace_steps([step]), f"({step['op']}) does not take 'has_text'")

    def test_self_scoping_error_points_to_has_text(self):
        self.assert_rejected(
            self.replace_steps([{"op": "click", "test_id": "todo-item",
                                  "within": {"test_id": "todo-item", "has_text": "Buy milk"}}]),
            "use the step's \"has_text\" instead",
        )

    def test_all_ops_with_minimal_valid_step_accepted(self):
        for op in ALLOWED_OPS:
            with self.subTest(op=op):
                step = {"op": op}
                if op != "reload":
                    step["test_id"] = "todo-checkbox" if "check" in op else "todo-input"
                if op in self.EXTRA_FIELD_FOR_OP:
                    field, value = self.EXTRA_FIELD_FOR_OP[op]
                    step[field] = value
                case = dict(self.valid_cases[0], steps=[step])
                self.run_agent(response([case] + self.valid_cases[1:]))


class TestLLMFailure(QAAgentTestBase):
    def test_llm_exception_wrapped(self):
        llm = mock.Mock(side_effect=TimeoutError("request timed out"))
        with self.assertRaises(QAAgentError) as ctx:
            QAAgent(llm).run(self.requirements, self.architecture)
        self.assertIn("LLM call failed: request timed out", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TimeoutError)


class TestRetry(QAAgentTestBase):
    """Zehra's case 3: one retry on an invalid answer, same policy as Manager/Architect."""

    def test_invalid_then_valid_succeeds_on_retry(self):
        llm = mock.Mock(side_effect=["not json", response(self.valid_cases)])
        cases = QAAgent(llm).run(self.requirements, self.architecture)
        self.assertEqual(cases, self.valid_cases)
        self.assertEqual(llm.call_count, 2)
        first_prompt, second_prompt = (c.args[0] for c in llm.call_args_list)
        self.assertTrue(second_prompt.startswith(first_prompt))
        self.assertIn("YOUR PREVIOUS ANSWER WAS REJECTED", second_prompt[len(first_prompt):])
        self.assertIn("not valid JSON", second_prompt[len(first_prompt):])

    def test_two_invalid_answers_raise_after_second_attempt(self):
        llm = mock.Mock(side_effect=["not json", "still not json"])
        with self.assertRaises(QAAgentError) as ctx:
            QAAgent(llm).run(self.requirements, self.architecture)
        self.assertEqual(llm.call_count, 2)
        message = str(ctx.exception)
        self.assertIn("still invalid after one retry", message)
        self.assertEqual(message.count("not valid JSON"), 2)

    def test_llm_call_failure_on_retry_is_not_retried_again(self):
        llm = mock.Mock(side_effect=["not json", TimeoutError("timed out")])
        with self.assertRaises(QAAgentError) as ctx:
            QAAgent(llm).run(self.requirements, self.architecture)
        self.assertEqual(llm.call_count, 2)
        self.assertIn("LLM call failed: timed out", str(ctx.exception))


class TestParseResponseDirect(QAAgentTestBase):
    def test_parse_response_valid(self):
        self.assertEqual(
            parse_response(response(self.valid_cases), self.requirements, self.architecture),
            self.valid_cases,
        )


class TestErrorWrapping(QAAgentTestBase):
    def test_non_serializable_requirements(self):
        requirements = dict(self.requirements, created=datetime.date(2026, 12, 1))
        with self.assertRaises(QAAgentError) as ctx:
            build_prompt(requirements, self.architecture)
        self.assertIn("requirements cannot be serialized to JSON", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TypeError)

    def test_deeply_nested_response(self):
        # The mock LLM returns the same bad response on the retry too, so both
        # attempts fail the same way; the final error names both (like Manager's and
        # Architect's "still invalid after one retry") and uses "from None", so the
        # immediate __cause__ is gone - __context__ still chains back to the real cause.
        with self.assertRaises(QAAgentError) as ctx:
            self.run_agent("[" * 100000 + "]" * 100000)
        self.assertEqual(str(ctx.exception).count("nested too deeply"), 2)
        self.assertIsInstance(ctx.exception.__context__.__cause__, RecursionError)

    def test_missing_template_file(self):
        with self.assertRaises(QAAgentError) as ctx:
            load_prompt_template(FIXTURES / "does_not_exist.txt")
        self.assertIn("Cannot read prompt template", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, FileNotFoundError)

    def test_template_not_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.txt"
            bad.write_bytes(b"\xff\xfe\xfa")
            with self.assertRaises(QAAgentError) as ctx:
                load_prompt_template(bad)
        self.assertIsInstance(ctx.exception.__cause__, UnicodeDecodeError)


class TestQAErrorCategory(QAAgentTestBase):
    """Safe sub-categories for QAAgentError (Sinem's Athena Library finding: the
    orchestrator folds every non-schema QA failure into one generic "stage_failure"
    message, so a real run's exact cause cannot be told apart from the logs)."""

    def category_for(self, raw):
        with self.assertRaises(QAAgentError) as ctx:
            self.run_agent(raw)
        return qa_error_category(ctx.exception)

    def test_invalid_json(self):
        self.assertEqual(self.category_for("not json")[0], "invalid_json")
        self.assertEqual(self.category_for('{"cases": [{"id": "A"}]}' * 2)[0], "invalid_json")  # dup top-level

    def test_unknown_test_id(self):
        case = dict(self.valid_cases[0])
        case["steps"] = [{"op": "assert_visible", "test_id": "not-a-real-id"}]
        self.assertEqual(self.category_for(response([case]))[0], "unknown_test_id")

    def test_unknown_criterion_id(self):
        case = dict(self.valid_cases[0], criterion_id="AC-999")
        self.assertEqual(self.category_for(response([case]))[0], "unknown_criterion_id")

    def test_missing_criterion_coverage(self):
        # Only ever reached if every case is otherwise valid but one criterion id is
        # never used - built from the fixture minus whichever case covers the last one.
        covered = {c["criterion_id"] for c in self.valid_cases[:-1]}
        all_ids = {c["id"] for c in self.requirements["acceptance_criteria"]}
        if covered >= all_ids:
            self.skipTest("fixture's first N-1 cases already cover every criterion")
        self.assertEqual(self.category_for(response(self.valid_cases[:-1]))[0], "missing_criterion_coverage")

    def test_self_scoped_within(self):
        case = dict(self.valid_cases[0])
        tid = self.valid_cases[0]["steps"][0]["test_id"]
        case["steps"] = [{"op": "click", "test_id": tid, "within": {"test_id": tid, "has_text": "x"}}]
        self.assertEqual(self.category_for(response([case]))[0], "self_scoped_within")

    def test_invalid_step_fallback(self):
        case = dict(self.valid_cases[0])
        case["steps"] = [{"op": "not-a-real-op"}]
        self.assertEqual(self.category_for(response([case]))[0], "invalid_step")

    def test_invalid_shape_fallback(self):
        self.assertEqual(self.category_for(json.dumps({"cases": []}))[0], "invalid_shape")

    def test_unknown_message_still_gets_a_safe_bucket(self):
        # Simulates a future validation message this table does not know about yet.
        category, detail = qa_error_category(QAAgentError("a brand new kind of problem"))
        self.assertEqual(category, "qa_validation")
        self.assertTrue(detail)

    def test_detail_never_echoes_the_raw_message(self):
        # The point of a fixed detail sentence: no model-authored id or text leaks through.
        category, detail = self.category_for(response([dict(self.valid_cases[0], criterion_id="AC-999")]))
        self.assertNotIn("AC-999", detail)


class TestDuplicateJsonKeys(QAAgentTestBase):
    def test_duplicate_top_level_key(self):
        raw = response(self.valid_cases)[:-1] + ', "cases": []}'
        self.assert_rejected(raw, "duplicate key: 'cases'")

    def test_duplicate_key_in_case_entry(self):
        raw = response(self.valid_cases).replace('"id": "TC-1"', '"id": "TC-1", "id": "TC-2"', 1)
        self.assert_rejected(raw, "duplicate key: 'id'")


class TestMultiPageGoto(unittest.TestCase):
    """architecture.pages: a test_id listed only under another page's test_ids
    requires a "goto" to that page first (see docs/contracts.md)."""

    def setUp(self):
        self.requirements = {
            "id": "REQ-1", "description": "d",
            "acceptance_criteria": [{"id": "AC-1", "text": "t"}],
        }
        self.architecture = {
            "test_ids": {
                "search": "search-input", "add_book": "add-book-btn", "logo": "site-logo",
            },
            "pages": [
                {"path": "index.html", "title": "Catalog", "test_ids": ["search-input", "site-logo"]},
                {"path": "admin.html", "title": "Admin", "test_ids": ["add-book-btn", "site-logo"]},
            ],
        }

    def case(self, steps):
        return {"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": steps}

    def parse(self, steps):
        raw = json.dumps({"cases": [self.case(steps)]})
        return parse_response(raw, self.requirements, self.architecture)

    def test_entry_page_test_id_needs_no_goto(self):
        cases = self.parse([{"op": "click", "test_id": "search-input"}])
        self.assertEqual(cases[0]["steps"], [{"op": "click", "test_id": "search-input"}])

    def test_other_page_test_id_without_goto_is_rejected(self):
        with self.assertRaises(QAAgentError) as ctx:
            self.parse([{"op": "click", "test_id": "add-book-btn"}])
        message = str(ctx.exception)
        self.assertIn("add-book-btn", message)
        self.assertIn("admin.html", message)
        self.assertIn("goto", message)

    def test_goto_then_other_page_test_id_is_accepted(self):
        cases = self.parse([
            {"op": "goto", "path": "admin.html"},
            {"op": "click", "test_id": "add-book-btn"},
        ])
        self.assertEqual(len(cases[0]["steps"]), 2)

    def test_goto_back_to_entry_page_is_tracked_too(self):
        with self.assertRaises(QAAgentError) as ctx:
            self.parse([
                {"op": "goto", "path": "admin.html"},
                {"op": "click", "test_id": "add-book-btn"},
                {"op": "goto", "path": "index.html"},
                {"op": "click", "test_id": "add-book-btn"},
            ])
        self.assertIn("index.html", str(ctx.exception))

    def test_reload_does_not_change_current_page(self):
        with self.assertRaises(QAAgentError) as ctx:
            self.parse([
                {"op": "goto", "path": "admin.html"},
                {"op": "reload"},
                {"op": "click", "test_id": "add-book-btn"},
                {"op": "goto", "path": "index.html"},
                {"op": "click", "test_id": "add-book-btn"},
            ])
        self.assertIn("index.html", str(ctx.exception))

    def test_id_on_every_page_needs_no_goto(self):
        cases = self.parse([
            {"op": "click", "test_id": "site-logo"},
            {"op": "goto", "path": "admin.html"},
            {"op": "click", "test_id": "site-logo"},
        ])
        self.assertEqual(len(cases[0]["steps"]), 3)

    def test_click_may_navigate_so_the_next_step_is_not_page_checked(self):
        # Zehra's case 1: a click can follow a real <a href> link to another page,
        # which this module cannot know from the step alone - so after any click the
        # page is uncertain, and a test_id restricted to a different page is accepted
        # without an explicit "goto".
        cases = self.parse([
            {"op": "click", "test_id": "search-input"},
            {"op": "click", "test_id": "add-book-btn"},
        ])
        self.assertEqual(len(cases[0]["steps"]), 2)

    def test_assert_hidden_for_other_page_id_never_needs_goto(self):
        # Zehra's case 2: confirming an admin-only element is absent from the member
        # page is exactly what assert_hidden / assert_count 0 are for.
        cases = self.parse([{"op": "assert_hidden", "test_id": "add-book-btn"}])
        self.assertEqual(cases[0]["steps"], [{"op": "assert_hidden", "test_id": "add-book-btn"}])

    def test_assert_count_zero_for_other_page_id_never_needs_goto(self):
        cases = self.parse([{"op": "assert_count", "test_id": "add-book-btn", "equals": 0}])
        self.assertEqual(len(cases[0]["steps"]), 1)

    def test_assert_count_nonzero_for_other_page_id_still_needs_goto(self):
        # The absence exemption is specifically for "equals": 0 - asserting a positive
        # count of an id restricted to a page you are not on is still a real mismatch.
        with self.assertRaises(QAAgentError) as ctx:
            self.parse([{"op": "assert_count", "test_id": "add-book-btn", "equals": 2}])
        self.assertIn("add-book-btn", str(ctx.exception))

    def test_assert_no_text_for_other_page_id_never_needs_goto(self):
        # Same reasoning as assert_hidden: proving specific content is absent from the
        # current page is valid regardless of which page the id is otherwise scoped to.
        cases = self.parse([{"op": "assert_no_text", "test_id": "add-book-btn", "equals": "Add"}])
        self.assertEqual(len(cases[0]["steps"]), 1)

    def test_assert_any_text_for_other_page_id_still_needs_goto(self):
        # assert_any_text asserts presence, so it is not exempt like assert_no_text.
        with self.assertRaises(QAAgentError) as ctx:
            self.parse([{"op": "assert_any_text", "test_id": "add-book-btn", "equals": "Add"}])
        self.assertIn("add-book-btn", str(ctx.exception))

    def test_within_scoped_to_other_page_container_still_needs_goto(self):
        # The container in "within" is always a presence reference, so it gets the
        # same page check as any other test_id use - never exempt.
        with self.assertRaises(QAAgentError) as ctx:
            self.parse([{
                "op": "click", "test_id": "add-book-btn",
                "within": {"test_id": "add-book-btn", "has_text": "x"},
            }])
        self.assertIn("add-book-btn", str(ctx.exception))

    def test_no_pages_field_keeps_old_behavior(self):
        architecture = dict(self.architecture, pages=[])
        raw = json.dumps({"cases": [self.case([{"op": "click", "test_id": "add-book-btn"}])]})
        cases = parse_response(raw, self.requirements, architecture)
        self.assertEqual(len(cases[0]["steps"]), 1)


class TestPagesPrompt(unittest.TestCase):
    def test_pages_section_lists_paths_titles_and_test_ids(self):
        architecture = {
            "test_ids": {"search": "search-input"},
            "pages": [{"path": "index.html", "title": "Catalog", "test_ids": ["search-input"]}],
        }
        requirements = {"id": "r", "description": "d", "acceptance_criteria": [{"id": "AC-1", "text": "t"}]}
        prompt = build_prompt(requirements, architecture)
        self.assertIn("- index.html (Catalog): search-input", prompt)

    def test_no_pages_field_shows_single_page_note(self):
        architecture = {"test_ids": {"search": "search-input"}}
        requirements = {"id": "r", "description": "d", "acceptance_criteria": [{"id": "AC-1", "text": "t"}]}
        prompt = build_prompt(requirements, architecture)
        self.assertIn("(single page app, no \"goto\" needed)", prompt)


class TestUtf8Validation(QAAgentTestBase):
    def test_lone_surrogate_description(self):
        case = dict(self.valid_cases[0], description="broken \ud800 text")
        self.assert_rejected(response([case] + self.valid_cases[1:]), "description is not valid UTF-8")

    def test_non_ascii_value_accepted(self):
        case = dict(self.valid_cases[0], steps=[
            {"op": "fill", "test_id": "todo-input", "value": "Görev al ✓"},
            {"op": "click", "test_id": "add-btn"},
            {"op": "assert_count", "test_id": "todo-item", "equals": 1},
        ])
        cases = self.run_agent(response([case] + self.valid_cases[1:]))
        self.assertEqual(cases[0]["steps"][0]["value"], "Görev al ✓")


if __name__ == "__main__":
    unittest.main()
