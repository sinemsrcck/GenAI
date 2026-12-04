"""Architect Agent: plans the files, design and test ids of a web app from its requirements.

LLM contract: the agent receives any callable ``llm(prompt: str) -> str``.
It sends the full prompt as one string and expects the raw model text back.
Any exception raised by the callable is wrapped in ArchitectAgentError.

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
MAX_FILES = 6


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
    return architecture


class ArchitectAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(self, requirements: dict) -> dict:
        """Plan the app. Returns the validated architecture; does not write to disk."""
        prompt = build_prompt(requirements, self.prompt_template)
        try:
            raw = self.llm(prompt)
        except Exception as exc:
            raise ArchitectAgentError(f"LLM call failed: {exc}") from exc
        return parse_response(raw, requirements)
