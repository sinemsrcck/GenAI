"""Revision Agent: applies targeted fixes to existing app files based on QA and review reports.

LLM contract: any callable ``llm(prompt: str) -> str``. Its exceptions are wrapped in RevisionAgentError.

One revision pass, file by file, with the same raw-code mechanism as the Developer
(agents/file_generation.py), so large apps fit and no code is escaped inside JSON:

- ``revision_targets`` picks the files to regenerate: the ``paths`` of every review issue
  (``file`` for older issues without ``paths``) and the ``paths`` / ``file`` of every test
  error, plus the scripts that a failing test's pages load (the browser test names only the
  pages, but their behavior is in JavaScript). If any problem cannot be tied to a file (a general review issue with ``paths: []``,
  a failed test without a file), every file is revised;
- the targets are revised one LLM call each, in the Developer's generation order (HTML, then
  JavaScript, then CSS; Architect ``depends_on`` within a type). Each prompt has the full text of
  that file, the other files as they are after the earlier fixes (full when they matter, names
  otherwise), the test report, and only the review issues for that file (plus general ones);
- the model answers with the new file between marker lines, or with a NO CHANGE line. An
  invalid answer, or a fix that removes a data-testid the app had, is asked for once more.

The result shape is unchanged: the full file list plus change records. Deciding whether to
revise again belongs to the QA and revision_policy modules. Nothing is written to disk.
"""

import json
import re
from pathlib import Path
from typing import Optional

from agents.build_plan import lost_name_findings
from agents.file_generation import (
    FileGenerationError,
    Finding,
    LLMCallable,
    build_context,
    check_path,
    dependencies,
    file_kind,
    generate_file,
    generation_order,
    id_lookup_findings,
    link_findings,
    loaded_files,
    normalize_path,
    output_instructions,
    test_id_status,
)

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "revision.txt"

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")


class RevisionAgentError(Exception):
    """Raised when revision fails or the LLM output is invalid."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RevisionAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise RevisionAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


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
        try:
            check_path(path, f"current files[{i}].path")
        except FileGenerationError as exc:
            raise RevisionAgentError(str(exc)) from exc
        if not isinstance(content, str):
            raise RevisionAgentError(f"current files[{i}].content must be a string.")
        try:
            content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise RevisionAgentError(f"current files[{i}].content is not valid UTF-8 text.") from exc
        if path in paths:
            raise RevisionAgentError(f"Duplicate path in current files: {path!r}")
        paths.append(path)
    return paths


def _check_inputs(requirements, architecture, files, test_report, review_report) -> list:
    for name, value in (("requirements", requirements), ("architecture", architecture),
                        ("test_report", test_report), ("review_report", review_report)):
        if not isinstance(value, dict):
            raise RevisionAgentError(f"{name} must be a JSON object (dict).")
    paths = _validate_current_files(files)
    if not isinstance(architecture.get("test_ids", {}), dict):
        raise RevisionAgentError("architecture.test_ids must be a JSON object (dict).")
    issues = review_report.get("issues", [])
    if not isinstance(issues, list) or not all(isinstance(i, dict) for i in issues):
        raise RevisionAgentError("review_report.issues must be a list of objects.")
    errors = test_report.get("errors", [])
    if not isinstance(errors, list) or not all(isinstance(e, dict) for e in errors):
        raise RevisionAgentError("test_report.errors must be a list of objects.")
    return paths


# --- Which files, in which order ----------------------------------------------------------

def _issue_paths(item: dict) -> Optional[list]:
    """Files named by a review issue or test error: ``paths`` if present, else ``file``.
    None means the problem is not tied to a file."""
    paths = item.get("paths")
    if isinstance(paths, list):
        paths = [p for p in paths if isinstance(p, str) and p]
        return paths or None
    file = item.get("file")
    return [file] if isinstance(file, str) and file else None


def _planned(paths: list, architecture: Optional[dict]) -> list:
    """architecture.files entries for ``paths`` (keeps ``depends_on``), in the plan's order;
    paths the plan does not list come after them."""
    entries = architecture.get("files") if isinstance(architecture, dict) else None
    entries = [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    planned = [e for e in entries if e.get("path") in paths]
    listed = {e["path"] for e in planned}
    return planned + [{"path": p} for p in paths if p not in listed]


def revision_order(paths: list, architecture: Optional[dict] = None) -> list:
    """``paths`` in the Developer's generation order (agents/file_generation.generation_order)."""
    return generation_order(_planned(list(paths), architecture))


