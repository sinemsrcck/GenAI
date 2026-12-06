import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from agents.manager import ManagerAgent, ManagerAgentError
from core import llm as shared_llm
from core.schemas import LLMCallable, validate_output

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
    llm.assert_called_once()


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
