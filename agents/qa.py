"""QA Agent: generates Playwright-style test scenarios from acceptance criteria.

Temporary LLM contract (until the shared LLM client is ready):
    The agent receives any callable ``llm(prompt: str) -> str``.
    It sends the full prompt as one string and expects the raw model text back.
    Any exception raised by the callable is wrapped in QAAgentError.

Selectors are restricted to the data-testid values listed in architecture.test_ids;
the generated cases do not reference CSS classes, ids, or visible text. Running the
cases against a real browser is testing/runner.py's job, not this module's.

The input/output data shapes used here are temporary, not the final shared schema.
"""

import json
import re
from pathlib import Path
from typing import Callable, Optional

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "qa.txt"

LLMCallable = Callable[[str], str]

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")

# Steps that act on the whole page rather than one element: "reload" has no extra
# field, "goto" needs "path" (handled generically below, like any other op).
_OPS_WITHOUT_TEST_ID = {"reload", "goto"}
_EXTRA_FIELDS = {
    "fill": {"value": str},
    "select": {"value": str},
    "press": {"key": str},
    "goto": {"path": str},
    "assert_checked": {"checked": bool},
    "assert_count": {"equals": int},
    "assert_text": {"equals": str},
    "assert_value": {"equals": str},
}
ALLOWED_OPS = frozenset(
    _OPS_WITHOUT_TEST_ID
    | {"click", "check", "uncheck", "hover"}
    | set(_EXTRA_FIELDS)
    | {"assert_visible", "assert_hidden", "assert_enabled", "assert_disabled"}
)


