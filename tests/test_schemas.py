from __future__ import annotations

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


_UNSAFE_PATHS = [
    "CON.js", "con.css", "LPT1.js", "app.js:x", "C:app.js", "app.js.", "app .js ",
    "a\\..\\b.js", "app\x00.js",
]


@pytest.mark.parametrize("bad", _UNSAFE_PATHS)
def test_unsafe_generated_file_path(bad):
    with pytest.raises(SchemaValidationError, match=r"0\.path"):
        validate_output("files", [{"path": bad, "content": ""}])


@pytest.mark.parametrize("bad", _UNSAFE_PATHS)
def test_unsafe_planned_file_path(bad):
    data = _load("developer/architecture.json")
    data["files"][0]["path"] = bad
    with pytest.raises(SchemaValidationError, match=r"files\.0\.path"):
        validate_output("architecture", data)


def test_nested_path_is_valid():
    assert validate_output("files", [{"path": "css/style.css", "content": ""}])[0]["path"] == "css/style.css"
    data = _load("developer/architecture.json")
    data["files"][0]["path"] = "css/style.css"
    assert validate_output("architecture", data)["files"][0]["path"] == "css/style.css"


def test_required_test_ids_valid():
    data = _load("developer/requirements.json")
    data["required_test_ids"] = ["bill-input", "calc-btn"]
    assert validate_output("requirements", data)["required_test_ids"] == ["bill-input", "calc-btn"]


@pytest.mark.parametrize("bad", [["Bill_Input"], ["bill input"], [""], ["calc-btn", "calc-btn"]])
def test_required_test_ids_invalid(bad):
    data = _load("developer/requirements.json")
    data["required_test_ids"] = bad
    with pytest.raises(SchemaValidationError, match="required_test_ids"):
        validate_output("requirements", data)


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


@pytest.mark.parametrize(
    "step",
    [
        {"op": "click", "test_id": "todo-item", "has_text": "Buy milk"},
        {"op": "assert_count", "test_id": "todo-item", "has_text": "Buy milk", "equals": 2},
        {"op": "click", "test_id": "delete-btn", "has_text": "Delete",
         "within": {"test_id": "todo-item", "has_text": "Buy milk"}},
        {"op": "click", "test_id": "todo-item", "has_text": None},
    ],
)
def test_step_has_text_valid(step):
    assert validate_output("test_cases", _one_step(step))["cases"][0]["steps"][0] == step


def test_step_without_has_text_stays_without_it():
    step = {"op": "click", "test_id": "todo-item"}
    assert validate_output("test_cases", _one_step(step))["cases"][0]["steps"][0] == step


def test_within_same_test_id_as_step_rejected():
    # Schema-level mirror of agents/qa.py's own check: this used to be enforced only
    # by QAAgent's own validation, with no second line of defense if that check were
    # ever bypassed or regressed (the exact bug that once burned both revision
    # attempts on a real run before anyone noticed).
    step = {"op": "click", "test_id": "todo-item", "within": {"test_id": "todo-item", "has_text": "Buy milk"}}
    with pytest.raises(SchemaValidationError, match=r"within\.test_id.*must not be the same"):
        validate_output("test_cases", _one_step(step))


def test_within_different_test_id_still_valid():
    step = {"op": "click", "test_id": "delete-btn", "within": {"test_id": "todo-item", "has_text": "Buy milk"}}
    assert validate_output("test_cases", _one_step(step))["cases"][0]["steps"][0] == step


@pytest.mark.parametrize(
    "step, message",
    [
        ({"op": "click", "test_id": "todo-item", "has_text": ""}, "non-empty string"),
        ({"op": "click", "test_id": "todo-item", "has_text": "  \n"}, "non-empty string"),
        ({"op": "click", "test_id": "todo-item", "has_text": 5}, "non-empty string"),
        ({"op": "click", "test_id": "todo-item", "has_text": ["x"]}, "non-empty string"),
        ({"op": "click", "test_id": "todo-item", "has_text": "bad \ud800"}, "not valid UTF-8"),
        ({"op": "reload", "has_text": "x"}, "does not take 'has_text'"),
        ({"op": "goto", "path": "index.html", "has_text": "x"}, "does not take 'has_text'"),
    ],
)
def test_step_has_text_invalid(step, message):
    with pytest.raises(SchemaValidationError, match=message):
        validate_output("test_cases", _one_step(step))


