"""Developer Agent: generates web app files from requirements and architecture.

Every planned file is written by its own LLM call as raw code (see agents/file_generation.py), in the
order HTML, JavaScript, CSS, so that each file can use the names of the files before it. Between agents
nothing changes: ``run`` returns the full list of {"path", "content"} dicts in the planned order.

LLM contract: any callable ``llm(prompt: str) -> str``. Its exceptions are wrapped in DeveloperAgentError.

Output retry: an invalid, cut-off or inconsistent file is requested once more, quoting the problem. The
other files are not generated again. A failed LLM call (connection, quota, provider error) is not retried.
"""

import json
import re
from pathlib import Path
from typing import Optional

from agents.file_generation import (
    FileGenerationError,
    LLMCallable,
    build_context,
    check_path,
    dependencies,
    file_interface,
    file_kind,
    generate_file,
    generation_order,
    id_lookup_findings,
    link_findings,
    normalize_path,
    output_instructions,
    test_id_findings,
    test_id_status,
    unused_file_findings,
)

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"
DEFAULT_PROMPT_PATH = PROMPTS_DIR / "developer.txt"

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


class DeveloperAgentError(Exception):
    """Raised when code generation fails or the LLM output is invalid.

    ``failed_path`` is the file that could not be generated (None for invalid input) and
    ``completed_files`` holds the files finished before it. They are for diagnosis only: an
    incomplete app must not be passed on to the next agent.
    """

    def __init__(self, message: str, *, failed_path: Optional[str] = None, completed_files: list = ()):
        super().__init__(message)
        self.failed_path = failed_path
        self.completed_files = list(completed_files)


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DeveloperAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise DeveloperAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


def _fill(template: str, values: dict) -> str:
    # Single pass: marker-like text inside the inserted values is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def _planned_files(architecture: dict) -> list:
    """Validate architecture.files and return it."""
    files = architecture.get("files") if isinstance(architecture, dict) else None
    if not isinstance(files, list) or not files:
        raise DeveloperAgentError("architecture.files must be a non-empty list.")
    seen = set()
    for i, entry in enumerate(files):
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path.strip():
            raise DeveloperAgentError(f"architecture.files[{i}].path must be a non-empty string.")
        try:
            check_path(path, f"architecture.files[{i}].path")
        except FileGenerationError as exc:
            raise DeveloperAgentError(str(exc)) from exc
        if normalize_path(path) in seen:
            raise DeveloperAgentError(f"architecture.files lists {path!r} twice.")
        seen.add(normalize_path(path))
    return files


def _test_ids(architecture: dict) -> dict:
    test_ids = architecture.get("test_ids", {})
    if not isinstance(test_ids, dict) or not all(isinstance(v, str) for v in test_ids.values()):
        raise DeveloperAgentError("architecture.test_ids must be a JSON object (dict) with string values.")
    return test_ids


def _linking_rule(paths: list) -> str:
    css = [p for p in paths if file_kind(p) == "css"]
    js = [p for p in paths if file_kind(p) == "js"]
    rules = [
        f'Load the planned stylesheets this page needs with <link rel="stylesheet" href="...">: {", ".join(css)}.'
        if css else "No CSS file is planned: put the CSS in a <style> element in this file.",
        f'Load the planned scripts this page needs with <script src="..."></script> at the end of the body: '
        f'{", ".join(js)}.' if js else "No JavaScript file is planned: put the JavaScript in a <script> element in this file.",
    ]
    return " ".join(rules) + " Use relative paths and load nothing else."


def _test_id_rule(test_ids: dict, files: list, is_last_code_file: bool) -> str:
    status = test_id_status(files, test_ids.values())
    missing = [f"{name}: {value}" for name, value in test_ids.items() if status[value] == "missing"]
    if not missing:
        return "- Every planned data-testid is already set. Keep setting the planned value on elements you create."
    duty = ("This is the last code file: create these elements and set their data-testid here"
            if is_last_code_file else "Set those whose elements are created by this file")
    return f"- Not set yet (name: data-testid value). {duty}:\n" + "\n".join(f"  - {m}" for m in missing)


def _last_code_path(order: list) -> str:
    """The file after which every planned data-testid must exist."""
    return ([p for p in order if file_kind(p) in ("html", "js")] or order)[-1]


def build_prompt(
    requirements: dict,
    architecture: dict,
    path: str,
    files: list = (),
    template: Optional[str] = None,
) -> str:
    """The prompt that writes ``path``; ``files`` are the files generated before it."""
    if not isinstance(requirements, dict):
        raise DeveloperAgentError("requirements must be a JSON object (dict).")
    planned = _planned_files(architecture)
    test_ids = _test_ids(architecture)
    paths = [f["path"] for f in planned]
    if path not in paths:
        raise DeveloperAgentError(f"File not in architecture plan: {path!r}")
    files = list(files)

    # A page also contains the code of every file type that has no file of its own in the plan.
    kind, kinds = file_kind(path), {file_kind(p) for p in paths}
    parts = [kind] + [k for k in ("js", "css") if kind == "html" and k not in kinds]
    classes = sorted(set().union(*(file_interface(f["path"], f["content"]).classes for f in files)))
    values = {
        "LINKING": _linking_rule(paths),
        "TEST_IDS": _test_id_rule(test_ids, files, path == _last_code_path(generation_order(planned))),
        "USED_CLASSES": ", ".join(classes) or "(those of this file)",
    }
    rules = [_fill(load_prompt_template(PROMPTS_DIR / f"developer_{part}.txt"), values).strip()
             for part in parts if part != "other"]
    return _fill(load_prompt_template() if template is None else template, {
        "FILE_PATH": path,
        "REQUIREMENTS": _json(requirements, "requirements"),
        "ARCHITECTURE": _json(architecture, "architecture"),
        "CONTEXT": build_context(path, files, dependencies(planned)[path]),
        "FILE_RULES": "\n\n".join(rules) or "Write the content that ARCHITECTURE.files describes for this file.",
        "OUTPUT_FORMAT": output_instructions(path),
    })


def check_file(architecture: dict, path: str, content: str, files: list) -> list:
    """Consistency findings for a new file, given the files generated before it."""
    planned = _planned_files(architecture)
    paths, order = [f["path"] for f in planned], generation_order(planned)
    current = [f for f in files if f["path"] != path] + [{"path": path, "content": content}]
    findings = []
    if file_kind(path) == "html":
        findings += link_findings(path, content, paths)
        if path == [p for p in order if file_kind(p) == "html"][-1]:
            findings += unused_file_findings(current, paths)
    if path == _last_code_path(order):
        findings += test_id_findings(current, _test_ids(architecture).values())
    # Ids that a page's own inline script looks up may still be defined by a later file.
    if file_kind(path) == "js" or path == order[-1]:
        findings += id_lookup_findings(path, content, current)
    return findings


class DeveloperAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(self, requirements: dict, architecture: dict) -> list:
        """Generate every planned file. Returns validated files in the planned order; writes nothing to disk."""
        planned = _planned_files(architecture)
        files = []
        for path in generation_order(planned):
            prompt = build_prompt(requirements, architecture, path, files, self.prompt_template)
            try:
                content = generate_file(
                    self.llm, prompt, path,
                    check=lambda text, path=path: check_file(architecture, path, text, files),
                )
            except FileGenerationError as exc:
                cause = exc.__cause__ if exc.__cause__ is not None else exc
                raise DeveloperAgentError(str(exc), failed_path=path, completed_files=files) from cause
            files.append({"path": path, "content": content})
        by_path = {f["path"]: f for f in files}
        return [by_path[f["path"]] for f in planned]
