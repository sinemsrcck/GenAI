"""Developer Agent: generates web app files from requirements and architecture.

Every planned file is written by its own LLM call as raw code (see agents/file_generation.py), in the
order HTML, JavaScript, CSS, so that each file can use the names of the files before it. Between agents
nothing changes: ``run`` returns the full list of {"path", "content"} dicts in the planned order.

``run`` can also build one feature at a time on top of the files of the previous features. Which files
that touches is decided in agents/build_plan.py, without an LLM call.

LLM contract: any callable ``llm(prompt: str) -> str``. Its exceptions are wrapped in DeveloperAgentError.

Output retry: an invalid, cut-off or inconsistent file is requested once more, quoting the problem. The
other files are not generated again. A failed LLM call (connection, quota, provider error) is not retried,
except for an answer cut off at the token limit, which uses that same single retry.
"""

import json
import re
from pathlib import Path
from typing import Optional

from agents.build_plan import BuildPlan, BuildPlanError, check_file, make_plan, style_findings
from agents.file_generation import (
    FileGenerationError,
    LLMCallable,
    build_context,
    dependencies,
    file_interface,
    file_kind,
    generate_file,
    output_instructions,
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


def _plan(requirements: dict, architecture: dict, files: Optional[list] = None, feature: Optional[str] = None) -> BuildPlan:
    try:
        return make_plan(requirements, architecture, files, feature)
    except BuildPlanError as exc:
        raise DeveloperAgentError(str(exc)) from (exc.__cause__ or exc)


# --- Prompt ---------------------------------------------------------------------------

def _linking_rule(plan: BuildPlan, page: str) -> str:
    def of(kind, own):
        files = [p for p in own.get(page, []) if p in plan.available]
        planned = [p for p in plan.available if file_kind(p) == kind]
        # Files that name no page, or, if the plan assigns nothing to this page, all of them.
        return files, [p for p in planned if p in plan.loose] or ([] if files else planned)

    kinds = {file_kind(p) for p in plan.order}
    rules = []
    for kind, own, name, tag, inline in (
            ("css", plan.styles, "stylesheets", '<link rel="stylesheet" href="...">', "CSS in a <style> element"),
            ("js", plan.scripts, "scripts", '<script src="..."></script> at the end of the body',
             "JavaScript in a <script> element")):
        files, maybe = of(kind, own)
        if kind not in kinds:
            rules.append(f"No {'CSS' if kind == 'css' else 'JavaScript'} file is planned: put the {inline} in this file.")
            continue
        if files:
            rules.append(f"Load these {name} with {tag}, in this order: {', '.join(files)}.")
        if maybe:
            rules.append(f"Load {'also ' if files else ''}the planned {name} this page needs with {tag}: {', '.join(maybe)}.")
    return " ".join(rules) + " Use relative paths and load nothing else."


def _page_rule(plan: BuildPlan, page: str) -> str:
    """Title and test ids of one page of an app with several pages."""
    if len(plan.html) < 2 or page not in plan.page_ids:
        return ""
    title = next((p.get("title") for p in plan.architecture["pages"] if p.get("path") == page), None)
    ids = [t for t in plan.page_ids[page] if t in plan.required]
    lines = [f"This page{f' ({title})' if title else ''}:"]
    if ids:
        lines.append(f"- When it is finished, it has these data-testid values, in its markup or created by its scripts: "
                     f"{', '.join(ids)}.")
    lines.append("- It may link to every .html file in ARCHITECTURE.files, also to one that is not written yet.")
    return "\n".join(lines) + "\n\n"


def _test_id_rule(plan: BuildPlan, path: str, current: dict) -> str:
    names = {value: name for name, value in plan.test_ids.items()}
    open_code = [p for p in plan.pending(path) if file_kind(p) in ("html", "js")]
    groups = []
    for page in (plan.pages_with(path, current) if len(plan.html) > 1 else []):
        missing = plan.missing(page, current, [t for t in plan.page_ids[page] if t in plan.required])
        groups.append((f" on {page}", missing, not plan.open_scripts(page, path)))
    if not groups:
        groups = [("", plan.missing(None, current, plan.required), not open_code)]
    blocks = []
    for where, missing, is_last in groups:
        if missing:
            duty = ("This is the last code file for them: create these elements and set their data-testid here"
                    if is_last else "Set those whose elements are created by this file")
            blocks.append(f"- Not set yet{where} (name: data-testid value). {duty}:\n"
                          + "\n".join(f"  - {names[t]}: {t}" for t in missing))
    return "\n".join(blocks) or \
        "- Every planned data-testid is already set. Keep setting the planned value on elements you create."


def _feature_task(plan: BuildPlan, path: str, current: dict) -> str:
    """The extra instructions of an incremental run; empty when the whole app is built at once."""
    feature = plan.feature
    if feature is None:
        return ""
    title = lambda f: f"{f['id']} {f.get('title', '')}".strip()  # noqa: E731
    done, later = plan.features[:plan.index], plan.features[plan.index + 1:]
    lines = ["INCREMENTAL BUILD", f"The app is built feature by feature. Build only this feature now: {title(feature)} "
                                  f"(criteria {', '.join(feature['criteria'])})."]
    if done:
        lines.append(f"- Already built, must keep working exactly as before: {'; '.join(map(title, done))}.")
    if later:
        lines.append(f"- Built later, do not build or prepare them now: {'; '.join(map(title, later))}. "
                     "Their data-testid values are not needed yet.")
    if path not in plan.previous:
        return "\n".join(lines) + f"\n- {path} does not exist yet: write it for the features built so far.\n\n"
    lines += [
        f"- {path} exists (see CURRENT VERSION). Change only what this feature needs and keep everything else: features, "
        "element ids, class names, data-testid values, function names and parameters, the storage key and the format of "
        "saved data.",
        "- Also keep the content of existing data: its records, texts, values and their order. If it contradicts data "
        "that REQUIREMENTS state explicitly, REQUIREMENTS win. Still add, change or remove data where REQUIREMENTS ask "
        "for it.",
        "- Return the complete file, not only the changed part. If this feature needs no change here, say so as "
        "described in OUTPUT FORMAT.",
    ]
    if file_kind(path) == "html":
        missing = plan.missing(path if path in plan.page_ids else None, current, [
            t for t in plan.page_ids.get(path, plan.required) if t in plan.required])
        if missing:
            lines.append(f"- These data-testid values do not exist yet: {', '.join(missing)}. Add the elements that belong "
                         "into the markup of this page; its scripts create the others afterwards.")
    if file_kind(path) == "css":
        used = set().union(*(file_interface(p, c).classes for p, c in current.items() if file_kind(p) != "css"))
        styled = set().union(*(file_interface(p, c).classes for p, c in current.items() if file_kind(p) == "css"))
        lines.append("- Keep the existing design: palette, custom properties, fonts and shapes. Style what is new, and "
                     "adapt existing components where the criteria of this feature change their appearance or states. "
                     f"Used classes without a rule so far: {', '.join(sorted(used - styled)) or 'none'}.")
        unstyled = plan.unstyled(path, current)
        if unstyled:
            lines.append(f"- Scripts create or switch these elements and states, but no stylesheet styles them yet: "
                         f"{', '.join(unstyled)}. Write rules for those that are visible, even if nothing else changes "
                         "here. Skip only those that are mere JavaScript hooks or need no style of their own.")
    return "\n".join(lines) + f"\n\nCURRENT VERSION OF {path}:\n{current[path]}\n\n"


def _scoped_requirements(plan: BuildPlan) -> dict:
    """Requirements for the prompt: without the criteria of later features."""
    if plan.feature is None:
        return plan.requirements
    features = plan.features[:plan.index + 1]
    criteria = {c for f in features for c in f["criteria"]}
    return dict(plan.requirements, features=features,
                acceptance_criteria=[c for c in plan.requirements["acceptance_criteria"] if c["id"] in criteria])


def _build_prompt(plan: BuildPlan, path: str, current: dict, template: Optional[str], allow_no_change: bool) -> str:
    files = [{"path": p, "content": c} for p, c in current.items()]
    # A page also contains the code of every file type that has no file of its own in the plan.
    kind, kinds = file_kind(path), {file_kind(p) for p in plan.order}
    parts = [kind] + [k for k in ("js", "css") if kind == "html" and k not in kinds]
    classes = sorted(set().union(*(file_interface(p, c).classes for p, c in current.items() if file_kind(p) != "css")))
    values = {
        "LINKING": _linking_rule(plan, path),
        "PAGE": _page_rule(plan, path),
        "TEST_IDS": _test_id_rule(plan, path, current),
        "USED_CLASSES": ", ".join(classes) or "(those of this file)",
    }
    rules = [_fill(load_prompt_template(PROMPTS_DIR / f"developer_{part}.txt"), values).strip()
             for part in parts if part != "other"]
    return _fill(load_prompt_template() if template is None else template, {
        "FILE_PATH": path,
        "FEATURE_TASK": _feature_task(plan, path, current),
        "REQUIREMENTS": _json(_scoped_requirements(plan), "requirements"),
        "ARCHITECTURE": _json(plan.architecture, "architecture"),
        "CONTEXT": build_context(path, files, dependencies(plan.planned)[path]),
        "FILE_RULES": "\n\n".join(rules) or "Write the content that ARCHITECTURE.files describes for this file.",
        "OUTPUT_FORMAT": output_instructions(path, allow_no_change),
    })


def build_prompt(requirements: dict, architecture: dict, path: str, files: list = (),
                 template: Optional[str] = None) -> str:
    """The prompt that writes ``path`` when the whole app is built; ``files`` are the files before it."""
    plan = _plan(requirements, architecture)
    if path not in plan.order:
        raise DeveloperAgentError(f"File not in architecture plan: {path!r}")
    return _build_prompt(plan, path, {f["path"]: f["content"] for f in files}, template, False)


# --- Agent ------------------------------------------------------------------------------

class DeveloperAgent:
    def __init__(self, llm: LLMCallable, prompt_template: Optional[str] = None):
        self.llm = llm
        self.prompt_template = prompt_template

    def run(
        self,
        requirements: dict,
        architecture: dict,
        *,
        files: Optional[list] = None,
        feature: Optional[str] = None,
    ) -> list:
        """Generate the app, or one feature of it. Returns {"path", "content"} dicts in the planned order.

        - ``run(requirements, architecture)`` builds every planned file.
        - ``feature`` is the id of one entry of ``requirements["features"]``: only that feature is built, on
          top of ``files``, the result of the previous feature (None or [] for the first one). Always pass
          the full requirements and the same architecture.

        The result contains all files that exist so far; files this feature does not need are returned
        unchanged. After the last feature every planned file and every data-testid exists. Nothing is
        written to disk and the input is not changed. Invalid input is rejected before any LLM call.

        The checks for earlier features are static (test ids, element ids, functions). They do not prove
        that earlier features still behave correctly: run their browser tests after every feature.
        """
        plan = _plan(requirements, architecture, files, feature)
        current, changed, completed = dict(plan.previous), set(), []
        for path in plan.targets:
            exists = path in plan.previous
            if exists and file_kind(path) == "css" and not plan.needs_style(path, changed, current):
                continue

            def check(content, path=path):
                return check_file(plan, path, content, current)

            # "No change" is no option while this file still has to provide something.
            allow_no_change = exists and not plan.must_change(path, current)
            prompt = _build_prompt(plan, path, current, self.prompt_template, allow_no_change)
            try:
                content = generate_file(self.llm, prompt, path, check=check, allow_no_change=allow_no_change,
                                        check_no_change=lambda path=path: style_findings(plan, path, current))
            except FileGenerationError as exc:
                cause = exc.__cause__ if exc.__cause__ is not None else exc
                raise DeveloperAgentError(str(exc), failed_path=path, completed_files=completed) from cause
            if content is not None and content != current.get(path):
                current[path] = content
                changed.add(path)
            completed.append({"path": path, "content": current[path]})
        self._verify(plan, current)
        return [{"path": f["path"], "content": current[f["path"]]} for f in plan.planned if f["path"] in current]

    @staticmethod
    def _verify(plan: BuildPlan, current: dict) -> None:
        """Final check of the whole run, independent of the per-file checks."""
        absent = [p for p in plan.order if p not in current] if plan.is_last else []
        if absent:
            raise DeveloperAgentError(f"Planned files were not generated: {', '.join(absent)}")
        missing = plan.missing(None, current, plan.required)
        pages = {p: plan.missing(p, current, [t for t in ids if t in plan.required])
                 for p, ids in plan.page_ids.items() if len(plan.html) > 1 and p in current}
        problems = ([f"missing everywhere: {', '.join(missing)}"] if missing else []) \
            + [f"missing on {p}: {', '.join(ids)}" for p, ids in pages.items() if ids]
        if problems:
            raise DeveloperAgentError(f"Required data-testid values are missing. {'; '.join(problems)}")