class QAAgentError(Exception):
    """Raised when test scenario generation fails or the LLM output is invalid."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise QAAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _check_utf8(text: str, field: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise QAAgentError(f"{field} is not valid UTF-8 text.") from exc


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise QAAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


def _reject_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise QAAgentError(f"LLM response JSON has a duplicate key: {key!r}")
        result[key] = value
    return result


def _expected_criterion_ids(requirements: dict) -> list:
    criteria = requirements.get("acceptance_criteria") if isinstance(requirements, dict) else None
    if not isinstance(criteria, list) or not criteria:
        raise QAAgentError("requirements.acceptance_criteria must be a non-empty list.")
    ids = []
    for i, entry in enumerate(criteria):
        cid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not cid.strip():
            raise QAAgentError(f"requirements.acceptance_criteria[{i}].id must be a non-empty string.")
        ids.append(cid)
    return ids


def _valid_test_ids(architecture: dict) -> set:
    test_ids = architecture.get("test_ids") if isinstance(architecture, dict) else None
    if not isinstance(test_ids, dict) or not test_ids:
        raise QAAgentError("architecture.test_ids must be a non-empty object (dict).")
    for name, value in test_ids.items():
        if not isinstance(value, str) or not value.strip():
            raise QAAgentError(f"architecture.test_ids[{name!r}] must be a non-empty string.")
    return set(test_ids.values())


def build_prompt(requirements: dict, architecture: dict, template: Optional[str] = None) -> str:
    if not isinstance(requirements, dict):
        raise QAAgentError("requirements must be a JSON object (dict).")
    if not isinstance(architecture, dict):
        raise QAAgentError("architecture must be a JSON object (dict).")
    _expected_criterion_ids(requirements)
    test_ids = architecture.get("test_ids", {})
    if not isinstance(test_ids, dict):
        raise QAAgentError("architecture.test_ids must be a JSON object (dict).")

    if template is None:
        template = load_prompt_template()
    test_id_lines = "\n".join(f"- {name}: {value}" for name, value in test_ids.items()) or "(none)"
    values = {
        "REQUIREMENTS": _json(requirements, "requirements"),
        "ARCHITECTURE": _json(architecture, "architecture"),
        "TEST_IDS": test_id_lines,
    }
    # Single pass: marker-like text inside the inserted values is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def _validate_step(step, index: int, case_id, valid_test_ids: set) -> dict:
    prefix = f"case {case_id!r} step[{index}]"
    if not isinstance(step, dict):
        raise QAAgentError(f"{prefix} must be an object.")
    op = step.get("op")
    if not isinstance(op, str) or not op:
        raise QAAgentError(f"{prefix} is missing a string 'op' field.")
    if op not in ALLOWED_OPS:
        raise QAAgentError(f"{prefix} uses an unknown op: {op!r}")

    if op not in _OPS_WITHOUT_TEST_ID:
        test_id = step.get("test_id")
        if not isinstance(test_id, str) or not test_id.strip():
            raise QAAgentError(f"{prefix} ({op}) is missing a non-empty 'test_id'.")
        _check_utf8(test_id, f"{prefix}.test_id")
        if test_id not in valid_test_ids:
            raise QAAgentError(f"{prefix} uses an unknown test id: {test_id!r}")

    for field, field_type in _EXTRA_FIELDS.get(op, {}).items():
        if field not in step:
            raise QAAgentError(f"{prefix} ({op}) is missing the {field!r} field.")
        value = step[field]
        # bool is an int subclass; keep the two apart so assert_checked rejects 1/0.
        type_ok = isinstance(value, field_type) and not (field_type is int and isinstance(value, bool))
        if not type_ok:
            raise QAAgentError(f"{prefix} ({op}).{field} must be of type {field_type.__name__}.")
        if field_type is str:
            _check_utf8(value, f"{prefix}.{field}")

    if op == "goto":
        path = step["path"]
        if not path.strip() or "://" in path or path.startswith("//"):
            raise QAAgentError(f"{prefix} (goto).path must be a relative path within the app: {path!r}")
    return step


def parse_response(raw: str, requirements: dict, architecture: dict) -> list:
    """Parse and validate the LLM output. Returns a list of test case dicts."""
    expected_criteria = _expected_criterion_ids(requirements)
    valid_test_ids = _valid_test_ids(architecture)

    if not isinstance(raw, str):
        raise QAAgentError(f"LLM response must be a string, got {type(raw).__name__}.")
    try:
        data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise QAAgentError(f"LLM response is not valid JSON: {exc}") from exc
    except RecursionError as exc:
        raise QAAgentError("LLM response JSON is nested too deeply.") from exc

    if not isinstance(data, dict):
        raise QAAgentError("LLM response must be a JSON object with a 'cases' key.")
    if "cases" not in data:
        raise QAAgentError("LLM response is missing the 'cases' key.")
    cases = data["cases"]
    if not isinstance(cases, list) or not cases:
        raise QAAgentError("'cases' must be a non-empty list.")

    result = []
    seen_ids = set()
    covered_criteria = set()
    for i, entry in enumerate(cases):
        if not isinstance(entry, dict):
            raise QAAgentError(f"cases[{i}] must be an object.")
        for key in ("id", "criterion_id", "description", "steps"):
            if key not in entry:
                raise QAAgentError(f"cases[{i}] is missing the '{key}' field.")

        case_id, criterion_id, description, steps = (
            entry["id"], entry["criterion_id"], entry["description"], entry["steps"]
        )
        if not isinstance(case_id, str) or not case_id.strip():
            raise QAAgentError(f"cases[{i}].id must be a non-empty string.")
        if case_id in seen_ids:
            raise QAAgentError(f"Duplicate test case id: {case_id!r}")
        if not isinstance(criterion_id, str) or criterion_id not in expected_criteria:
            raise QAAgentError(f"cases[{i}] ({case_id!r}) has an unknown criterion_id: {criterion_id!r}")
        if not isinstance(description, str) or not description.strip():
            raise QAAgentError(f"cases[{i}] ({case_id!r}).description must be a non-empty string.")
        _check_utf8(description, f"cases[{i}].description")
        if not isinstance(steps, list) or not steps:
            raise QAAgentError(f"cases[{i}] ({case_id!r}) must have a non-empty 'steps' list.")

        validated_steps = [_validate_step(s, j, case_id, valid_test_ids) for j, s in enumerate(steps)]
        seen_ids.add(case_id)
        covered_criteria.add(criterion_id)
        result.append({
            "id": case_id,
            "criterion_id": criterion_id,
            "description": description,
            "steps": validated_steps,
        })

    missing = [c for c in expected_criteria if c not in covered_criteria]
    if missing:
        raise QAAgentError(f"No test case covers acceptance criteria: {', '.join(missing)}")
    return result


class QAAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(self, requirements: dict, architecture: dict) -> list:
        """Generate test cases. Returns validated cases; does not run them in a browser."""
        prompt = build_prompt(requirements, architecture, self.prompt_template)
        try:
            raw = self.llm(prompt)
        except Exception as exc:
            raise QAAgentError(f"LLM call failed: {exc}") from exc
        return parse_response(raw, requirements, architecture)