def revision_targets(files: list, test_report: dict, review_report: dict,
                     architecture: Optional[dict] = None) -> list:
    """Paths to regenerate, in generation order."""
    known = [f["path"] for f in files]
    targets = set()
    unlocalized = False
    errors = test_report.get("errors", [])
    if test_report.get("passed") is False and not errors:
        unlocalized = True  # failing report without errors: nothing to point to
    for item in list(review_report.get("issues", [])) + list(errors):
        named = [p for p in (_issue_paths(item) or []) if p in known]
        if not named:
            unlocalized = True
        targets.update(named)
    for error in errors:
        targets.update(_page_scripts(files, _issue_paths(error) or []))
    return revision_order(known if unlocalized else [p for p in known if p in targets], architecture)


def _page_scripts(files: list, paths: list) -> list:
    """Scripts that the HTML pages in ``paths`` load. A failed browser test names only the
    pages it visited, but the behavior it checks usually lives in their JavaScript."""
    by_path = {normalize_path(f["path"]): f for f in files}
    scripts = []
    for path in paths:
        page = by_path.get(normalize_path(path))
        if page is None or file_kind(page["path"]) != "html":
            continue
        for loaded in loaded_files(page["path"], page["content"]):
            entry = by_path.get(loaded)
            if entry is not None and file_kind(entry["path"]) == "js":
                scripts.append(entry["path"])
    return scripts


def _issues_for(review_report: dict, path: str, known: list) -> list:
    """Review issues to fix in ``path``: the ones naming it, plus the ones that name no
    current file (general issues), which every revised file sees."""
    result = []
    for issue in review_report.get("issues", []):
        paths = [p for p in (_issue_paths(issue) or []) if p in known]
        if not paths or path in paths:
            result.append(issue)
    return result


# --- Prompt and checks ------------------------------------------------------------------------

_MAX_STEP_CHARS = 300


def _step_text(step) -> str:
    try:
        text = json.dumps(step, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(step)
    return text if len(text) <= _MAX_STEP_CHARS else text[:_MAX_STEP_CHARS] + "..."


# Steps that change the page's state. Assertions, goto and reload only look or load.
_STATE_CHANGING_OPS = {"click", "fill", "select", "check", "uncheck", "press", "hover"}


def setup_gap_hint(error: dict, files: Optional[list]) -> Optional[str]:
    """A note for a failure that looks like a missing test precondition, not an app bug, or None.

    It fits when the failing step timed out waiting for an element that the app does have
    (its data-testid is in the current files) and no earlier step of the case changed the
    page's state. Each case starts in a fresh browser on the entry page, so such an element
    is most likely hidden or not created yet until a step the test left out (for example
    register or log in, or adding data). Only a hint for the model; the code is not touched.
    """
    if not files or not isinstance(error, dict):
        return None
    steps, failed = error.get("steps"), error.get("failed_step")
    message = error.get("message")
    if not isinstance(steps, list) or not isinstance(failed, int) or isinstance(failed, bool):
        return None
    if not 0 <= failed < len(steps) or not isinstance(message, str) or "timed out" not in message:
        return None
    step = steps[failed]
    if not isinstance(step, dict) or step.get("op") == "assert_hidden":
        return None
    test_id = step.get("test_id")
    if not isinstance(test_id, str) or not test_id:
        return None
    if any(isinstance(s, dict) and s.get("op") in _STATE_CHANGING_OPS for s in steps[:failed]):
        return None
    if test_id_status(files, [test_id])[test_id] != "present":
        return None
    return (f'  note: possible missing test setup. data-testid="{test_id}" exists in the app, but no step '
            "before the failed one changes the page (each case starts in a fresh browser with empty "
            "storage), so the element may be hidden until a step the test does not do, such as "
            "registering, logging in or adding data. If REQUIREMENTS do not say this element is "
            "usable as soon as the page opens, this is a test problem: do not change the app for it.")


def failed_steps_text(test_report: dict, files: Optional[list] = None) -> str:
    """Each failing case's steps, one per line, with the failing step marked. The same data is
    in TEST REPORT, but as an index into a JSON list; spelled out, the model sees what ran
    before the failure and which element and expectation the failing step used. With the
    current ``files``, a failure that looks like missing test setup gets a note
    (setup_gap_hint)."""
    blocks = []
    for error in test_report.get("errors", []):
        if not isinstance(error, dict):
            continue
        head = f"{error.get('case_id', '?')} ({error.get('criterion_id') or 'no criterion'}): {error.get('message', '')}"
        steps = error.get("steps") if isinstance(error.get("steps"), list) else []
        failed = error.get("failed_step")
        lines = [head]
        for i, step in enumerate(steps):
            mark = "  >> FAILED" if i == failed else ""
            lines.append(f"  step[{i}] {_step_text(step)}{mark}")
        if not steps:
            lines.append("  (steps not reported)")
        hint = setup_gap_hint(error, files)
        if hint:
            lines.append(hint)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) or "(no failing test steps reported)"


