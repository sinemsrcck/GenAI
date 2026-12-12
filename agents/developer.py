"""Developer Agent: generates web app files from requirements and architecture.

Temporary LLM contract (until the shared LLM client is ready):
    The agent receives any callable ``llm(prompt: str) -> str``.
    It sends the full prompt as one string and expects the raw model text back.
    Any exception raised by the callable is wrapped in DeveloperAgentError.

Output retry: if the first LLM output fails validation (invalid JSON, missing or extra
files, unsafe paths, empty content, ...), the agent asks the model once more, quoting the
validation error. A failed LLM call (connection, quota, provider error) is not retried here.

The input/output data shapes used here are temporary, not the final shared schema.
"""

import json
import math
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable, Optional

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "developer.txt"

LLMCallable = Callable[[str], str]

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


class DeveloperAgentError(Exception):
    """Raised when code generation fails or the LLM output is invalid."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DeveloperAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _check_utf8(text: str, field: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise DeveloperAgentError(f"{field} is not valid UTF-8 text.") from exc


def _check_safe_path(path: str, field: str) -> None:
    """Reject paths that are unsafe on Windows or POSIX. `field` names the path in error messages."""
    _check_utf8(path, field)
    if "\x00" in path:
        raise DeveloperAgentError(f"{field} contains a NUL character: {path!r}")
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).anchor:
        raise DeveloperAgentError(f"{field} is an absolute path: {path!r}")
    if ":" in path:
        raise DeveloperAgentError(f"{field} contains ':' (NTFS alternate data stream): {path!r}")
    parts = re.split(r"[\\/]", path)
    if ".." in parts:
        raise DeveloperAgentError(f"{field} contains path traversal ('..'): {path!r}")
    for part in parts:
        if part in ("", "."):
            continue
        if part[-1] in " .":
            raise DeveloperAgentError(f"{field} has a path component ending with a space or dot: {path!r}")
        if part.split(".")[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            raise DeveloperAgentError(f"{field} uses a reserved Windows device name: {path!r}")


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise DeveloperAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


def _reject_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise DeveloperAgentError(f"LLM response JSON has a duplicate key: {key!r}")
        result[key] = value
    return result


def _reject_constant(name: str):
    raise DeveloperAgentError(f"LLM response JSON contains an invalid constant: {name}")


def _parse_finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise DeveloperAgentError(f"LLM response JSON contains a number out of range: {text[:40]}")
    return value


def _expected_paths(architecture: dict) -> list:
    files = architecture.get("files") if isinstance(architecture, dict) else None
    if not isinstance(files, list) or not files:
        raise DeveloperAgentError("architecture.files must be a non-empty list.")
    paths = []
    for i, entry in enumerate(files):
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path.strip():
            raise DeveloperAgentError(f"architecture.files[{i}].path must be a non-empty string.")
        _check_safe_path(path, f"architecture.files[{i}].path")
        paths.append(path)
    return paths


def build_prompt(requirements: dict, architecture: dict, template: Optional[str] = None) -> str:
    if not isinstance(requirements, dict):
        raise DeveloperAgentError("requirements must be a JSON object (dict).")
    _expected_paths(architecture)
    test_ids = architecture.get("test_ids", {})
    if not isinstance(test_ids, dict):
        raise DeveloperAgentError("architecture.test_ids must be a JSON object (dict).")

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


def parse_response(raw: str, architecture: dict) -> list:
    """Parse and validate the LLM output. Returns a list of {"path", "content"} dicts."""
    expected = _expected_paths(architecture)

    if not isinstance(raw, str):
        raise DeveloperAgentError(f"LLM response must be a string, got {type(raw).__name__}.")
    try:
        data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys,
                          parse_constant=_reject_constant, parse_float=_parse_finite_float)
    except json.JSONDecodeError as exc:
        raise DeveloperAgentError(f"LLM response is not valid JSON: {exc}") from exc
    except ValueError as exc:  # e.g. an integer longer than Python's int digit limit
        raise DeveloperAgentError(f"LLM response JSON could not be decoded: {exc}") from exc
    except RecursionError as exc:
        raise DeveloperAgentError("LLM response JSON is nested too deeply.") from exc

    if not isinstance(data, dict):
        raise DeveloperAgentError("LLM response must be a JSON object with a 'files' key.")
    if "files" not in data:
        raise DeveloperAgentError("LLM response is missing the 'files' key.")
    files = data["files"]
    if not isinstance(files, list):
        raise DeveloperAgentError("'files' must be a list.")

    result = []
    seen = set()
    for i, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise DeveloperAgentError(f"files[{i}] must be an object with 'path' and 'content'.")
        for key in ("path", "content"):
            if key not in entry:
                raise DeveloperAgentError(f"files[{i}] is missing the '{key}' field.")
            if not isinstance(entry[key], str):
                raise DeveloperAgentError(f"files[{i}].{key} must be a string.")
        path, content = entry["path"], entry["content"]
        if not path.strip():
            raise DeveloperAgentError(f"files[{i}].path is empty.")
        _check_safe_path(path, f"files[{i}].path")
        if path in seen:
            raise DeveloperAgentError(f"Duplicate file in LLM response: {path!r}")
        if path not in expected:
            raise DeveloperAgentError(f"File not in architecture plan: {path!r}")
        if not content.strip():
            raise DeveloperAgentError(f"File content is empty: {path!r}")
        _check_utf8(content, f"File content of {path!r}")
        seen.add(path)
        result.append({"path": path, "content": content})

    missing = [p for p in expected if p not in seen]
    if missing:
        raise DeveloperAgentError(f"Missing files from architecture plan: {', '.join(missing)}")
    return result


_MAX_ERROR_CHARS = 500

RETRY_INSTRUCTIONS = """

