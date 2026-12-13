"""Reviewer Agent: reviews the generated app files and returns a review_report.

LLM contract: the agent receives any callable ``llm(prompt: str) -> str``.
It sends the full prompt as one string and expects the raw model text back.
Any exception raised by the callable is wrapped in ReviewerAgentError.

The review is done file by file, so large apps do not have to fit in one prompt:

- one LLM call per file, in HTML -> CSS -> JS order (then any other file), and in the
  Architect's file order within each type (``review_order``). Each prompt has the full
  text of that one file plus a short index of the other files (ids, data-testids,
  classes, selectors, linked files, functions), so cross-file problems such as an
  HTML id that the JavaScript selects under another name can still be found;
- a few deterministic checks (``static_checks``) catch problems that must never be
  missed, whatever the model says: missing data-testid values from the architecture,
  user text written with innerHTML / insertAdjacentHTML / document.write, eval /
  new Function, external scripts or stylesheets, local files that an HTML page links
  but that do not exist, and ids that the JavaScript looks up but no file defines.

Every issue has ``paths``: the files that must change to fix it. One path for a
single-file issue, several for a cross-file issue (e.g. ["index.html", "app.js"]),
and an empty list for a general issue that no file can be pointed to for. ``file``
stays as before (the main file) so older readers of the report keep working.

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


# --- Review order and the index of the other files --------------------------------

_TYPE_RANK = {".html": 0, ".htm": 0, ".css": 1, ".js": 2, ".mjs": 2}
_INDEX_LIMIT = 40  # names listed per kind and file, so the index stays small for big apps


def review_order(paths: list, architecture: Optional[dict] = None) -> list:
    """Paths sorted HTML -> CSS -> JS -> other. Within a type, the Architect's ``files``
    order (its planned dependency order) comes first, then the given order."""
    planned = []
    if isinstance(architecture, dict) and isinstance(architecture.get("files"), list):
        planned = [f.get("path") for f in architecture["files"] if isinstance(f, dict)]
    position = {path: i for i, path in enumerate(planned)}
    given = {path: i for i, path in enumerate(paths)}
    return sorted(paths, key=lambda p: (_TYPE_RANK.get(_suffix(p), 3), position.get(p, len(planned)), given[p]))


_HTML_ID_RE = re.compile(r"""(?<![\w-])id\s*=\s*["']([^"'$`{}]+)["']""", re.IGNORECASE)
_HTML_TESTID_RE = re.compile(r"""\bdata-testid\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_HTML_CLASS_RE = re.compile(r"""\bclass\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_HTML_LINK_RE = re.compile(r"""<(?:script|link|a|img|iframe)\b[^>]*\b(?:src|href)\s*=\s*["']([^"'#?]+)""", re.IGNORECASE)
_CSS_SELECTOR_RE = re.compile(r"([^{}@;]+)\{")
_JS_GET_ID_RE = re.compile(r"""getElementById\(\s*["'`]([\w-]+)["'`]\s*\)""")
_JS_SELECTOR_RE = re.compile(r"""querySelector(?:All)?\(\s*["'`]([^"'`]+)["'`]\s*\)""")
_JS_SETS_ID_RE = re.compile(r"""\.id\s*=\s*["'`]([\w-]+)["'`]|setAttribute\(\s*["'`]id["'`]\s*,\s*["'`]([\w-]+)["'`]""")
_JS_IMPORT_RE = re.compile(r"""\bimport\b[^'"`]*["'`](\.{1,2}/[^"'`]+)["'`]""")


def _unique(values) -> list:
    seen, result = set(), []
    for value in values:
        value = value.strip()
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _short(values: list) -> str:
    values = _unique(values)
    more = len(values) - _INDEX_LIMIT
    return ", ".join(values[:_INDEX_LIMIT]) + (f", ... (+{more} more)" if more > 0 else "")


def _file_summary(f: dict) -> str:
    """A few lines naming what other files may depend on in ``f``."""
    content, kind = f["content"], _suffix(f["path"])
    parts = []
    if kind in (".html", ".htm"):
        parts.append(("ids", _HTML_ID_RE.findall(content)))
        parts.append(("data-testids", _HTML_TESTID_RE.findall(content)))
        parts.append(("classes", [c for group in _HTML_CLASS_RE.findall(content) for c in group.split()]))
        parts.append(("links", _HTML_LINK_RE.findall(content)))
    elif kind == ".css":
        css = re.sub(r"/\*.*?\*/", " ", content, flags=re.DOTALL)
        groups = [m.group(1) for m in _CSS_SELECTOR_RE.finditer(css)
                  if m.start() == 0 or css[m.start() - 1] != "@"]  # skip @media / @keyframes headers
        selectors = [" ".join(sel.split()) for group in groups for sel in group.split(",")]
        parts.append(("selectors", [sel for sel in selectors
                                    if sel not in ("from", "to") and not sel.endswith("%")]))
    elif kind in (".js", ".mjs"):
        looked_up = ["#" + i for i in _JS_GET_ID_RE.findall(content)] + _JS_SELECTOR_RE.findall(content)
        parts.append(("looks up", looked_up))
        parts.append(("sets ids", [a or b for a, b in _JS_SETS_ID_RE.findall(content)]))
        parts.append(("functions", [a or b for a, b in _FUNCTION_RE.findall(content)]))
        parts.append(("imports", _JS_IMPORT_RE.findall(content)))
    lines = [f"- {f['path']} ({len(content.splitlines())} lines)"]
    lines += [f"    {label}: {_short(values)}" for label, values in parts if _unique(values)]
    return "\n".join(lines)


def build_index(files: list, exclude: Optional[str] = None) -> str:
    """Short index of every file except ``exclude`` (the file under review)."""
    lines = [_file_summary(f) for f in files if f["path"] != exclude]
    return "\n".join(lines) or "(no other files)"


def _format_file(f: dict) -> str:
    return f"=== FILE: {f['path']} ===\n{f['content']}\n=== END FILE: {f['path']} ==="


def build_prompt(requirements: dict, architecture: dict, files: list, path: str,
                 template: Optional[str] = None) -> str:
    """Prompt for reviewing the one file ``path`` of ``files``."""
    if not isinstance(requirements, dict):
        raise ReviewerAgentError("requirements must be a JSON object (dict).")
    if not isinstance(architecture, dict):
        raise ReviewerAgentError("architecture must be a JSON object (dict).")
    files = _check_files(files)
    target = next((f for f in files if f["path"] == path), None)
    if target is None:
        raise ReviewerAgentError(f"{path!r} is not one of the files: {[f['path'] for f in files]}")
    if template is None:
        template = load_prompt_template()
    values = {
        "REQUIREMENTS": _json(requirements, "requirements"),
        "ARCHITECTURE": _json(architecture, "architecture"),
        "FILE_PATH": path,
        "FILE": _format_file(target),
        "OTHER_FILES": build_index(files, exclude=path),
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
                    "paths": [_file_for_missing_test_id(files, tid)],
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
                    "paths": [f["path"]],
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
                    "paths": [f["path"]],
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
                    "paths": [f["path"]],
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
                        "paths": [f["path"]],
                        "location": f"line {idx + 1}",
                        "description": "The page loads a script or stylesheet from another site; the app must use "
                                       "only its own files (no CDN, works offline).",
                        "suggestion": "Remove the external link and use plain HTML/CSS/JavaScript in the project files.",
                        "_key": "external|cdn",
                    })
    issues.extend(_cross_file_checks(files))
    return issues


def _html_pages_using(files: list, script_path: str) -> list:
    """HTML files that load ``script_path`` with <script src>; index.html (or the first page) if none does."""
    pages = [f for f in files if _suffix(f["path"]) in (".html", ".htm")]
    name = PurePosixPath(script_path).name
    using = [f["path"] for f in pages
             if any(PurePosixPath(link).name == name for link in _HTML_LINK_RE.findall(f["content"]))]
    if using:
        return using
    entry = [f["path"] for f in pages if f["path"] == "index.html"] or [f["path"] for f in pages[:1]]
    return entry


def _resolve(from_path: str, link: str) -> str:
    """Path of ``link`` relative to the file ``from_path`` (posix, normalized; '' if it leaves the app)."""
    parts = []
    for part in (PurePosixPath(from_path).parent / link.strip()).parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not parts:
                return ""
            parts.pop()
        else:
            parts.append(part)
    return "/".join(parts)


_LINKED_CODE_SUFFIXES = (".html", ".htm", ".css", ".js", ".mjs")


def _cross_file_checks(files: list) -> list:
    """Problems between files: a page links a local file that does not exist, or the
    JavaScript looks up an element id that no HTML or JavaScript defines."""
    issues = []
    known = {f["path"] for f in files}
    for f in files:
        if _suffix(f["path"]) not in (".html", ".htm"):
            continue
        for link in _unique(_HTML_LINK_RE.findall(f["content"])):
            if re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", link, re.IGNORECASE):
                continue  # external or data:/mailto: links; external ones are reported above
            target = _resolve(f["path"], link)
            if _suffix(target) not in _LINKED_CODE_SUFFIXES:
                continue  # images, icons, fonts: a missing one does not break the app
            if target and target not in known:
                issues.append({
                    "severity": "high",
                    "category": "correctness",
                    "file": f["path"],
                    "paths": [f["path"]],
                    "location": link,
                    "description": f"The page links {link!r}, but the app has no such file, so it fails to load.",
                    "suggestion": f"Point the link to an existing file ({', '.join(sorted(known))}) "
                                  "or remove it.",
                    "_key": link.lower(),
                })

    defined = set()
    for f in files:
        defined.update(_HTML_ID_RE.findall(f["content"]))  # also ids inside JS template strings
        defined.update(a or b for a, b in _JS_SETS_ID_RE.findall(f["content"]))
    for f in files:
        if _suffix(f["path"]) not in (".js", ".mjs"):
            continue
        looked_up = _JS_GET_ID_RE.findall(f["content"])
        looked_up += [sel[1:] for sel in _JS_SELECTOR_RE.findall(f["content"])
                      if re.fullmatch(r"#[\w-]+", sel.strip())]
        pages = _html_pages_using(files, f["path"])
        for element_id in _unique(looked_up):
            if element_id in defined:
                continue
            issues.append({
                "severity": "high",
                "category": "correctness",
                "file": f["path"],
                "paths": [f["path"]] + pages,
                "location": f"#{element_id}",
                "description": f"The JavaScript looks up the element id {element_id!r}, but no HTML element has "
                               "that id, so the lookup returns null and the code that uses it fails.",
                "suggestion": f"Use the id that the HTML defines, or add id=\"{element_id}\" to the right "
                              f"element in {', '.join(pages) or 'the HTML'}.",
                "_key": element_id.lower(),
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
    field = prefix if prefix.endswith(".paths") else f"{prefix}.file"
    if not isinstance(value, str) or not value.strip():
        raise ReviewerAgentError(f"{field} must be a non-empty string.")
    path = value.strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    if path not in known_paths:
        raise ReviewerAgentError(f"{field} {value!r} is not one of the reviewed files: {sorted(known_paths)}")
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
    file = _normalize_path(entry["file"], prefix, known_paths)
    paths = entry.get("paths")
    if paths is None:
        paths = [file]  # older answers without "paths": a single-file issue
    elif not isinstance(paths, list):
        raise ReviewerAgentError(f"{prefix}.paths must be a list of file paths.")
    elif paths:
        # The main file comes first, then the other files, each once.
        paths = _unique([file] + [_normalize_path(p, f"{prefix}.paths", known_paths) for p in paths])
    return {
        "severity": _normalize_severity(entry["severity"], prefix),
        "category": entry["category"].strip().lower(),
        "file": file,
        "paths": paths,
        "location": location.strip() if location and location.strip() else None,
        "description": entry["description"].strip(),
        "suggestion": entry["suggestion"].strip(),
    }


def _already_reported(static_issue: dict, llm_issues: list) -> bool:
    keys = static_issue["_key"].lower().split("|")
    for issue in llm_issues:
        same_file = static_issue["file"] == issue["file"] or static_issue["file"] in issue.get("paths", ())
        if not same_file and static_issue["category"] != "requirements":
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
    return _deduplicate(issues)


def _deduplicate(issues: list) -> list:
    """Drop repeats: same file, location and description, or a general issue (no paths)
    with the same description, which per-file reviews tend to report once per file."""
    seen = set()
    unique = []
    for issue in issues:
        if issue.get("paths") == []:
            sig = ("", None, " ".join(issue["description"].lower().split()))
        else:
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
        """Review the files one by one. Returns a validated review_report; does not change any file."""
        files = _check_files(files)
        if not files:
            raise ReviewerAgentError("There are no files to review.")
        llm_issues = []
        for path in review_order([f["path"] for f in files], architecture):
            prompt = build_prompt(requirements, architecture, files, path, self.prompt_template)
            try:
                raw = self.llm(prompt)
            except Exception as exc:
                raise ReviewerAgentError(f"LLM call failed while reviewing {path}: {exc}") from exc
            try:
                llm_issues.extend(parse_response(raw, files))
            except ReviewerAgentError as exc:
                raise ReviewerAgentError(f"Review of {path}: {exc}") from exc
        extra = static_checks(files, architecture) if self.run_static_checks else []
        return build_report(_deduplicate(llm_issues), extra)
