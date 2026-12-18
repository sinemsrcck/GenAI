import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from agents.manager import DEFAULT_PROMPT_PATH, ManagerAgent, ManagerAgentError, parse_response
from core import llm as shared_llm
from core.schemas import LLMCallable, SchemaValidationError, validate_output

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "manager"
TASKS = EXAMPLES.parents[1] / "evaluation" / "acceptance" / "tasks"


@pytest.fixture
def requirements():
    return {
        "id": "counter",
        "description": "Increment a browser counter.",
        "acceptance_criteria": [{"id": "AC-1", "text": "Click Increment at 0 and see 1."}],
    }


@pytest.mark.parametrize("app", ["todo", "tip_calculator", "word_counter"])
def test_generates_schema_valid_requirements_and_preserves_test_ids(app):
    example = json.loads((EXAMPLES / f"{app}.json").read_text(encoding="utf-8"))
    task = json.loads((TASKS / f"{app}.json").read_text(encoding="utf-8"))
    llm = Mock(return_value=json.dumps(example))

    result = ManagerAgent(llm).run(task["request"])

    assert result == validate_output("requirements", result) == example
    assert result["required_test_ids"] == list(task["test_ids"].values())
    llm.assert_called_once()
    assert json.dumps(task["request"], ensure_ascii=False) in llm.call_args.args[0]


@pytest.mark.parametrize("request_value", ["", " \t\n", None, 42, []])
def test_rejects_invalid_request_before_calling_llm(request_value):
    llm = Mock()
    with pytest.raises(ManagerAgentError, match="non-empty string"):
        ManagerAgent(llm).run(request_value)
    llm.assert_not_called()


@pytest.mark.parametrize("raw,message", [
    ("private model response", "valid JSON"),
    ('```json\n{}\n```', "valid JSON"),
    ('{"id":"first","id":"second"}', "duplicate key"),
    (None, "must be a string"),
])
def test_rejects_invalid_model_response(raw, message):
    llm = Mock(return_value=raw)
    with pytest.raises(ManagerAgentError, match=message):
        ManagerAgent(llm).run("Build a counter.")
    assert llm.call_count == 2


@pytest.mark.parametrize("overrides,message", [
    ({"id": None}, "requirements schema"),
    ({"description": 4}, "requirements schema"),
    ({"description": "   "}, "non-empty"),
    ({"acceptance_criteria": []}, "requirements schema"),
    ({"acceptance_criteria": [{"id": "AC-1", "text": " "}]}, "non-empty"),
    ({"acceptance_criteria": [{"id": "", "text": "See 1."}]}, "non-empty"),
    ({"required_test_ids": ["INVALID_ID"]}, "requirements schema"),
])
def test_rejects_wrong_fields(requirements, overrides, message):
    llm = Mock(return_value=json.dumps(requirements | overrides))
    with pytest.raises(ManagerAgentError, match=message):
        ManagerAgent(llm).run("Build a counter.")


def test_rejects_missing_field(requirements):
    del requirements["description"]
    with pytest.raises(ManagerAgentError, match="requirements schema"):
        ManagerAgent(Mock(return_value=json.dumps(requirements))).run("Build a counter.")


def test_rejects_duplicate_acceptance_criterion_ids(requirements):
    requirements["acceptance_criteria"].append({"id": "AC-1", "text": "See 2."})
    with pytest.raises(ManagerAgentError, match="ids must be unique"):
        ManagerAgent(Mock(return_value=json.dumps(requirements))).run("Build a counter.")


def test_hides_llm_failure_details_and_does_not_retry():
    llm = Mock(side_effect=RuntimeError("provider error with private key"))
    with pytest.raises(ManagerAgentError) as error:
        ManagerAgent(llm).run("Build a counter.")
    assert str(error.value) == "LLM call failed while generating requirements."
    llm.assert_called_once()


def test_supports_shared_callable_and_custom_template(requirements):
    def fake_llm(prompt: str) -> str:
        assert prompt == 'Analyze: "Build a counter with {{REQUEST}} in its title."'
        return json.dumps(requirements)

    llm: LLMCallable = fake_llm
    assert ManagerAgent(llm, "Analyze: {{REQUEST}}").run(
        "Build a counter with {{REQUEST}} in its title."
    ) == requirements


