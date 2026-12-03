"""Reviewer Agent: reviews the generated app files and returns a review_report.

LLM contract: the agent receives any callable ``llm(prompt: str) -> str``.
It sends the full prompt as one string and expects the raw model text back.
Any exception raised by the callable is wrapped in ReviewerAgentError.

The review has two parts:

- the LLM reviews readability, requirement compliance, security and duplication;
- a few deterministic checks (``static_checks``) catch problems that must never be
  missed, whatever the model says: missing data-testid values from the architecture,
  user text written with innerHTML / insertAdjacentHTML / document.write, eval /
  new Function, and external scripts or stylesheets.

``approved`` is not taken from the model: it is false exactly when at least one issue
is "high" or "critical" (BLOCKING_SEVERITIES). Low/medium issues are reported but do not
send the app back to the Developer, so the revision loop is not spent on style notes.

The output is validated against the shared "review_report" schema in core.schemas.
"""

import json
import re
from pathlib import Path, PurePosixPath
from typing import Optional

from core.schemas import LLMCallable, SchemaValidationError, validate_output

DEFAULT_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "reviewer.txt"

_PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")

SEVERITIES = ("critical", "high", "medium", "low")
BLOCKING_SEVERITIES = frozenset({"high", "critical"})

# Words models often use instead of the four schema values.
_SEVERITY_ALIASES = {
    "blocker": "critical",
    "severe": "critical",
    "major": "high",
    "error": "high",
    "moderate": "medium",
    "warning": "medium",
    "minor": "low",
    "info": "low",
    "trivial": "low",
    "nit": "low",
}

_ISSUE_KEYS = ("severity", "category", "file", "description", "suggestion")


class ReviewerAgentError(Exception):
    """Raised when the review fails or the LLM output is invalid."""


def load_prompt_template(path: Path = DEFAULT_PROMPT_PATH) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReviewerAgentError(f"Cannot read prompt template {str(path)!r}: {exc}") from exc


