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

from core.schemas import check_safe_path

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "qa.txt"

# Every case starts here, same as testing/runner.py's ENTRY_FILE: not imported from
# there to keep this module usable without Playwright installed.
ENTRY_PAGE = "index.html"

LLMCallable = Callable[[str], str]
MAX_RETRY_DETAIL_CHARS = 1500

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
    "assert_any_text": {"equals": str},
    "assert_no_text": {"equals": str},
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


def _test_id_pages(architecture: dict) -> dict:
    """Maps a data-testid value to the set of architecture.pages paths it appears on.

    A value not mentioned by any page is page-agnostic: no "goto" is required before
    using it, so an app with no "pages" field (or an id on every page) behaves exactly
    like a single-page app.
    """
    pages = architecture.get("pages") if isinstance(architecture, dict) else None
    mapping: dict = {}
    if not isinstance(pages, list):
        return mapping
    for page in pages:
        if not isinstance(page, dict):
            continue
        path, test_ids = page.get("path"), page.get("test_ids")
        if not isinstance(path, str) or not path.strip() or not isinstance(test_ids, list):
            continue
        for test_id in test_ids:
            if isinstance(test_id, str):
                mapping.setdefault(test_id, set()).add(path)
    return mapping


def _page_lines(architecture: dict) -> str:
    pages = architecture.get("pages") if isinstance(architecture, dict) else None
    if not isinstance(pages, list) or not pages:
        return "(single page app, no \"goto\" needed)"
    lines = []
    for page in pages:
        if not isinstance(page, dict):
            continue
        path, title, test_ids = page.get("path"), page.get("title", ""), page.get("test_ids", [])
        if isinstance(path, str):
            ids = ", ".join(t for t in test_ids if isinstance(t, str)) if isinstance(test_ids, list) else ""
            lines.append(f"- {path} ({title}): {ids or '(none)'}")
    return "\n".join(lines) or "(single page app, no \"goto\" needed)"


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
        "PAGES": _page_lines(architecture),
    }
    # Single pass: marker-like text inside the inserted values is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def _check_test_id_on_page(test_id: str, field: str, valid_test_ids: set, test_id_pages: dict,
                            current_page: Optional[str], exempt: bool) -> None:
    if test_id not in valid_test_ids:
        raise QAAgentError(f"{field} uses an unknown test id: {test_id!r}")
    pages_for_id = test_id_pages.get(test_id)
    if pages_for_id and current_page is not None and current_page not in pages_for_id and not exempt:
        raise QAAgentError(
            f"{field} uses test id {test_id!r}, which architecture.pages only lists on "
            f"{sorted(pages_for_id)!r}, but the case is on {current_page!r}. Add a 'goto' "
            f"step to one of those pages before this step."
        )


def _validate_step(step, index: int, case_id, valid_test_ids: set, test_id_pages: dict,
                    current_page: Optional[str]):
    """Validate one step. Returns (step, new_current_page): the "goto" target, None
    after a "click" (page uncertain), unchanged for every other op."""
    prefix = f"case {case_id!r} step[{index}]"
    if not isinstance(step, dict):
        raise QAAgentError(f"{prefix} must be an object.")
    op = step.get("op")
    if not isinstance(op, str) or not op:
        raise QAAgentError(f"{prefix} is missing a string 'op' field.")
    if op not in ALLOWED_OPS:
        raise QAAgentError(f"{prefix} uses an unknown op: {op!r}")

    # Optional: picks, among the step's own test_id matches, those whose trimmed text is
    # exactly this. None is the same as leaving it out (same rules as core/schemas.py).
    own_text = step.get("has_text")
    if own_text is not None:
        if op in _OPS_WITHOUT_TEST_ID:
            raise QAAgentError(f"{prefix} ({op}) does not take 'has_text': it only picks among the "
                               f"elements of a step's own test_id.")
        if not isinstance(own_text, str) or not own_text.strip():
            raise QAAgentError(f"{prefix}.has_text must be a non-empty string.")
        _check_utf8(own_text, f"{prefix}.has_text")

    if op not in _OPS_WITHOUT_TEST_ID:
        test_id = step.get("test_id")
        if not isinstance(test_id, str) or not test_id.strip():
            raise QAAgentError(f"{prefix} ({op}) is missing a non-empty 'test_id'.")
        _check_utf8(test_id, f"{prefix}.test_id")

        # assert_hidden, assert_count checking for 0, and assert_no_text all confirm
        # something is absent - exactly how a page-restricted id is shown to not leak
        # onto another page (for example, "admin controls are absent from the member
        # page"). That never needs a "goto" to the id's own page first, unlike every
        # other use of the id (including assert_any_text, which asserts presence).
        checks_absence = (
            op in ("assert_hidden", "assert_no_text")
            or (op == "assert_count" and step.get("equals") == 0)
        )
        _check_test_id_on_page(test_id, prefix, valid_test_ids, test_id_pages, current_page, checks_absence)

        within = step.get("within")
        if within is not None:
            if not isinstance(within, dict):
                raise QAAgentError(f"{prefix}.within must be an object.")
            within_id, has_text = within.get("test_id"), within.get("has_text")
            if not isinstance(within_id, str) or not within_id.strip():
                raise QAAgentError(f"{prefix}.within.test_id must be a non-empty string.")
            _check_utf8(within_id, f"{prefix}.within.test_id")
            if within_id == test_id:
                # Playwright's container.locator(selector) only searches *descendants*
                # of the container, never the container element itself. Scoping a
                # test_id to a container with the same test_id therefore always looks
                # for a nested copy that is not there, and the step times out waiting
                # for an element that can never match (the real bug behind this check).
                raise QAAgentError(
                    f"{prefix}.within.test_id must not be the same as the step's own "
                    f"test_id ({test_id!r}): a container never contains itself. To check "
                    f"or act on the container itself, drop 'within' and use {test_id!r} directly; "
                    f"to pick one of several {test_id!r} elements by its own text, use the "
                    f"step's \"has_text\" instead."
                )
            if not isinstance(has_text, str) or not has_text.strip():
                raise QAAgentError(f"{prefix}.within.has_text must be a non-empty string.")
            _check_utf8(has_text, f"{prefix}.within.has_text")
            # The container itself is always a presence reference (you are finding the
            # row that has this text), so it is never exempt like the step's own op can be.
            _check_test_id_on_page(within_id, f"{prefix}.within", valid_test_ids, test_id_pages,
                                    current_page, exempt=False)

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
        try:
            check_safe_path(step["path"])
        except ValueError as exc:
            raise QAAgentError(f"{prefix} (goto).{exc}") from exc
        current_page = step["path"]
    elif op == "click":
        # A click may follow a real <a href> link to another page, which this module
        # cannot know from the step alone - so the page becomes uncertain, and the
        # page-restriction check above is skipped (current_page is None) until the
        # next "goto" sets a page we are actually sure of again.
        current_page = None
    return step, current_page