def passing_tests_text(test_report: dict) -> str:
    """The cases that pass now: behavior that already works and must keep working."""
    lines = [f"- {c.get('id', '?')} ({c.get('criterion_id', '?')}): {c.get('description', '')}"
             for c in test_report.get("cases", []) if isinstance(c, dict) and c.get("status") == "passed"]
    return "\n".join(lines) or "(no passing tests)"


def build_prompt(
    requirements: dict,
    architecture: dict,
    files: list,
    test_report: dict,
    review_report: dict,
    template: Optional[str] = None,
    *,
    path: str,
) -> str:
    """Prompt for revising the one file ``path`` of ``files``."""
    known = _check_inputs(requirements, architecture, files, test_report, review_report)
    target = next((f for f in files if f["path"] == path), None)
    if target is None:
        raise RevisionAgentError(f"{path!r} is not one of the current files.")
    test_ids = architecture.get("test_ids", {})

    if template is None:
        template = load_prompt_template()
    test_id_lines = "\n".join(f"- {name}: {value}" for name, value in test_ids.items()) or "(none)"
    issues = _issues_for(review_report, path, known)
    depends_on = dependencies(_planned(known, architecture)).get(path, [])
    values = {
        "REQUIREMENTS": _json(requirements, "requirements"),
        "ARCHITECTURE": _json(architecture, "architecture"),
        "TEST_IDS": test_id_lines,
        "FILE_PATH": path,
        "FILE": f"=== {path} ===\n{target['content']}\n=== end of {path} ===",
        "CONTEXT": build_context(path, files, depends_on),
        "TEST_REPORT": _json(test_report, "test_report"),
        "FAILED_STEPS": failed_steps_text(test_report, files),
        "PASSING_TESTS": passing_tests_text(test_report),
        "REVIEW_ISSUES": _json(issues, "review issues") if issues else "(no review issues for this file)",
        "OUTPUT_FORMAT": output_instructions(path, allow_no_change=True),
    }
    # Single pass: marker-like text inside the inserted values is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def check_revision(architecture: dict, path: str, content: str, files: list) -> list:
    """Findings for a revised file, given the current versions of the other files.

    Required: a data-testid that the app had before this change and no longer has.
    Likely problems: an HTML page loading a file that does not exist, ids that the
    JavaScript looks up but no file defines, and, as for the Developer's changes to an existing
    file, names the file had and lost while other files still use them (CSS rules of used
    classes, custom properties, element ids, functions) or a much shorter file.
    """
    test_ids = [v for v in architecture.get("test_ids", {}).values() if isinstance(v, str)]
    current = [f for f in files if f["path"] != path] + [{"path": path, "content": content}]
    before, after = test_id_status(files, test_ids), test_id_status(current, test_ids)
    findings = [Finding(f'The change removed data-testid="{value}", which the architecture requires. '
                        "Keep it on its element as one literal string.", required=True)
                for value in test_ids if before[value] != "missing" and after[value] == "missing"]
    kind = file_kind(path)
    if kind == "html":
        findings += link_findings(path, content, [f["path"] for f in files])
    if kind == "js":
        findings += id_lookup_findings(path, content, current)
    old = next((f["content"] for f in files if f["path"] == path), None)
    if old is not None:
        findings += lost_name_findings(path, old, content, {f["path"]: f["content"] for f in current})
    return findings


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
        """Run one revision pass, one LLM call (plus at most one retry) per target file.
        Returns the full updated file list and change records.

        Inputs are not modified and nothing is written to disk. On any error a
        RevisionAgentError is raised and no partial result is returned.
        """
        _check_inputs(requirements, architecture, files, test_report, review_report)
        working = [{"path": f["path"], "content": f["content"]} for f in files]
        updates = {}
        for path in revision_targets(working, test_report, review_report, architecture):
            # Later files see the earlier fixes (e.g. a renamed HTML id).
            prompt = build_prompt(requirements, architecture, working, test_report, review_report,
                                  self.prompt_template, path=path)
            snapshot = [dict(f) for f in working]
            try:
                content = generate_file(
                    self.llm, prompt, path, allow_no_change=True,
                    check=lambda text, path=path, snapshot=snapshot: check_revision(
                        architecture, path, text, snapshot),
                )
            except FileGenerationError as exc:
                cause = exc.__cause__ if exc.__cause__ is not None else exc
                raise RevisionAgentError(f"Revision of {path} failed: {exc}") from cause
            if content is not None:
                updates[path] = content
                next(f for f in working if f["path"] == path)["content"] = content
        return apply_updates(files, updates)
