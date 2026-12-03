import copy
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.schemas import SchemaValidationError, validate_output  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"

def _schema_for(path: Path) -> str | None:
    stem = path.stem
    for name in ("requirements", "architecture", "test_cases", "test_report", "review_report"):
        if stem == name or stem.startswith(name + "_"):
            return name
    return None


def _fixture_params():
    return [
        pytest.param(path, id=path.relative_to(FIXTURES).as_posix())
        for path in sorted(FIXTURES.rglob("*.json"))
    ]


def _load(rel: str):
    return json.loads((FIXTURES / rel).read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", _fixture_params())
def test_fixture_matches_schema(path):
    name = _schema_for(path)
    assert name is not None, f"no schema mapped for fixture {path.name}"
    data = json.loads(path.read_text(encoding="utf-8"))
    result = validate_output(name, data)
    assert isinstance(result, dict)


def test_returns_plain_data():
    data = _load("developer/requirements.json")
    assert validate_output("requirements", data) == data


def test_missing_field():
    data = _load("developer/requirements.json")
    del data["description"]
    with pytest.raises(SchemaValidationError, match="description"):
        validate_output("requirements", data)


def test_empty_acceptance_criteria():
    data = _load("developer/requirements.json")
    data["acceptance_criteria"] = []
    with pytest.raises(SchemaValidationError, match="acceptance_criteria"):
        validate_output("requirements", data)


def test_bad_severity():
    data = _load("developer/review_report.json")
    data["issues"][0]["severity"] = "urgent"
    with pytest.raises(SchemaValidationError, match=r"issues\.0\.severity"):
        validate_output("review_report", data)


def test_duplicate_test_id_value():
    data = _load("developer/architecture.json")
    data["test_ids"]["delete_button"] = "add-btn"
    with pytest.raises(SchemaValidationError, match="add-btn"):
        validate_output("architecture", data)


@pytest.mark.parametrize("bad", ["", "Add_Btn", "add btn"])
def test_bad_test_id_value(bad):
    data = _load("developer/architecture.json")
    data["test_ids"]["add_button"] = bad
    with pytest.raises(SchemaValidationError, match="test_ids"):
        validate_output("architecture", data)


@pytest.mark.parametrize("bad", ["../secret.js", "src/../../x.js", "/etc/passwd", "C:\\x.js", "..\\x.js"])
def test_bad_file_path(bad):
    with pytest.raises(SchemaValidationError, match=r"0\.path"):
        validate_output("files", [{"path": bad, "content": ""}])


def test_good_files():
    files = [{"path": "index.html", "content": "<html></html>"}, {"path": "src/app.js", "content": ""}]
    assert validate_output("files", files) == files


def test_extra_unknown_field():
    data = _load("developer/test_report.json")
    data["cases"][0]["duration_ms"] = 12
    with pytest.raises(SchemaValidationError, match=r"cases\.0\.duration_ms"):
        validate_output("test_report", data)


def test_test_step_allows_extra_fields():
    data = _load("qa/test_cases.json")
    data["cases"] = [copy.deepcopy(data["cases"][0])]
    data["cases"][0]["steps"][0]["timeout_ms"] = 500
    out = validate_output("test_cases", data)
    assert out["cases"][0]["steps"][0]["timeout_ms"] == 500


def _one_step(step):
    return {"cases": [{"id": "TC-1", "criterion_id": "AC-1", "description": "d", "steps": [step]}]}


def test_reload_without_test_id():
    out = validate_output("test_cases", _one_step({"op": "reload"}))
    assert out["cases"][0]["steps"][0] == {"op": "reload"}


@pytest.mark.parametrize("step", [{"op": "click"}, {"op": "click", "test_id": "  "}])
def test_click_without_test_id(step):
    with pytest.raises(SchemaValidationError, match="test_id"):
        validate_output("test_cases", _one_step(step))


def test_assert_text_with_equals():
    step = {"op": "assert_text", "test_id": "todo-item", "equals": "Buy milk"}
    assert validate_output("test_cases", _one_step(step))["cases"][0]["steps"][0] == step


def test_assert_hidden():
    validate_output("test_cases", _one_step({"op": "assert_hidden", "test_id": "todo-item"}))


@pytest.mark.parametrize(
    "step",
    [
        {"op": "fill", "test_id": "todo-input"},
        {"op": "press", "test_id": "todo-input"},
        {"op": "assert_checked", "test_id": "todo-checkbox", "checked": 1},
        {"op": "assert_count", "test_id": "todo-item", "equals": True},
        {"op": "assert_count", "test_id": "todo-item", "equals": "1"},
        {"op": "assert_text", "test_id": "todo-item", "equals": 1},
        {"op": "teleport", "test_id": "todo-item"},
    ],
)
def test_bad_step(step):
    with pytest.raises(SchemaValidationError, match=r"steps\.0"):
        validate_output("test_cases", _one_step(step))


def test_final_result_negative_revisions():
    data = {"status": "success", "files": [], "reports": {}, "logs": [], "revisions": -1}
    with pytest.raises(SchemaValidationError, match="revisions"):
        validate_output("final_result", data)


def test_unknown_schema_name():
    with pytest.raises(SchemaValidationError, match="unknown schema"):
        validate_output("nope", {})