YOUR PREVIOUS RESPONSE WAS REJECTED:
{error}

Answer again from the start. Return the complete result as one valid JSON object of the form
{{"files": [{{"path": "...", "content": "..."}}]}} with one entry for every file in ARCHITECTURE.files,
following every rule above. Do not return only the missing or corrected files, and do not add
Markdown, code fences or explanations.
"""


def build_retry_prompt(prompt: str, error: Exception) -> str:
    """The original prompt plus the validation error of the rejected output (shortened)."""
    message = str(error)
    if len(message) > _MAX_ERROR_CHARS:
        message = message[:_MAX_ERROR_CHARS] + "..."
    return prompt + RETRY_INSTRUCTIONS.format(error=message)


class DeveloperAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def _call_llm(self, prompt: str) -> str:
        try:
            return self.llm(prompt)
        except Exception as exc:
            raise DeveloperAgentError(f"LLM call failed: {exc}") from exc

    def run(self, requirements: dict, architecture: dict) -> list:
        """Generate the app files. Returns validated files; does not write to disk.

        Invalid output is retried once with the validation error; LLM call failures are not retried.
        """
        prompt = build_prompt(requirements, architecture, self.prompt_template)
        raw = self._call_llm(prompt)
        try:
            return parse_response(raw, architecture)
        except DeveloperAgentError as first_error:
            try:
                raw = self._call_llm(build_retry_prompt(prompt, first_error))
            except DeveloperAgentError as call_error:
                # Keep both: the API error of the retry call and why the first output was rejected.
                raise DeveloperAgentError(
                    f"{call_error} (during the retry; first attempt: {first_error})"
                ) from call_error.__cause__
            try:
                return parse_response(raw, architecture)
            except DeveloperAgentError as second_error:
                # Keep the low-level cause (e.g. ValueError) when there is one, as before the retry existed.
                cause = second_error.__cause__ if second_error.__cause__ is not None else second_error
                raise DeveloperAgentError(
                    f"LLM output was still invalid after one retry: {second_error} "
                    f"(first attempt: {first_error})"
                ) from cause