def test_final_result_negative_revisions():
    data = {"status": "success", "files": [], "reports": {}, "logs": [], "revisions": -1}
    with pytest.raises(SchemaValidationError, match="revisions"):
        validate_output("final_result", data)


def test_unknown_schema_name():
    with pytest.raises(SchemaValidationError, match="unknown schema"):
        validate_output("nope", {})


# --- Features, depends_on, pages, error paths --------------------------------

def _requirements_with_features(features):
    data = _load("developer/requirements.json")
    data["acceptance_criteria"] = [{"id": "AC-1", "text": "a"}, {"id": "AC-2", "text": "b"}]
    data["features"] = features
    return data


def _feature(fid="F-1", title="Add items", criteria=("AC-1", "AC-2")):
    return {"id": fid, "title": title, "criteria": list(criteria)}


def _multipage_architecture():
    data = _load("developer/architecture.json")
    data["files"] = [
        {"path": "index.html", "purpose": "home", "depends_on": ["js/app.js"]},
        {"path": "about.html", "purpose": "about"},
        {"path": "js/app.js", "purpose": "logic"},
    ]
    data["test_ids"] = {"menu": "menu", "add_button": "add-btn"}
    data["pages"] = [
        {"path": "index.html", "title": "Home", "test_ids": ["menu", "add-btn"]},
        {"path": "about.html", "title": "About", "test_ids": ["menu"]},
    ]
    return data


@pytest.mark.parametrize(
    "rel,name",
    [
        ("developer/requirements.json", "requirements"),
        ("developer/architecture.json", "architecture"),
        ("developer/test_report.json", "test_report"),
        ("developer/review_report.json", "review_report"),
    ],
)
def test_old_format_is_returned_unchanged(rel, name):
    data = _load(rel)
    assert validate_output(name, data) == data


def test_features_valid_and_order_kept():
    data = _requirements_with_features(
        [_feature("F-2", criteria=["AC-2"]), _feature("F-1", criteria=["AC-1"])]
    )
    assert validate_output("requirements", data) == data


def test_empty_features_is_valid():
    data = _requirements_with_features([])
    assert validate_output("requirements", data) == data


def test_duplicate_criterion_id_rejected_only_with_features():
    data = _requirements_with_features([])
    data["acceptance_criteria"][1]["id"] = "AC-1"
    assert validate_output("requirements", data) == data
    data["features"] = [_feature(criteria=["AC-1"])]
    with pytest.raises(SchemaValidationError, match="'AC-1' is listed twice"):
        validate_output("requirements", data)


@pytest.mark.parametrize(
    "features,message",
    [
        ([_feature("F1")], r"features\.0\.id.*must match"),
        ([_feature("F-1a")], r"features\.0\.id.*must match"),
        ([_feature("F-1\n")], r"features\.0\.id.*must match"),
        ([_feature(title="  ")], r"features\.0\.title"),
        ([_feature(criteria=[])], r"features\.0\.criteria"),
        ([_feature(criteria=["AC-1"]), _feature(criteria=["AC-2"])], "'F-1' is used twice"),
        ([_feature(criteria=["AC-1", "AC-2", "AC-9"])], "unknown acceptance criterion 'AC-9'"),
        ([_feature(), _feature("F-2", criteria=["AC-1"])], "'AC-1' already belongs"),
        ([_feature(criteria=["AC-1", "AC-1", "AC-2"])], "'AC-1' already belongs"),
        ([_feature(criteria=["AC-1"])], r"without a feature: \['AC-2'\]"),
    ],
)
def test_features_invalid(features, message):
    with pytest.raises(SchemaValidationError, match=message):
        validate_output("requirements", _requirements_with_features(features))


