"""Architect Agent: plans the files, design and test ids of a web app from its requirements.

LLM contract: the agent receives any callable ``llm(prompt: str) -> str``.
It sends the full prompt as one string and expects the raw model text back.
Any exception raised by the callable is wrapped in ArchitectAgentError.

An answer that fails validation is retried once, with the error appended to the
prompt. A failed LLM call is never retried here (core.llm handles request retries).

The output is validated against the shared "architecture" schema in core.schemas.
"""

import json
import re
from pathlib import Path, PurePosixPath
from typing import Optional

from core.schemas import LLMCallable, SchemaValidationError, validate_output

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "architect.txt"

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
ALLOWED_EXTENSIONS = {".html", ".css", ".js"}
MAX_FILES = 10


class ArchitectAgentError(Exception):
    """Raised when architecture planning fails or the LLM output is invalid."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ArchitectAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ArchitectAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


def _reject_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ArchitectAgentError(f"LLM response JSON has a duplicate key: {key!r}")
        result[key] = value
    return result


def build_prompt(requirements: dict, template: Optional[str] = None) -> str:
    if not isinstance(requirements, dict):
        raise ArchitectAgentError("requirements must be a JSON object (dict).")
    if template is None:
        template = load_prompt_template()
    values = {"REQUIREMENTS": _json(requirements, "requirements")}
    # Single pass: marker-like text inside the inserted values is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def _check_pages(architecture: dict, paths: list) -> None:
    """With several HTML files, every one must be a page and every test id must be on a page.

    The schema already checks that page paths are planned, unique ``.html`` files and that
    page test ids are known.
    """
    html = [p for p in paths if PurePosixPath(p.replace("\\", "/")).suffix.lower() == ".html"]
    if len(html) < 2:
        return
    pages = architecture.get("pages")
    if not pages:
        raise ArchitectAgentError(f"architecture.pages is required with more than one HTML file: {html}")
    listed = {page["path"] for page in pages}
    missing = [p for p in html if p not in listed]
    if missing:
        raise ArchitectAgentError(f"architecture.pages is missing HTML files: {missing}")
    on_pages = {tid for page in pages for tid in page.get("test_ids", [])}
    unused = [tid for tid in architecture["test_ids"].values() if tid not in on_pages]
    if unused:
        raise ArchitectAgentError(f"architecture.test_ids values are on no page: {unused}")


def _check_criteria_coverage(architecture: dict, requirements: dict) -> None:
    """``design.criteria_coverage`` is optional: {criterion id: [test id values]}."""
    if "criteria_coverage" not in architecture["design"]:
        return
    coverage = architecture["design"]["criteria_coverage"]
    name = "architecture.design.criteria_coverage"
    if not isinstance(coverage, dict):
        raise ArchitectAgentError(f"{name} must be an object.")
    criteria = requirements.get("acceptance_criteria")
    ids = [c.get("id") for c in criteria if isinstance(c, dict)] if isinstance(criteria, list) else []
    missing = [cid for cid in ids if cid not in coverage]
    if missing:
        raise ArchitectAgentError(f"{name} is missing acceptance criteria: {missing}")
    unknown = [cid for cid in coverage if cid not in ids]
    if unknown:
        raise ArchitectAgentError(f"{name} has unknown acceptance criteria: {unknown}")
    known = set(architecture["test_ids"].values())
    for cid, test_ids in coverage.items():
        if not isinstance(test_ids, list) or not all(isinstance(t, str) for t in test_ids):
            raise ArchitectAgentError(f"{name}[{cid!r}] must be a list of test id strings.")
        bad = [t for t in test_ids if t not in known]
        if bad:
            raise ArchitectAgentError(f"{name}[{cid!r}] has unknown test ids: {bad}")


def parse_response(raw: str, requirements: dict) -> dict:
    """Parse and validate the LLM output. Returns the architecture dict."""
    if not isinstance(requirements, dict):
        raise ArchitectAgentError("requirements must be a JSON object (dict).")
    if not isinstance(raw, str):
        raise ArchitectAgentError(f"LLM response must be a string, got {type(raw).__name__}.")
    try:
        data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise ArchitectAgentError(f"LLM response is not valid JSON: {exc}") from exc
    except RecursionError as exc:
        raise ArchitectAgentError("LLM response JSON is nested too deeply.") from exc

    try:
        architecture = validate_output("architecture", data)
    except SchemaValidationError as exc:
        raise ArchitectAgentError(f"LLM response does not match the architecture schema: {exc}") from exc

    paths = [entry["path"] for entry in architecture["files"]]
    if len(paths) > MAX_FILES:
        raise ArchitectAgentError(f"Too many files planned: {len(paths)} (max {MAX_FILES}).")
    seen = set()
    for path in paths:
        if path in seen:
            raise ArchitectAgentError(f"Duplicate file path in architecture: {path!r}")
        seen.add(path)
        suffix = PurePosixPath(path.replace("\\", "/")).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise ArchitectAgentError(f"File type not allowed (only .html/.css/.js): {path!r}")
    if "index.html" not in seen:
        raise ArchitectAgentError("Architecture must include 'index.html'.")
    if not architecture["test_ids"]:
        raise ArchitectAgentError("architecture.test_ids must not be empty.")
    planned_ids = set(architecture["test_ids"].values())
    missing = [tid for tid in requirements.get("required_test_ids", []) if tid not in planned_ids]
    if missing:
        raise ArchitectAgentError(f"architecture.test_ids is missing required test ids: {missing}")
    _check_pages(architecture, paths)
    _check_criteria_coverage(architecture, requirements)
    return architecture


class ArchitectAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def _ask(self, prompt: str) -> str:
        try:
            return self.llm(prompt)
        except Exception as exc:
            raise ArchitectAgentError(f"LLM call failed: {exc}") from exc

    def run(self, requirements: dict) -> dict:
        """Plan the app. Returns the validated architecture; does not write to disk."""
        prompt = build_prompt(requirements, self.prompt_template)
        raw = self._ask(prompt)
        try:
            return parse_response(raw, requirements)
        except ArchitectAgentError as exc:
            first = exc
        raw = self._ask(
            f"{prompt}\n\nYOUR PREVIOUS ANSWER WAS REJECTED:\n{first}\n"
            "Return a new, complete JSON object that fixes this problem."
        )
        try:
            return parse_response(raw, requirements)
        except ArchitectAgentError as second:
            raise ArchitectAgentError(
                f"Architecture is still invalid after one retry. "
                f"First attempt: {first} Second attempt: {second}"
            ) from second
