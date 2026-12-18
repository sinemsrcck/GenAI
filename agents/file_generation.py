"""Shared raw-code generation: one LLM call writes one file. Used by the Developer, usable by Revision.

The model answers with raw code between two marker lines, so no JSON escaping is involved:

    <<<FILE app.js>>>
    ...code...
    <<<END FILE app.js>>>

A missing end marker means the answer was cut off. Output is validated, never repaired.

Typical use:

    prompt = my_prompt + output_instructions(path)
    content = generate_file(llm, prompt, path, check=my_check)

``generate_file`` asks the model again at most once, also when core/llm.py reports that the answer hit
the output token limit. Other failed LLM calls are not retried here, that is the job of core/llm.py.
Nothing in this module writes to disk.
"""

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import PurePosixPath, PureWindowsPath
from typing import Callable, Iterable, Optional

from core import llm as shared_llm

LLMCallable = Callable[[str], str]

MAX_CONTEXT_CHARS = 60_000
_MAX_ERROR_CHARS = 1500

_logger = logging.getLogger(__name__)
_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


class FileGenerationError(Exception):
    """A file could not be generated: unsafe path, failed LLM call or unusable output."""


class FileOutputError(FileGenerationError):
    """The model's answer is not a valid single-file answer. ``truncated``: it was cut off."""

    def __init__(self, message: str, truncated: bool = False):
        super().__init__(message)
        self.truncated = truncated


@dataclass(frozen=True)
class Finding:
    """A problem in valid output. ``required`` ones must be fixed; the others are only likely problems.

    ``minor`` ones count less than any other finding when two versions of a file are compared.
    """

    message: str
    required: bool = False
    minor: bool = False


# --- Paths -------------------------------------------------------------------