def test_depends_on_and_pages_valid():
    data = _multipage_architecture()
    assert validate_output("architecture", data) == data


@pytest.mark.parametrize(
    "deps,message",
    [
        (["missing.js"], "'missing.js' is not a planned file"),
        (["./js/app.js"], "is not a planned file"),
        (["index.html"], "refers to the file itself"),
        (["../app.js"], r"files\.0\.depends_on.*must not contain"),
    ],
)
def test_depends_on_invalid(deps, message):
    data = _multipage_architecture()
    data["files"][0]["depends_on"] = deps
    with pytest.raises(SchemaValidationError, match=message):
        validate_output("architecture", data)


@pytest.mark.parametrize(
    "change,message",
    [
        ({"path": "js/app.js"}, r"must end with \.html"),
        ({"path": "contact.html"}, "'contact.html' is not a planned file"),
        ({"path": "index.html"}, "'index.html' is listed twice"),
        ({"path": "../about.html"}, r"pages\.1\.path.*must not contain"),
        ({"test_ids": ["nope"]}, "'nope' is not in architecture.test_ids"),
        # test_ids holds data-testid values, not element names
        ({"test_ids": ["add_button"]}, "'add_button' is not in architecture.test_ids"),
    ],
)
def test_pages_invalid(change, message):
    data = _multipage_architecture()
    data["pages"][1].update(change)
    with pytest.raises(SchemaValidationError, match=message):
        validate_output("architecture", data)


def test_page_without_test_ids():
    data = _multipage_architecture()
    del data["pages"][1]["test_ids"]
    assert validate_output("architecture", data) == data


def _report_with_paths(name, key, paths):
    data = _load(f"developer/{name}.json")
    data[key][0]["paths"] = paths
    return data


_REPORTS_WITH_PATHS = [("test_report", "errors"), ("review_report", "issues")]


@pytest.mark.parametrize("name,key", _REPORTS_WITH_PATHS)
def test_report_paths_valid(name, key):
    data = _report_with_paths(name, key, ["index.html", "js/app.js"])
    assert validate_output(name, data) == data


@pytest.mark.parametrize("name,key", _REPORTS_WITH_PATHS)
@pytest.mark.parametrize("bad", ["../app.js", "/etc/passwd", "con.js", ""])
def test_report_paths_invalid(name, key, bad):
    with pytest.raises(SchemaValidationError, match=rf"{key}\.0\.paths"):
        validate_output(name, _report_with_paths(name, key, [bad]))


def test_error_steps_and_failed_step_optional():
    # Old reports (Sinem's fixture predates these fields) still validate: exclude_unset
    # means they are simply absent, not forced to [] / null, same as criterion_id etc.
    data = _load("developer/test_report.json")
    result = validate_output("test_report", data)
    assert "steps" not in result["errors"][0]
    assert "failed_step" not in result["errors"][0]


def test_error_steps_and_failed_step_valid():
    data = _load("developer/test_report.json")
    data["errors"][0]["steps"] = [{"op": "click", "test_id": "add-btn"}]
    data["errors"][0]["failed_step"] = 0
    result = validate_output("test_report", data)
    assert result["errors"][0]["steps"] == [{"op": "click", "test_id": "add-btn"}]
    assert result["errors"][0]["failed_step"] == 0


def test_error_failed_step_rejects_negative():
    data = _load("developer/test_report.json")
    data["errors"][0]["failed_step"] = -1
    with pytest.raises(SchemaValidationError, match=r"errors\.0\.failed_step"):
        validate_output("test_report", data)


def test_goto_valid():
    step = {"op": "goto", "path": "pages/about.html"}
    assert validate_output("test_cases", _one_step(step))["cases"][0]["steps"][0] == step


@pytest.mark.parametrize(
    "bad", ["../about.html", "/about.html", "//example.com", "http://example.com", ""]
)
def test_goto_unsafe_path(bad):
    with pytest.raises(SchemaValidationError, match=r"steps\.0.*path"):
        validate_output("test_cases", _one_step({"op": "goto", "path": bad}))