def test_default_uses_shared_llm(monkeypatch, requirements):
    fake = Mock(return_value=json.dumps(requirements))
    monkeypatch.setattr(shared_llm, "llm", fake)
    agent = ManagerAgent()
    fake.assert_not_called()

    assert agent.run("Build a counter.") == requirements
    fake.assert_called_once()


PROMPT = DEFAULT_PROMPT_PATH.read_text(encoding="utf-8")


def test_prompt_first_line_is_unchanged():
    assert PROMPT.splitlines()[0] == (
        "You are the Project Manager Agent in a team that builds web applications "
        "from natural-language requests."
    )


@pytest.mark.parametrize("rule", [
    "list for yourself every entity, data field, role, page or view",
    "user action, calculation and rule in the request. Do not output this list.",
    "never drop one silently",
    "each of these fields is entered and",
    "total stock can",
    "borrow button is disabled when stock is 0",
    "empty or whitespace-only input, duplicate records, zero and limit",
    "invalid numbers",
    "what each role can and cannot do",
    "is still there after the page",
    "checkable from the user interface",
    "do not\n  invent error messages or rejection rules",
    "features the user did not request",
    'uses "features": []',
    "2 to 4 features with ids F-1, F-2",
    "foundation (data model and main page)",
    "roles and navigation last",
    'exactly one feature. No\n  feature is empty',
    'short, user-facing "title"',
    "must remain true after all later features are added",
    "belong\n  to the first feature that needs them",
    "displayed wherever users browse the records",
    "never narrow a requested capability",
    '"manage" means add, edit and delete',
    "every form has at least one criterion for empty or invalid input",
    "an error message is visible and nothing is saved",
    "one definite, observable outcome",
    "several effects of that same outcome",
    "one behavior per criterion",
    "12 to 20 criteria",
    "edit forms as well as add forms",
    "keep it exactly and say so explicitly in a criterion",
    "Never turn a separate page into a\n  view switch or a tab",
    "write a separate\n  criterion for each option",
    "say what is counted",
    "use the same unit for all the numbers in one criterion",
    "does not offer the admin actions",
    "checkable as hidden or absent elements",
    "moves between the pages with their\n  links",
])
def test_prompt_contains_coverage_rules(rule):
    assert rule in PROMPT


def test_build_prompt_contains_visual_preferences_rule():
    from agents.manager import build_prompt

    prompt = build_prompt("Make a todo app in dark theme with blue buttons.")
    assert 'as one\n  sentence starting with "Visual preferences:"' in prompt
    assert "add none that the\n  user did not state" in prompt
    assert "Do not turn visual preferences into acceptance criteria" in prompt


def test_build_prompt_contains_required_fields_rule():
    from agents.manager import build_prompt

    prompt = build_prompt("Each task must have a title, course name and due date.")
    assert "one empty-input criterion for each required\n  text or date field" in prompt
    assert "(both the add form and the\n  edit form)" in prompt
    assert "A select with a fixed list of options that always has a value needs no empty-input" in prompt


def test_build_prompt_contains_fixed_data_number_format_and_field_split_rules():
    from agents.manager import build_prompt

    prompt = " ".join(build_prompt("Make a quiz with these questions.").split())
    assert 'as one passage starting with "Fixed data:"' in prompt
    assert "Never summarize it" in prompt
    assert "exactly as the page shows it" in prompt
    assert "unless the request asks for different formats" in prompt
    assert "one criterion per field" in prompt


def test_prompt_examples_are_valid_requirements():
    examples = [line for line in PROMPT.splitlines() if line.startswith('{"id"')]
    assert len(examples) == 2
    counter, library = (parse_response(raw) for raw in examples)
    assert counter["features"] == []
    assert [feature["id"] for feature in library["features"]] == ["F-1", "F-2", "F-3"]


def test_retry_sends_the_schema_error_and_succeeds(requirements):
    invalid = json.dumps(requirements | {"priority": "high"})
    llm = Mock(side_effect=[invalid, json.dumps(requirements)])

    assert ManagerAgent(llm).run("Build a counter.") == requirements

    assert llm.call_count == 2
    first, second = (call.args[0] for call in llm.call_args_list)
    assert second.startswith(first)
    assert "priority" in second[len(first):]