def _json(value, field: str) -> str:
    try:
        return json.dumps(value, indent=2, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ReviewerAgentError(f"{field} cannot be serialized to JSON: {exc}") from exc


def _reject_duplicate_keys(pairs: list) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReviewerAgentError(f"LLM response JSON has a duplicate key: {key!r}")
        result[key] = value
    return result


def _check_files(files) -> list:
    try:
        return validate_output("files", files)
    except SchemaValidationError as exc:
        raise ReviewerAgentError(f"files do not match the files schema: {exc}") from exc


def _format_files(files: list) -> str:
    blocks = []
    for f in files:
        blocks.append(f"=== FILE: {f['path']} ===\n{f['content']}\n=== END FILE: {f['path']} ===")
    return "\n\n".join(blocks) or "(no files)"


def build_prompt(requirements: dict, architecture: dict, files: list, template: Optional[str] = None) -> str:
    if not isinstance(requirements, dict):
        raise ReviewerAgentError("requirements must be a JSON object (dict).")
    if not isinstance(architecture, dict):
        raise ReviewerAgentError("architecture must be a JSON object (dict).")
    files = _check_files(files)
    if template is None:
        template = load_prompt_template()
    values = {
        "REQUIREMENTS": _json(requirements, "requirements"),
        "ARCHITECTURE": _json(architecture, "architecture"),
        "FILES": _format_files(files),
    }
    # Single pass: marker-like text inside the inserted values (e.g. file contents) is left unchanged.
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


# --- Deterministic checks -------------------------------------------------------

_FUNCTION_RE = re.compile(r"function\s+([A-Za-z_$][\w$]*)\s*\(|([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:function\b|\([^)]*\)\s*=>)")
_HTML_SINK_RE = re.compile(r"\.(innerHTML|outerHTML)\s*\+?=\s*(.+)")
_HTML_CALL_RE = re.compile(r"\.insertAdjacentHTML\s*\(|\bdocument\.write(?:ln)?\s*\(")
_PLAIN_LITERAL_RE = re.compile(r"""^(?:'[^'\\]*'|"[^"\\]*"|`[^`$\\]*`)\s*;?$""")
_EVAL_RE = re.compile(r"\beval\s*\(|\bnew\s+Function\s*\(")
_EXTERNAL_RE = re.compile(r"""<(?:script|link)\b[^>]*\b(?:src|href)\s*=\s*["']?\s*(?:https?:)?//""", re.IGNORECASE)


def _suffix(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).suffix.lower()


def _script_lines(f: dict):
    """Yield (line_number, line) for JavaScript: whole .js files and HTML lines (inline scripts, handlers)."""
    if _suffix(f["path"]) in (".js", ".html", ".htm"):
        for n, line in enumerate(f["content"].splitlines(), start=1):
            yield n, line


def _location(lines: list, index: int) -> str:
    """Name of the closest function defined above line ``index`` (0-based), plus the line number."""
    for line in reversed(lines[: index + 1]):
        m = _FUNCTION_RE.search(line)
        if m:
            return f"{m.group(1) or m.group(2)}(), line {index + 1}"
    return f"line {index + 1}"


def _has_test_id(content: str, test_id: str) -> bool:
    tid = re.escape(test_id)
    return re.search(
        rf"""data-testid["']?\s*[=,]\s*["'`]{tid}["'`]|dataset\.testid\s*=\s*["'`]{tid}["'`]""", content
    ) is not None


def _file_for_missing_test_id(files: list, test_id: str) -> str:
    """Best guess of where the element lives: the HTML file if it has id=test_id, else JS that builds elements."""
    for f in files:
        if _suffix(f["path"]) in (".html", ".htm") and re.search(rf"""\bid\s*=\s*["']{re.escape(test_id)}["']""", f["content"]):
            return f["path"]
    for f in files:
        if _suffix(f["path"]) == ".js" and "createElement" in f["content"]:
            return f["path"]
    for f in files:
        if f["path"] == "index.html":
            return f["path"]
    return files[0]["path"]


def static_checks(files: list, architecture: dict) -> list:
    """Rule-based findings. Each issue has the review_report issue fields (no id) plus a ``_key``
    ("a|b" alternatives) used to skip it when the LLM already reported the same problem."""
    files = _check_files(files)
    issues = []
    if not files:
        return issues

    test_ids = architecture.get("test_ids") if isinstance(architecture, dict) else None
    if isinstance(test_ids, dict):
        all_content = "\n".join(f["content"] for f in files)
        for name, tid in test_ids.items():
            if isinstance(tid, str) and tid and not _has_test_id(all_content, tid):
                issues.append({
                    "severity": "high",
                    "category": "requirements",
                    "file": _file_for_missing_test_id(files, tid),
                    "location": f"{name} element",
                    "description": f"No element has data-testid=\"{tid}\" ({name}), which the architecture requires; "
                                   "the QA tests that use it will fail.",
                    "suggestion": f"Add data-testid=\"{tid}\" to the {name} element "
                                  "(in the HTML, or with setAttribute where JavaScript creates it).",
                    "_key": tid,
                })

    for f in files:
        lines = f["content"].splitlines()
        for n, line in _script_lines(f):
            idx = n - 1
            m = _HTML_SINK_RE.search(line)
            if m and not _PLAIN_LITERAL_RE.match(m.group(2).strip()):
                issues.append({
                    "severity": "high",
                    "category": "security",
                    "file": f["path"],
                    "location": _location(lines, idx),
                    "description": f"A non-constant value is written with {m.group(1)}, so user text such as "
                                   "'<img src=x onerror=alert(1)>' can run as code (XSS).",
                    "suggestion": "Use textContent (or createElement + textContent) for user-provided text.",
                    "_key": m.group(1),
                })
            elif _HTML_CALL_RE.search(line):
                issues.append({
                    "severity": "high",
                    "category": "security",
                    "file": f["path"],
                    "location": _location(lines, idx),
                    "description": "HTML is built from strings with insertAdjacentHTML or document.write, "
                                   "which allows XSS if any part comes from the user.",
                    "suggestion": "Create the elements with createElement and set their text with textContent.",
                    "_key": "insertAdjacentHTML" if "insertAdjacentHTML" in line else "document.write",
                })
            if _EVAL_RE.search(line):
                issues.append({
                    "severity": "critical",
                    "category": "security",
                    "file": f["path"],
                    "location": _location(lines, idx),
                    "description": "eval / new Function runs strings as code; with user input this is code injection.",
                    "suggestion": "Remove eval / new Function and use normal functions or JSON.parse for data.",
                    "_key": "eval" if "eval" in line else "new function",
                })
        if _suffix(f["path"]) in (".html", ".htm"):
            for idx, line in enumerate(lines):
                if _EXTERNAL_RE.search(line):
                    issues.append({
                        "severity": "medium",
                        "category": "requirements",
                        "file": f["path"],
                        "location": f"line {idx + 1}",
                        "description": "The page loads a script or stylesheet from another site; the app must use "
                                       "only its own files (no CDN, works offline).",
                        "suggestion": "Remove the external link and use plain HTML/CSS/JavaScript in the project files.",
                        "_key": "external|cdn",
                    })
    return issues


# --- LLM response ------------------------------------------------------------------

def _normalize_severity(value, prefix: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReviewerAgentError(f"{prefix}.severity must be a non-empty string.")
    sev = value.strip().lower()
    sev = _SEVERITY_ALIASES.get(sev, sev)
    if sev not in SEVERITIES:
        raise ReviewerAgentError(f"{prefix}.severity {value!r} must be one of: low, medium, high, critical.")
    return sev


def _normalize_path(value, prefix: str, known_paths: set) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ReviewerAgentError(f"{prefix}.file must be a non-empty string.")
    path = value.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if path not in known_paths:
        raise ReviewerAgentError(f"{prefix}.file {value!r} is not one of the reviewed files: {sorted(known_paths)}")
    return path


def _parse_issue(entry, index: int, known_paths: set) -> dict:
    prefix = f"issues[{index}]"
    if not isinstance(entry, dict):
        raise ReviewerAgentError(f"{prefix} must be an object.")
    for key in _ISSUE_KEYS:
        if key not in entry:
            raise ReviewerAgentError(f"{prefix} is missing the {key!r} field.")
    for key in ("category", "description", "suggestion"):
        if not isinstance(entry[key], str) or not entry[key].strip():
            raise ReviewerAgentError(f"{prefix}.{key} must be a non-empty string.")
    location = entry.get("location")
    if location is not None and not isinstance(location, str):
        raise ReviewerAgentError(f"{prefix}.location must be a string or null.")
    return {
        "severity": _normalize_severity(entry["severity"], prefix),
        "category": entry["category"].strip().lower(),
        "file": _normalize_path(entry["file"], prefix, known_paths),
        "location": location.strip() if location and location.strip() else None,
        "description": entry["description"].strip(),
        "suggestion": entry["suggestion"].strip(),
    }


def _already_reported(static_issue: dict, llm_issues: list) -> bool:
    keys = static_issue["_key"].lower().split("|")
    for issue in llm_issues:
        if issue["file"] != static_issue["file"] and static_issue["category"] != "requirements":
            continue
        text = f"{issue['description']} {issue['location'] or ''} {issue['suggestion']}".lower()
        if any(key in text for key in keys):
            return True
    return False


def build_report(llm_issues: list, extra_issues: list = ()) -> dict:
    """Merge LLM and rule-based issues, sort by severity, number them RV-1.., set approved."""
    merged = list(llm_issues) + [
        {k: v for k, v in issue.items() if k != "_key"}
        for issue in extra_issues
        if not _already_reported(issue, llm_issues)
    ]
    rank = {sev: i for i, sev in enumerate(SEVERITIES)}
    merged.sort(key=lambda issue: rank[issue["severity"]])  # stable: keeps the model's order within a level
    issues = [dict({"id": f"RV-{i}"}, **issue) for i, issue in enumerate(merged, start=1)]
    report = {
        "approved": not any(issue["severity"] in BLOCKING_SEVERITIES for issue in issues),
        "issues": issues,
    }
    try:
        return validate_output("review_report", report)
    except SchemaValidationError as exc:  # pragma: no cover - guarded by the checks above
        raise ReviewerAgentError(f"review does not match the review_report schema: {exc}") from exc


def parse_response(raw: str, files: list) -> list:
    """Parse and check the LLM output. Returns the normalized issue list (no ids yet)."""
    files = _check_files(files)
    if not isinstance(raw, str):
        raise ReviewerAgentError(f"LLM response must be a string, got {type(raw).__name__}.")
    try:
        data = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise ReviewerAgentError(f"LLM response is not valid JSON: {exc}") from exc
    except RecursionError as exc:
        raise ReviewerAgentError("LLM response JSON is nested too deeply.") from exc

    if not isinstance(data, dict):
        raise ReviewerAgentError("LLM response must be a JSON object with an 'issues' key.")
    if "issues" not in data:
        raise ReviewerAgentError("LLM response is missing the 'issues' key.")
    if not isinstance(data["issues"], list):
        raise ReviewerAgentError("'issues' must be a list.")
    if "approved" in data and not isinstance(data["approved"], bool):
        raise ReviewerAgentError("'approved' must be true or false.")

    known_paths = {f["path"] for f in files}
    issues = [_parse_issue(entry, i, known_paths) for i, entry in enumerate(data["issues"])]

    seen = set()
    unique = []
    for issue in issues:
        sig = (issue["file"], issue["location"], issue["description"])
        if sig not in seen:
            seen.add(sig)
            unique.append(issue)
    return unique


class ReviewerAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None, run_static_checks: bool = True):
        self.llm = llm
        self.prompt_template = prompt_template
        self.run_static_checks = run_static_checks

    def run(self, requirements: dict, architecture: dict, files: list) -> dict:
        """Review the files. Returns a validated review_report; does not change any file."""
        prompt = build_prompt(requirements, architecture, files, self.prompt_template)
        try:
            raw = self.llm(prompt)
        except Exception as exc:
            raise ReviewerAgentError(f"LLM call failed: {exc}") from exc
        llm_issues = parse_response(raw, files)
        extra = static_checks(files, architecture) if self.run_static_checks else []
        return build_report(llm_issues, extra)