def check_path(path: str, name: str) -> None:
    """Reject paths that are unsafe on Windows or POSIX. ``name`` names the path in error messages."""
    _check_utf8(path, name)
    if "\x00" in path:
        raise FileGenerationError(f"{name} contains a NUL character: {path!r}")
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).anchor:
        raise FileGenerationError(f"{name} is an absolute path: {path!r}")
    if ":" in path:
        raise FileGenerationError(f"{name} contains ':' (NTFS alternate data stream): {path!r}")
    parts = re.split(r"[\\/]", path)
    if ".." in parts:
        raise FileGenerationError(f"{name} contains path traversal ('..'): {path!r}")
    for part in parts:
        if part in ("", "."):
            continue
        if part[-1] in " .":
            raise FileGenerationError(f"{name} has a path component ending with a space or dot: {path!r}")
        if part.split(".")[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            raise FileGenerationError(f"{name} uses a reserved Windows device name: {path!r}")


def _check_utf8(text: str, name: str) -> None:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise FileOutputError(f"{name} is not valid UTF-8 text.") from exc


def normalize_path(path: str) -> str:
    """'./js\\app.js' -> 'js/app.js', to compare paths that name the same file."""
    return str(PurePosixPath(path.replace("\\", "/")))


def file_kind(path: str) -> str:
    """'html', 'js', 'css' or 'other'."""
    suffix = PurePosixPath(normalize_path(path)).suffix.lower()
    return {".html": "html", ".htm": "html", ".js": "js", ".mjs": "js", ".css": "css"}.get(suffix, "other")


# --- Raw output format ---------------------------------------------------------

_ANSWER = re.compile(r"\A<<<FILE ([^\r\n]+)>>>[ \t]*\r?\n(.*?)\r?\n?<<<END FILE ([^\r\n]+)>>>\Z", re.DOTALL)
_MARKER_LINE = re.compile(r"^<<<(?:END FILE|FILE|NO CHANGE) [^\r\n]+>>>[ \t]*\r?$", re.MULTILINE)


def output_instructions(path: str, allow_no_change: bool = False) -> str:
    """The output format section of a prompt. Kept next to the parser so the two cannot drift apart."""
    text = f"""OUTPUT FORMAT
Return only the complete raw content of {path} between these two marker lines, each on its own line:
<<<FILE {path}>>>
<<<END FILE {path}>>>
Write nothing before the first marker or after the last one. No JSON, no escaping, no Markdown code fences, no explanations.
The last marker is mandatory: it shows that the file is complete."""
    if allow_no_change:
        text += f"\nIf this file needs no change, return only this line instead:\n<<<NO CHANGE {path}>>>"
    return text


def parse_file_output(raw: str, path: str, allow_no_change: bool = False) -> Optional[str]:
    """Return the file content from the model's answer, or None for an allowed NO CHANGE answer.

    Raises FileOutputError. The content is returned exactly as written; nothing is repaired.
    """
    if not isinstance(raw, str):
        raise FileOutputError(f"LLM response must be a string, got {type(raw).__name__}.")
    text = raw.strip()
    if not text:
        raise FileOutputError("LLM response is empty.")
    if allow_no_change and text == f"<<<NO CHANGE {path}>>>":
        return None

    match = _ANSWER.match(text)
    if match is None:
        if not text.startswith("<<<FILE "):
            hint = " It looks like JSON; raw code was requested (is JSON mode on?)." if text[0] in "{[" else ""
            raise FileOutputError(f"The answer must start with the line <<<FILE {path}>>>.{hint}")
        if f"<<<END FILE {path}>>>" in text:
            raise FileOutputError(f"There is text after the line <<<END FILE {path}>>>.")
        raise FileOutputError(
            f"The answer was cut off after {len(text)} characters: the line <<<END FILE {path}>>> is missing.",
            truncated=True,
        )
    first, content, last = match.groups()
    for found in (first, last):
        if found != path:
            raise FileOutputError(f"Wrong file: expected {path!r}, got {found!r}.")
    if _MARKER_LINE.search(content):
        raise FileOutputError(f"The answer must contain only {path!r}, but it has more marker lines inside.")
    if not content.strip():
        raise FileOutputError(f"File content is empty: {path!r}")
    _check_utf8(content, f"File content of {path!r}")
    if content.lstrip().startswith("```"):
        raise FileOutputError(f"File content of {path!r} is wrapped in a Markdown code fence.")
    if file_kind(path) != "other" and _is_json_object(content):
        raise FileOutputError(f"File content of {path!r} is a JSON object, not code.")
    return content


def _is_json_object(text: str) -> bool:
    if not text.lstrip().startswith("{"):
        return False
    try:
        return isinstance(json.loads(text), dict)
    except (ValueError, RecursionError):
        return False


# --- One file, at most one retry ----------------------------------------------------

def generate_file(
    llm: LLMCallable,
    prompt: str,
    path: str,
    *,
    check: Optional[Callable[[str], Iterable[Finding]]] = None,
    allow_no_change: bool = False,
    check_no_change: Optional[Callable[[], list]] = None,
) -> Optional[str]:
    """Generate ``path`` with one LLM call, plus at most one retry. Returns the content.

    The retry happens when the answer is invalid or when ``check(content)`` returns findings. After it:
    - no usable answer, or a ``required`` finding is still there: FileGenerationError;
    - only other findings are left: the better version is returned and the findings are logged.

    An answer that was cut off (no end marker, or LLMTruncatedResponseError) is an invalid answer: it
    uses this same retry, with a request for shorter code.

    Returns None only for a NO CHANGE answer with ``allow_no_change=True``: the caller keeps its old file.
    NO CHANGE as the retry's answer keeps a first version that has no required findings instead. An LLM
    call that fails is never retried here; its exception is kept as ``__cause__``.

    ``check_no_change()`` returns open points of the old file. With it, a first NO CHANGE answer uses the
    same single retry to ask about them. These points never fail the file: the old one stays usable.
    """
    usable = []  # (rank, content, findings) of answers without required findings; content None = the old file
    problems = []

    for attempt in (1, 2):
        try:
            content = parse_file_output(_call(llm, prompt), path, allow_no_change)
        except FileOutputError as exc:
            problems.append(str(exc))
            retry_prompt = _retry_prompt(prompt, [str(exc)], truncated=exc.truncated)
            last_error = exc
        except FileGenerationError as exc:
            if usable:
                _logger.warning("%s: retry failed (%s); keeping the first version.", path, exc)
                break
            if problems:
                raise FileGenerationError(
                    f"{exc} (during the retry; first attempt: {problems[0]})") from exc.__cause__
            raise
        else:
            if content is None:
                if usable:
                    break  # "no change" to the first version, not to the old file
                if problems and last_error is None:
                    _logger.warning("%s: the retry answered NO CHANGE; the rejected version is dropped: %s",
                                    path, problems[0])
                    return None
                findings = list(check_no_change()) if check_no_change is not None else []
            else:
                findings = list(check(content)) if check is not None else []
            if not findings:
                return content
            if content is None or not any(f.required for f in findings):
                usable.append((_rank(findings), content, findings))
            messages = [f.message for f in findings]
            problems.append("; ".join(messages))
            retry_prompt = _no_change_retry_prompt(prompt, messages) if content is None else _retry_prompt(
                prompt, messages, previous=content, path=path, allow_no_change=allow_no_change)
            last_error = None
        if attempt == 1:
            prompt = retry_prompt

    if usable:
        # Fewest findings wins; on a tie the later version.
        _, content, findings = min(reversed(usable), key=lambda item: item[0])
        _logger.warning("%s: %s with %d unconfirmed finding(s): %s", path,
                        "existing file kept" if content is None else "accepted", len(findings),
                        "; ".join(f.message for f in findings))
        return content
    if last_error is not None and isinstance(last_error.__cause__, shared_llm.LLMTruncatedResponseError):
        last_error = last_error.__cause__  # callers classify the failure by its cause
    raise FileGenerationError(
        f"{path}: output was still invalid after one retry: {problems[1]} (first attempt: {problems[0]})"
    ) from last_error


def _rank(findings: list) -> tuple:
    """Sorts versions of a file: first by likely defects, then by minor findings."""
    minor = sum(f.minor for f in findings)
    return len(findings) - minor, minor


def _call(llm: LLMCallable, prompt: str) -> str:
    try:
        with shared_llm.text_mode():  # JSON mode off for this call only
            return llm(prompt)
    except shared_llm.LLMTruncatedResponseError as exc:
        raise FileOutputError(f"The answer was cut off: {exc}", truncated=True) from exc
    except Exception as exc:
        raise FileGenerationError(f"LLM call failed: {exc}") from exc


def _retry_prompt(prompt: str, problems: list, *, truncated: bool = False,
                  previous: Optional[str] = None, path: str = "", allow_no_change: bool = False) -> str:
    listed = "\n".join(f"- {p}" for p in problems)
    if len(listed) > _MAX_ERROR_CHARS:
        listed = listed[:_MAX_ERROR_CHARS] + "..."
    parts = [prompt]
    if previous is not None:
        parts.append(f"YOUR PREVIOUS VERSION OF {path}:\n{previous}")
    parts.append(f"YOUR PREVIOUS RESPONSE WAS REJECTED:\n{listed}")
    if truncated:
        parts.append("Write the same file again, clearly shorter so that it fits: no comments, shared helpers instead "
                     "of repeated blocks, grouped CSS selectors. Keep every feature, data-testid and safety rule, and "
                     "keep fixed data complete: every item and value, in the same order.")
    elif previous is not None:
        parts.append("Fix these problems and keep everything else as it is.")
        if allow_no_change:
            parts.append("If you answer NO CHANGE now, your previous version is kept, unless it still has a required "
                         "problem (such as a removed data-testid); then it is rejected.")
    parts.append("Answer again with the complete file, from the first marker line to the last one, "
                 "following every rule above.")
    return "\n\n".join(parts)


def _no_change_retry_prompt(prompt: str, problems: list) -> str:
    listed = "\n".join(f"- {p}" for p in problems)
    if len(listed) > _MAX_ERROR_CHARS:
        listed = listed[:_MAX_ERROR_CHARS] + "..."
    return "\n\n".join([
        prompt,
        f"YOU ANSWERED NO CHANGE, BUT THESE POINTS ARE STILL OPEN:\n{listed}",
        "Check each point. If any of them needs a change in this file, answer with the complete file, from the first "
        "marker line to the last one, and keep everything else as it is. If none does, answer NO CHANGE again; the "
        "existing file is then kept.",
    ])


# --- What a file offers to and needs from other files -------------------------------------

@dataclass
class FileInterface:
    """Names found in one file. HTML is parsed; JavaScript and CSS are only scanned with patterns."""

    ids: set = field(default_factory=set)
    classes: set = field(default_factory=set)  # used (HTML, JS) or styled (CSS)
    test_ids: set = field(default_factory=set)
    scripts: list = field(default_factory=list)
    stylesheets: list = field(default_factory=list)
    id_lookups: set = field(default_factory=set)
    functions: list = field(default_factory=list)


class _HtmlScanner(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found = FileInterface()
        self.inline_js = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if a.get("id"):
            self.found.ids.add(a["id"])
        if a.get("data-testid"):
            self.found.test_ids.add(a["data-testid"])
        self.found.classes.update(a.get("class", "").split())
        if tag == "script":
            if a.get("src"):
                self.found.scripts.append(a["src"])
            self._in_script = True
        elif tag == "link" and "stylesheet" in a.get("rel", "").lower().split() and a.get("href"):
            self.found.stylesheets.append(a["href"])

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False

    def handle_data(self, data):
        if self._in_script:
            self.inline_js.append(data)


_Q = r"\\?[\"'`]"  # a quote, possibly escaped inside a longer string
_NAME = r"([\w-]+)"
_JS_TEST_ID = re.compile(rf"data-testid(?:{_Q})?\]?\s*[=,:]\s*{_Q}{_NAME}{_Q}|dataset\.testid\s*=\s*{_Q}{_NAME}{_Q}")
_JS_ID = re.compile(rf"\.id\s*=\s*{_Q}{_NAME}{_Q}|{_Q}id{_Q}\s*,\s*{_Q}{_NAME}{_Q}|\bid\s*[=:]\s*{_Q}{_NAME}{_Q}")
_JS_LOOKUP = re.compile(rf"getElementById\(\s*{_Q}{_NAME}{_Q}\s*\)|querySelector\(\s*{_Q}#{_NAME}{_Q}\s*\)")
_JS_CLASS = re.compile(rf"className\s*\+?=\s*{_Q}([^\"'`$]*)|{_Q}class{_Q}\s*,\s*{_Q}([^\"'`$]*)|\bclass={_Q}([^\"'`$]*)")
_JS_CLASS_LIST = re.compile(r"classList\.(add|remove|toggle|replace)\(([^)]*)\)")
_JS_COMPARED = re.compile(rf"[=!]==?\s*{_Q}[^\"'`\n]*{_Q}|{_Q}[^\"'`\n]*{_Q}\s*[=!]==?")
_JS_FUNCTION = re.compile(r"^ {0,4}(?:export\s+)?(?:async\s+)?function\s+([\w$]+\s*\([^)\n]*\))", re.MULTILINE)
# A test id that is built from parts cannot be followed by these patterns.
_JS_BUILT_TEST_ID = re.compile(
    rf"(?:dataset\.testid\s*=|data-testid{_Q}\s*,)[^;\n]*(?:\$\{{|\+)|data-testid={_Q}[^\"'`\n]*\$\{{")
# Calls that only read or style an element: a test id value found only here was not set.
_JS_READ_ONLY = re.compile(r"(?:getElementById|getElementsByClassName|querySelector(?:All)?|closest|matches|"
                           r"classList\.\w+)\([^)]*\)|className\s*\+?=\s*[^;\n]*")


def _switched_classes(code: str, methods: Iterable[str] = ("add", "remove", "toggle", "replace")) -> set:
    """Classes passed to classList calls. Values that are only compared ("view !== 'quiz'") are no classes."""
    names = set()
    for method, args in _JS_CLASS_LIST.findall(code):
        if method in methods:
            args = _JS_COMPARED.sub(" ", args)
            # The second argument of toggle() is a condition.
            names.update(re.findall(r"[\"'`]([\w-]+)[\"'`]", args.split(",")[0] if method == "toggle" else args))
    return names


def _scan_js(code: str, found: FileInterface) -> None:
    for pattern, target in ((_JS_TEST_ID, found.test_ids), (_JS_ID, found.ids), (_JS_LOOKUP, found.id_lookups)):
        target.update(g for m in pattern.finditer(code) for g in m.groups() if g)
    for m in _JS_CLASS.finditer(code):
        found.classes.update(" ".join(g for g in m.groups() if g).replace("\\", " ").split())
    found.classes.update(_switched_classes(code))
    found.functions.extend(_JS_FUNCTION.findall(code))


def _scan_html(content: str) -> _HtmlScanner:
    scanner = _HtmlScanner()
    scanner.feed(content)
    scanner.close()
    return scanner


def file_interface(path: str, content: str) -> FileInterface:
    """The ids, classes, test ids, links and functions of a file."""
    kind = file_kind(path)
    if kind == "html":
        scanner = _scan_html(content)
        _scan_js("\n".join(scanner.inline_js), scanner.found)
        return scanner.found
    found = FileInterface()
    if kind == "js":
        _scan_js(content, found)
    elif kind == "css":
        selectors = re.sub(r"/\*.*?\*/|\{[^{}]*\}", " ", content, flags=re.DOTALL)
        found.classes.update(re.findall(r"\.([A-Za-z_][\w-]*)", selectors))
    return found


def script_text(path: str, content: str) -> str:
    if file_kind(path) == "js":
        return content
    return "\n".join(_scan_html(content).inline_js) if file_kind(path) == "html" else ""


def style_text(path: str, content: str) -> str:
    """The CSS of a stylesheet, or of the <style> elements of a page."""
    if file_kind(path) == "css":
        return content
    return "\n".join(re.findall(r"<style\b[^>]*>(.*?)</style>", content, re.DOTALL | re.IGNORECASE)) \
        if file_kind(path) == "html" else ""


# --- Consistency checks ---------------------------------------------------------------------

def test_id_status(files: list, test_ids: Iterable[str]) -> dict:
    """Map each planned data-testid value to 'present', 'uncertain' or 'missing' over all ``files``.

    'uncertain': the value is not set in a form this scan understands, but the code may still set it
    (passed to a helper function, or built from parts). Only 'missing' is a definite problem.
    """
    present = set()
    for f in files:
        present |= file_interface(f["path"], f["content"]).test_ids
    code = "\n".join(script_text(f["path"], f["content"]) for f in files)
    built = _JS_BUILT_TEST_ID.search(code) is not None
    setting_code = _JS_READ_ONLY.sub(" ", code)
    status = {}
    for value in test_ids:
        if value in present:
            status[value] = "present"
        elif built or re.search(rf"[\"'`]{re.escape(value)}[\"'`]", setting_code):
            status[value] = "uncertain"
        else:
            status[value] = "missing"
    return status


test_id_status.__test__ = False  # not a pytest test


def test_id_findings(files: list, test_ids: Iterable[str]) -> list:
    """A required Finding for every planned data-testid that no file sets."""
    return [Finding(f'No element gets data-testid="{value}", which the architecture requires. '
                    "Set it as one literal string.", required=True)
            for value, state in test_id_status(files, test_ids).items() if state == "missing"]


test_id_findings.__test__ = False


def _resolve(page: str, link: str) -> Optional[str]:
    """Project path of a link used in ``page``; None if it is external or leaves the project."""
    if re.match(r"(?:[a-z][a-z0-9+.-]*:|//)", link, re.IGNORECASE):
        return None
    parts = [] if link.startswith("/") else list(PurePosixPath(normalize_path(page)).parent.parts)
    for part in re.split(r"[?#]", link)[0].split("/"):
        if part == "..":
            if not parts:
                return None
            parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def loaded_files(path: str, content: str) -> set:
    """Normalized project paths of the scripts and stylesheets an HTML page loads."""
    found = file_interface(path, content)
    return {p for p in (_resolve(path, link) for link in found.scripts + found.stylesheets) if p}


def link_findings(path: str, content: str, planned_paths: Iterable[str]) -> list:
    """Findings for scripts and stylesheets of one HTML page that are not planned project files."""
    planned = {normalize_path(p) for p in planned_paths}
    found = file_interface(path, content)
    return [Finding(f"{path} loads {link!r}, which is not a file of this project.")
            for link in found.scripts + found.stylesheets if _resolve(path, link) not in planned]


def unused_file_findings(files: list, planned_paths: Iterable[str]) -> list:
    """Findings for planned CSS/JS files that no page loads. Call it once all HTML pages exist."""
    pages = [f for f in files if file_kind(f["path"]) == "html"]
    loaded = set().union(*(loaded_files(f["path"], f["content"]) for f in pages)) if pages else set()
    modules = any(re.search(r"type\s*=\s*[\"']?module", f["content"]) for f in pages)
    kinds = {"css"} if modules else {"css", "js"}  # a module may be imported by another script
    return [Finding(f"No page loads {p!r}. Link it where it is needed.") for p in planned_paths
            if file_kind(p) in kinds and normalize_path(p) not in loaded]


def id_lookup_findings(path: str, content: str, files: list) -> list:
    """Findings for element ids that ``path`` looks up but that no file seems to define."""
    defined = set()
    for f in [f for f in files if f["path"] != path] + [{"path": path, "content": content}]:
        defined |= file_interface(f["path"], f["content"]).ids
    missing = sorted(file_interface(path, content).id_lookups - defined)
    return [Finding(f"{path} looks up the element id {i!r}, but no file defines it.") for i in missing]


# --- Order and context ------------------------------------------------------------------------

_KIND_ORDER = {"html": 0, "js": 1, "other": 2, "css": 3}


def dependencies(planned_files: list) -> dict:
    """{path: [paths]} from ``depends_on`` in architecture.files (PlannedFile in core/schemas.py).

    The field is optional (default: no dependencies). The schema only accepts exact paths of other
    planned files. For callers that pass unvalidated entries, unknown paths and self references are
    ignored here instead of raising.
    """
    known = {normalize_path(f["path"]): f["path"] for f in planned_files}
    result = {}
    for f in planned_files:
        wanted = f.get("depends_on")
        names = [known.get(normalize_path(p)) for p in wanted if isinstance(p, str) and p] \
            if isinstance(wanted, list) else []
        result[f["path"]] = [p for p in dict.fromkeys(names) if p and p != f["path"]]
    return result


def generation_order(planned_files: list) -> list:
    """Paths in generation order: HTML, then JavaScript, then other files, then CSS.

    Scripts need the page's ids, and styles need the class names of both, so this order always wins.
    ``depends_on`` orders files of the same kind; a cycle falls back to the planned order.
    """
    depends = dependencies(planned_files)
    paths = [f["path"] for f in planned_files]
    waiting = sorted(paths, key=lambda p: (_KIND_ORDER[file_kind(p)], normalize_path(p) != "index.html"))
    order = []
    while waiting:
        ready = next((p for p in waiting if file_kind(p) == file_kind(waiting[0]) and
                      not any(d in waiting and file_kind(d) == file_kind(p) for d in depends[p])), waiting[0])
        waiting.remove(ready)
        order.append(ready)
    return order


def _summary(path: str, content: str) -> str:
    found = file_interface(path, content)
    lines = []
    for label, values in (("element ids", sorted(found.ids)), ("classes", sorted(found.classes)),
                          ("data-testid values", sorted(found.test_ids)),
                          ("ids it looks up", sorted(found.id_lookups)), ("functions", found.functions)):
        if values:
            lines.append(f"{label}: {', '.join(values)}")
    return "\n".join(lines) or "(no shared names found)"


_JS_CREATED = re.compile(r"([\w$]+)\s*=\s*document\.createElement\(\s*[\"'`]([\w-]+)[\"'`]\s*\)")
_JS_MARKUP = re.compile(rf"<([a-z][\w-]*)\b[^<>]*?\bclass={_Q}([^\"'`$\\]+)")
_JS_SELECTOR = re.compile(r"(?:querySelector(?:All)?|closest|matches)\(\s*([\"'`])(.+?)\1\s*\)")
_JS_ATTRIBUTE = re.compile(r"setAttribute\(\s*[\"'`]((?:aria|data)-[\w-]+|hidden|disabled)[\"'`]")


def _style_interface(code: str) -> str:
    """What a stylesheet needs to know about a script, instead of its code."""
    elements = {}  # "li.task.done", in order of appearance
    created = list(_JS_CREATED.finditer(code))
    for i, m in enumerate(created):
        name, tag = m.groups()
        # The statements about this variable, up to where its name is used for a new element.
        end = next((n.start() for n in created[i + 1:] if n.group(1) == name), len(code))
        own = re.findall(rf"(?<![\w$.]){re.escape(name)}\.(?:className\s*\+?=|classList\.add\(|"
                         rf"setAttribute\(\s*[\"'`]class[\"'`]\s*,)[^;\n]*", code[m.end():end])
        classes = [c for text in own for literal in re.findall(r"[\"'`]([^\"'`$]*)[\"'`$]", text)
                   for c in literal.split() if re.fullmatch(r"[A-Za-z_][\w-]*", c) and c != "class"]
        elements[".".join([tag, *dict.fromkeys(classes)])] = None
    for tag, classes in _JS_MARKUP.findall(code):
        elements[".".join([tag, *classes.split()])] = None
    switched = _switched_classes(code)
    attributes = set(_JS_ATTRIBUTE.findall(code)) - {"data-testid"}
    attributes |= {a for a in ("hidden", "disabled") if re.search(rf"\.{a}\s*=[^=]", code)}
    lines = []
    for label, values in (("elements it creates", elements), ("classes it switches", sorted(switched)),
                          ("attributes it sets", sorted(attributes)),
                          ("selectors it uses", sorted({s for _, s in _JS_SELECTOR.findall(code)})),
                          ("inline styles it sets", sorted(set(re.findall(r"\.style\.(\w+)\s*=", code))))):
        if values:
            lines.append(f"{label}: {', '.join(values)}")
    return "\n".join(lines)


# --- Elements and states without a style ---------------------------------------------------------

# Text elements look right with the style they inherit; controls never do.
_TEXT_TAGS = {"a", "abbr", "b", "br", "caption", "code", "em", "h1", "h2", "h3", "h4", "h5", "h6", "i", "label", "legend",
              "mark", "option", "p", "small", "span", "strong", "sub", "sup", "time"}
_CONTROL_TAGS = {"button", "input", "select", "textarea"}
_JS_ASSIGNED_CLASS = r"(?:className\s*\+?=|classList\.add\(|setAttribute\(\s*[\"'`]class[\"'`]\s*,)[^;\n]*"
_JS_INSERT = re.compile(r"(?<![\w$.])([\w$]+)\.(?:append|appendChild|prepend|insertBefore|replaceChildren)\(([^;\n]*)")
_VISIBLE_STYLE = re.compile(r"(?:^|;)\s*(?:background|border|padding|margin|box-shadow|display|gap|grid|flex)[\w-]*\s*:"
                            r"\s*([^;]+)")
_RESET_VALUE = re.compile(r"(?:(?:0(?:px|r?em|%)?|none|inherit|initial|unset|revert|transparent|auto)\s*)+(?:!important)?\s*")


def _tag_styles(css: str) -> set:
    """Tags that get a visible base style from a rule such as ``li { ... }`` or ``.list li { ... }``.

    Not enough are: one state or pseudo-element (``button:hover``), a rule for some screens only (@media),
    and a rule that only resets defaults (``button { font: inherit }``).
    """
    tags = set()
    for context, selector, body in _css_rules(css):
        if any(c.startswith(("@media", "@container", "@keyframes", "@-")) for c in context) \
                or all(_RESET_VALUE.fullmatch(v) for v in _VISIBLE_STYLE.findall(body)):
            continue
        selector = re.sub(r":not\([^()]*\)", "", selector)
        selector = re.sub(r":(?:is|where)\(([^()]*)\)", r"\1", selector)
        for part in selector.split(","):
            last = re.split(r"[\s>+~]+", part.strip())[-1]
            if re.fullmatch(r"[a-z][a-z0-9]*", last):
                tags.add(last)
    return tags


def _class_targets(css: str) -> set:
    """(tag, id, classes) of the element that each selector with a class styles: its last part.

    ``.list .row.done:hover`` styles an element with both row and done, not the list. Whether the element
    really is inside the list is unknown here, so the parts before the last one are ignored.
    """
    targets = set()
    for context, selector, _ in _css_rules(css):
        parent = ""
        for part in [c for c in context if not c.startswith("@")] + [selector]:  # nested rules: "&.done"
            parent = part.replace("&", f":is({parent})") if parent else part
        waiting = [re.sub(r"\[[^\]]*\]", "", parent)]
        while waiting:
            text = waiting.pop()
            call = re.search(r":([\w-]+)\(([^()]*)\)", text)
            if call:  # :is(.a, .b) stands for each of them; :not(...), :nth-child(...) name no class of the element
                options = call.group(2).split(",") if call.group(1) in ("is", "where") else [""]
                waiting += [text[:call.start()] + option.strip() + text[call.end():] for option in options]
                continue
            for part in text.split(","):
                last = re.split(r"[\s>+~]+", part.strip())[-1]
                classes = frozenset(re.findall(r"\.([A-Za-z_][\w-]*)", last))
                if classes:
                    tag, element_id = re.match(r"[A-Za-z][\w-]*", last), re.search(r"#([\w-]+)", last)
                    targets.add((tag.group().lower() if tag else "", element_id.group(1) if element_id else "", classes))
    return targets


def _is_styled(tag: str, element_id: str, classes: list, targets: set) -> bool:
    """Whether one of the ``targets`` fits the element, which needs all classes of that selector part."""
    built = tuple(c for c in classes if c[-1] in "-_")  # "badge-" + kind: any .badge-... may be the one
    return any(t in ("", tag) and i in ("", element_id) and all(c in classes or (built and c.startswith(built)) for c in wanted)
               for t, i, wanted in targets)


def _dynamic_elements(code: str):
    """Yield (tag, classes, element id, nested) for elements with a literal class that a script creates.

    ``nested``: it is put into another created element with a class, which carries the look of the group.
    """
    created = []
    matches = list(_JS_CREATED.finditer(code))
    for i, m in enumerate(matches):
        name, tag = m.groups()
        end = next((n.start() for n in matches[i + 1:] if n.group(1) == name), len(code))
        own = code[m.end():end]
        text = "\n".join(re.findall(rf"(?<![\w$.]){re.escape(name)}\.{_JS_ASSIGNED_CLASS}", own))
        text = re.sub(r"setAttribute\(\s*[\"'`]class[\"'`]\s*,", " ", _JS_COMPARED.sub(" ", text))
        classes = [c for literal in re.findall(r"[\"'`]([^\"'`$]*)[\"'`$]", text) for c in literal.split()
                   if re.fullmatch(r"[A-Za-z_][\w-]*", c)]
        ids = re.findall(rf"(?<![\w$.]){re.escape(name)}\.id\s*=\s*{_Q}{_NAME}{_Q}", own)
        created.append((m.start(), end, name, tag, list(dict.fromkeys(classes)), ids[0] if ids else ""))
    for start, end, name, tag, classes, element_id in created:
        if classes:
            parents = [(start + m.start(), m.group(1)) for m in _JS_INSERT.finditer(code[start:end])
                       if re.search(rf"(?<![\w$.]){re.escape(name)}(?![\w$])", m.group(2))]
            nested = any(c[2] == parent and c[0] < at < c[1] and c[4] for at, parent in parents for c in created)
            yield tag, classes, element_id, nested
    for m in _JS_MARKUP.finditer(code):
        element_id = re.search(rf"\bid={_Q}{_NAME}{_Q}", code[m.start():code.find(">", m.start()) + 1])
        outer = re.search(r"[\"'`]\s*$", code[:m.start()][-200:]) is not None
        yield m.group(1), m.group(2).split(), element_id.group(1) if element_id else "", not outer


def unstyled_elements(scripts: Iterable[str], css: str) -> list:
    """Elements ("button.option") and states (".selected") that the ``scripts`` use and ``css`` does not style.

    A cautious guess from names: a class without a rule is normal (hooks, semantic names), so only elements
    that get no style at all are listed, and no texts, nested wrappers, "js-" classes or built class names.
    A class that the script also looks up may be a mere hook; it only counts on a control.
    """
    styled = file_interface("all.css", css).classes
    css_ids = set(re.findall(r"#([A-Za-z_][\w-]*)", re.sub(r"/\*.*?\*/|\{[^{}]*\}", " ", css, flags=re.DOTALL)))
    tags, targets = _tag_styles(css), _class_targets(css)
    code = "\n".join(scripts)
    looked_up = {c for _, s in _JS_SELECTOR.findall(code) for c in re.findall(r"\.([A-Za-z_][\w-]*)", s)}
    looked_up |= {c for names in re.findall(rf"(?:classList\.contains|getElementsByClassName)\(\s*{_Q}([^\"'`]*)", code)
                  for c in names.split()}
    found, listed = {}, set()

    def may_need_style(name):
        return not name.startswith("js-") and name[-1] not in "-_"

    for script in scripts:
        for tag, classes, element_id, nested in _dynamic_elements(script):
            control = tag in _CONTROL_TAGS
            if tag in tags or element_id in css_ids or (not control and (nested or tag in _TEXT_TAGS)):
                continue
            # Not just any rule with one of its names: ".count.correct" does not style an "item correct".
            if _is_styled(tag, element_id, classes, targets):
                continue
            names = [c for c in classes if may_need_style(c)]
            if names and (control or not set(names) <= looked_up):
                found[".".join([tag, *names])] = None
                listed.update(names)
    for script in scripts:
        for name in sorted(_switched_classes(script, ("add", "toggle", "replace"))):
            if may_need_style(name) and name not in styled | looked_up | listed:
                found[f".{name}"] = None
    return list(found)


_MAX_DESIGN_CHARS = 4000
_CSS_SHAPE = re.compile(r"(?:^|;)\s*(font-family|border-radius|box-shadow)\s*:\s*([^;]+)")


def _css_rules(css: str):
    """Yield (enclosing at-rules, selector, declarations) for every plain rule."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    stack, text = [], ""
    for part in re.split(r"([{}])", css):
        if part == "{":
            stack.append(" ".join(text.rsplit(";", 1)[-1].split()))
        elif part == "}" and stack:
            selector = stack.pop()
            if not selector.startswith("@"):
                yield tuple(stack), selector, " ".join(text.split())
        text = "" if part in ("{", "}") else part


def _design_summary(path: str, css: str) -> str:
    """What another stylesheet needs to continue the design of ``css``, without its component rules."""
    blocks, shapes, used = [], Counter(), 0
    for context, selector, body in _css_rules(css):
        if any("keyframes" in c for c in context):
            continue
        is_base = not re.search(r"[.#]", selector)  # elements, :root, :focus-visible, ...
        rule = "".join(f"{c} {{ " for c in context) + f"{selector} {{ {body} }}" + " }" * len(context)
        if (is_base or re.search(r"(?:^|;)\s*--[\w-]+\s*:", body)) and used + len(rule) <= _MAX_DESIGN_CHARS:
            blocks.append(rule)
            used += len(rule)
        else:
            shapes.update((name, value.strip()) for name, value in _CSS_SHAPE.findall(body))
    for name in ("font-family", "border-radius", "box-shadow"):
        values = [value for (prop, value), _ in shapes.most_common() if prop == name][:3]
        if values:
            blocks.append(f"most used {name}: {' | '.join(values)}")
    if not blocks:
        return ""
    return (f"Continue this design: use these custom properties and values and add no new palette or fonts. If a page "
            f"loads your file without {path}, define the properties you need again with the same values.\n"
            + "\n".join(blocks))


def build_context(path: str, files: list, depends_on: Iterable[str] = (),
                  max_chars: int = MAX_CONTEXT_CHARS) -> str:
    """Describe the other ``files`` for the prompt that writes ``path``.

    Files that matter most for ``path`` are included in full while they fit in ``max_chars``;
    the rest is reduced to a list of names; for a stylesheet, other stylesheets also show their
    design (custom properties, base rules, common shapes), and scripts are always reduced to the
    elements, classes and selectors they use, even if ``depends_on`` names them. ``files`` may contain ``path`` itself; it is skipped.
    """
    kind, depends_on = file_kind(path), set(depends_on)
    others = [f for f in files if f["path"] != path]
    pages = [f for f in others if file_kind(f["path"]) == "html"]
    loading = [f["path"] for f in pages if normalize_path(path) in loaded_files(f["path"], f["content"])]

    def rank(f):
        """0 = needed, 1 = useful, None = names are enough."""
        other = file_kind(f["path"])
        if kind == "css" and other == "js":
            return None  # _style_interface says what a stylesheet needs
        if f["path"] in depends_on:
            return 0
        if kind == "html":  # the first page shows the shared header and navigation
            return 0 if pages and f["path"] == pages[0]["path"] else None
        if kind in ("js", "css") and other == "html":
            return 0 if f["path"] in loading or not loading else 1
        return 1 if kind == "js" and other == "js" else None

    full, used = set(), 0
    for f in sorted((f for f in others if rank(f) is not None), key=rank):
        if used + len(f["content"]) <= max_chars:
            full.add(f["path"])
            used += len(f["content"])
    blocks = []
    for f in others:
        if f["path"] in full:
            blocks.append(f"=== {f['path']} ===\n{f['content']}\n=== end of {f['path']} ===")
        else:
            summary = _summary(f["path"], f["content"])
            other = file_kind(f["path"])
            if kind == "css" and other == "js":
                summary = "\n".join(filter(None, (summary, _style_interface(f["content"]))))
            design = _design_summary(f["path"], f["content"]) if kind == other == "css" else ""
            blocks.append(f"=== {f['path']} ({'names and design' if design else 'names only'}) ===\n{summary}"
                          + (f"\n{design}" if design else ""))
    return "\n\n".join(blocks) or "(none yet)"