def parse_response(raw: str, requirements: dict, architecture: dict) -> list:
    """Parse and validate the LLM output. Returns a list of test case dicts."""
    expected_criteria = _expected_criterion_ids(requirements)
    valid_test_ids = _valid_test_ids(architecture)
    test_id_pages = _test_id_pages(architecture)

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

        validated_steps = []
        current_page = ENTRY_PAGE
        for j, s in enumerate(steps):
            s, current_page = _validate_step(s, j, case_id, valid_test_ids, test_id_pages, current_page)
            validated_steps.append(s)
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


# A fixed, safe taxonomy for a QAAgentError's message: (category, detail, distinctive substrings).
# Checked in order, most specific first. Every entry's detail is a fixed sentence, never built from
# the exception text, so nothing model-authored (a test_id, case id, or raw LLM text) is echoed.
_QA_ERROR_CATEGORIES = (
    ("self_scoped_within", "A step scoped \"within\" a container to its own test_id.",
     ("within.test_id must not be the same as",)),
    ("wrong_page", "A step used a test_id restricted to a page the case had not navigated to.",
     ("architecture.pages only lists on",)),
    ("unknown_test_id", "A step referenced a test_id the architecture does not define.",
     ("uses an unknown test id",)),
    ("unknown_criterion_id", "A case referenced an acceptance criterion id that does not exist.",
     ("has an unknown criterion_id",)),
    ("missing_criterion_coverage", "At least one acceptance criterion has no test case.",
     ("No test case covers acceptance criteria",)),
    ("invalid_json", "The response was not the expected JSON.",
     ("is not valid JSON", "nested too deeply", "duplicate key", "must be a string, got")),
)


def qa_error_category(exc: QAAgentError) -> tuple[str, str]:
    """Classify a QAAgentError into a safe ``(category, detail)`` pair for logging/events.

    Falls back to a step-shape or case-shape bucket using the validator's own message
    prefixes (" step[" / "cases["), then to a generic category - so a new validation
    message added later still lands somewhere reasonable without updating this table.
    """
    message = str(exc)
    for category, detail, patterns in _QA_ERROR_CATEGORIES:
        if any(p in message for p in patterns):
            return category, detail
    if " step[" in message:
        return "invalid_step", "A test step was malformed (missing, extra, or wrong-typed field)."
    if "cases[" in message or "'cases'" in message:
        return "invalid_shape", "The case list did not match the expected shape."
    return "qa_validation", "QA's output failed a validation check."


class QAAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def _ask(self, prompt: str) -> str:
        try:
            return self.llm(prompt)
        except Exception as exc:
            raise QAAgentError(f"LLM call failed: {exc}") from exc

    def run(self, requirements: dict, architecture: dict) -> list:
        """Generate test cases. Returns validated cases; does not run them in a browser.

        An answer that fails validation is retried once, with the error appended to
        the prompt (same policy as Manager and Architect). A failed LLM call is not
        retried.
        """
        prompt = build_prompt(requirements, architecture, self.prompt_template)
        raw = self._ask(prompt)
        try:
            return parse_response(raw, requirements, architecture)
        except QAAgentError as exc:
            first = exc
        reason = str(first)[:MAX_RETRY_DETAIL_CHARS]
        raw = self._ask(
            f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS REJECTED:\n{reason}\n"
            "Return a new, complete JSON object that fixes this problem."
        )
        try:
            return parse_response(raw, requirements, architecture)
        except QAAgentError as second:
            raise QAAgentError(
                f"Test cases are still invalid after one retry. "
                f"First attempt: {first} Second attempt: {second}"
            ) from None
