"""Revision Agent: applies targeted fixes to existing app files based on QA and review reports.

Uses the same temporary LLM contract as the Developer Agent:
    ``llm(prompt: str) -> str``. Any exception from the callable is wrapped in RevisionAgentError.

The agent performs one revision pass. Deciding whether to revise again belongs to the
QA and revision_policy modules. Nothing is written to disk.

The input/output data shapes used here are temporary, not the final shared schema.
"""

import json
import math
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable, Optional

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "revision.txt"

LLMCallable = Callable[[str], str]

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


class RevisionAgentError(Exception):
    """Raised when revision fails or the LLM output is invalid."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RevisionAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _check_utf8(text: str, field: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise RevisionAgentError(f"{field} is not valid UTF-8 text.") from exc


def _check_safe_path(path: str, field: str) -> None:
    """Reject paths that are unsafe on Windows or POSIX. `field` names the path in error messages."""
    _check_utf8(path, field)
    if "\x00" in path:
        raise RevisionAgentError(f"{field} contains a NUL character: {path!r}")
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).anchor:
        raise RevisionAgentError(f"{field} is an absolute path: {path!r}")
    if ":" in path:
        raise RevisionAgentError(f"{field} contains ':' (NTFS alternate data stream): {path!r}")
    parts = re.split(r"[\\/]", path)
    if ".." in parts:
        raise RevisionAgentError(f"{field} contains path traversal ('..'): {path!r}")
    for part in parts:
        if part in ("", "."):
            continue
        if part[-1] in " .":
            raise RevisionAgentError(f"{field} has a path component ending with a space or dot: {path!r}")
        if part.split(".")[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            raise RevisionAgentError(f"{field} uses a reserved Windows device name: {path!r}")


def _reject_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise RevisionAgentError(f"LLM response JSON has a duplicate key: {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str):
    raise RevisionAgentError(f"LLM response JSON contains an invalid constant: {name}")


def _parse_finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise RevisionAgentError(f"LLM response JSON contains a number out of range: {text[:40]}")
    return value


def _validate_current_files(files) -> list:
    """Check the current files and return their paths in order."""
    if not isinstance(files, list) or not files:
        raise RevisionAgentError("current files must be a non-empty list.")
    paths = []
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise RevisionAgentError(f"current files[{i}] must be an object with 'path' and 'content'.")
        path, content = entry.get("path"), entry.get("content")
        if not isinstance(path, str) or not path.strip():
            raise RevisionAgentError(f"current files[{i}].path must be a non-empty string.")
        _check_safe_path(path, f"current files[{i}].path")
        if not isinstance(content, str):
            raise RevisionAgentError(f"current files[{i}].content must be a string.")
        _check_utf8(content, f"current files[{i}].content")
        if path in paths:
            raise RevisionAgentError(f"Duplicate path in current files: {path!r}")
        paths.append(path)
    return paths


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise RevisionAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


def build_prompt(
    requirements: dict,
    architecture: dict,
    files: list,
    test_report: dict,
    review_report: dict,
    template: Optional[str] = None,
) -> str:
    for name, value in (("requirements", requirements), ("architecture", architecture),
                        ("test_report", test_report), ("review_report", review_report)):
        if not isinstance(value, dict):
            raise RevisionAgentError(f"{name} must be a JSON object (dict).")
    _validate_current_files(files)
    test_ids = architecture.get("test_ids", {})
    if not isinstance(test_ids, dict):
        raise RevisionAgentError("architecture.test_ids must be a JSON object (dict).")

    if template is None:
        template = load_prompt_template()
    test_id_lines = "\n".join(f"- {name}: {value}" for name, value in test_ids.items()) or "(none)"
    current_files = [{"path": f["path"], "content": f["content"]} for f in files]
    values = {
        "REQUIREMENTS": _json(requirements, "requirements"),
        "ARCHITECTURE": _json(architecture, "architecture"),
        "TEST_IDS": test_id_lines,
        "FILES": _json(current_files, "current files"),
        "TEST_REPORT": _json(test_report, "test_report"),
        "REVIEW_REPORT": _json(review_report, "review_report"),
    }
    # Single pass: marker-like text inside the inserted values is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def parse_response(raw: str, current_paths: list) -> dict:
    """Parse and validate the LLM output. Returns {path: new_content} for the returned files."""
    if not isinstance(raw, str):
        raise RevisionAgentError(f"LLM response must be a string, got {type(raw).__name__}.")
    try:
        data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_constant, parse_float=_parse_finite_float)
    except json.JSONDecodeError as exc:
        raise RevisionAgentError(f"LLM response is not valid JSON: {exc}") from exc
    except ValueError as exc:  # e.g. an integer longer than Python's int digit limit
        raise RevisionAgentError(f"LLM response JSON could not be decoded: {exc}") from exc
    except RecursionError as exc:
        raise RevisionAgentError("LLM response JSON is nested too deeply.") from exc

    if not isinstance(data, dict):
        raise RevisionAgentError("LLM response must be a JSON object with a 'files' key.")
    if "files" not in data:
        raise RevisionAgentError("LLM response is missing the 'files' key.")
    files = data["files"]
    if not isinstance(files, list):
        raise RevisionAgentError("'files' must be a list.")

    updates = {}
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise RevisionAgentError(f"files[{i}] must be an object with 'path' and 'content'.")
        for key in ("path", "content"):
            if key not in entry:
                raise RevisionAgentError(f"files[{i}] is missing the '{key}' field.")
            if not isinstance(entry[key], str):
                raise RevisionAgentError(f"files[{i}].{key} must be a string.")
        path, content = entry["path"], entry["content"]
        if not path.strip():
            raise RevisionAgentError(f"files[{i}].path is empty.")
        _check_safe_path(path, f"files[{i}].path")
        if path in updates:
            raise RevisionAgentError(f"Duplicate file in LLM response: {path!r}")
        if path not in current_paths:
            raise RevisionAgentError(f"File not in current files: {path!r}")
        if not content.strip():
            raise RevisionAgentError(f"File content is empty: {path!r}")
        _check_utf8(content, f"File content of {path!r}")
        updates[path] = content
    return updates


def apply_updates(files: list, updates: dict) -> dict:
    """Merge updates into a copy of the files and build the revision result."""
    new_files = []
    changes = []
    for entry in files:
        path, before = entry["path"], entry["content"]
        after = updates.get(path, before)
        new_files.append({"path": path, "content": after})
        if after != before:
            changes.append({"path": path, "before": before, "after": after})
    return {
        "files": new_files,
        "changed_paths": [c["path"] for c in changes],
        "changes": changes,
    }


class RevisionAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(
        self,
        requirements: dict,
        architecture: dict,
        files: list,
        test_report: dict,
        review_report: dict,
    ) -> dict:
        """Run one revision pass. Returns the full updated file list and change records.

        Inputs are not modified and nothing is written to disk. On any error a
        RevisionAgentError is raised and no partial result is returned.
        """
        prompt = build_prompt(requirements, architecture, files, test_report, review_report,
                              self.prompt_template)
        current_paths = [f["path"] for f in files]
        try:
            raw = self.llm(prompt)
        except Exception as exc:
            raise RevisionAgentError(f"LLM call failed: {exc}") from exc
        updates = parse_response(raw, current_paths)
        return apply_updates(files, updates)