def test_retry_detail_is_truncated(requirements):
    invalid = json.dumps(requirements | {"x" * 5000: 1})
    llm = Mock(side_effect=[invalid, json.dumps(requirements)])
    ManagerAgent(llm).run("Build a counter.")
    first, second = (call.args[0] for call in llm.call_args_list)
    assert len(second) - len(first) < 1700


@pytest.fixture
def planned(requirements):
    requirements["acceptance_criteria"].append({"id": "AC-2", "text": "Click Reset and see 0."})
    return requirements | {"features": [
        {"id": "F-1", "title": "Count", "criteria": ["AC-1"]},
        {"id": "F-2", "title": "Reset", "criteria": ["AC-2"]},
    ]}


def test_features_are_accepted(planned):
    llm = Mock(return_value=json.dumps(planned))
    assert ManagerAgent(llm).run("Build a counter.") == planned
    llm.assert_called_once()


def _feature(criteria, feature_id="F-1"):
    return {"id": feature_id, "title": "Count", "criteria": criteria}


INVALID_FEATURES = [
    ([_feature(["AC-1"])], "without a feature"),
    ([_feature(["AC-1", "AC-2"]), _feature(["AC-2"], "F-2")], "already belongs"),
    ([_feature(["AC-1", "AC-2"], "F1")], "must match"),
    ([_feature(["AC-1", "AC-9"])], "unknown acceptance criterion"),
    ([_feature(["AC-1", "AC-2"]), _feature([], "F-2")], "features.1.criteria"),
    ("counter", "features"),
]


@pytest.mark.parametrize("features,reason", INVALID_FEATURES)
def test_invalid_features_are_retried_with_the_schema_error(planned, features, reason):
    llm = Mock(side_effect=[json.dumps(planned | {"features": features}), json.dumps(planned)])
    assert ManagerAgent(llm).run("Build a counter.") == planned
    first, second = (call.args[0] for call in llm.call_args_list)
    assert reason in second[len(first):]


def test_two_invalid_feature_plans_raise(planned):
    invalid = json.dumps(planned | {"features": [_feature(["AC-1"])]})
    llm = Mock(return_value=invalid)
    with pytest.raises(ManagerAgentError, match="still invalid after one retry"):
        ManagerAgent(llm).run("Build a counter.")
    assert llm.call_count == 2


def test_empty_features_is_accepted(requirements):
    llm = Mock(return_value=json.dumps(requirements | {"features": []}))
    assert ManagerAgent(llm).run("Build a counter.")["features"] == []
    llm.assert_called_once()


def test_two_invalid_answers_report_both_errors_without_model_content(requirements):
    llm = Mock(side_effect=[
        "private model response",
        json.dumps(requirements | {"private_key": 1}),
        json.dumps(requirements),
    ])
    with pytest.raises(ManagerAgentError) as error:
        ManagerAgent(llm).run("Build a counter.")
    assert llm.call_count == 2
    message = str(error.value)
    assert "not valid JSON" in message
    assert "requirements schema" in message
    assert "private" not in message
    assert isinstance(error.value.__context__.__context__, SchemaValidationError)


def test_llm_error_on_retry_is_not_retried_again():
    llm = Mock(side_effect=["not json", shared_llm.LLMRequestError("HTTP 429"), "unused"])
    with pytest.raises(ManagerAgentError) as error:
        ManagerAgent(llm).run("Build a counter.")
    assert str(error.value) == "LLM call failed while generating requirements."
    assert isinstance(error.value.__context__, shared_llm.LLMRequestError)
    assert llm.call_count == 2


@pytest.mark.parametrize("failure", [
    TimeoutError("timed out"),
    shared_llm.LLMRequestError("HTTP 413"),
    shared_llm.LLMTruncatedResponseError("cut off"),
])
def test_llm_errors_are_not_retried(failure):
    llm = Mock(side_effect=[failure, "unused"])
    with pytest.raises(ManagerAgentError, match="LLM call failed"):
        ManagerAgent(llm).run("Build a counter.")
    llm.assert_called_once()
