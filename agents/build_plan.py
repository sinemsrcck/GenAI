"""Plans one Developer run: which files to write, and which data-testid values must exist afterwards.

Pure Python: no LLM call and no file access. A run either builds the whole app (``feature`` is None)
or one feature of ``requirements.features`` on top of the files of the previous features.

All checks here are static. They show that a data-testid, id or function still exists, not that the
app still behaves correctly; only the browser tests can show that.
"""

import re
from dataclasses import dataclass, field
from typing import Optional

from agents.file_generation import (
    FileGenerationError,
    Finding,
    check_path,
    dependencies,
    file_interface,
    file_kind,
    generation_order,
    id_lookup_findings,
    link_findings,
    loaded_files,
    normalize_path,
    script_text,
    style_text,
    test_id_findings,
    test_id_status,
    unstyled_elements,
    unused_file_findings,
)


class BuildPlanError(ValueError):
    """The input of a Developer run is invalid. Raised before any LLM call."""


# --- Input validation ---------------------------------------------------------------

def _safe_path(entry, name: str) -> str:
    path = entry.get("path") if isinstance(entry, dict) else None
    if not isinstance(path, str) or not path.strip():
        raise BuildPlanError(f"{name}.path must be a non-empty string.")
    try:
        check_path(path, f"{name}.path")
    except FileGenerationError as exc:
        raise BuildPlanError(str(exc)) from exc
    return path


def _planned_files(architecture) -> list:
    files = architecture.get("files") if isinstance(architecture, dict) else None
    if not isinstance(files, list) or not files:
        raise BuildPlanError("architecture.files must be a non-empty list.")
    seen = set()
    for i, entry in enumerate(files):
        path = _safe_path(entry, f"architecture.files[{i}]")
        if normalize_path(path) in seen:
            raise BuildPlanError(f"architecture.files lists {path!r} twice.")
        seen.add(normalize_path(path))
    return files


def _test_ids(architecture: dict) -> dict:
    test_ids = architecture.get("test_ids", {})
    if not isinstance(test_ids, dict) or not all(isinstance(v, str) for v in test_ids.values()):
        raise BuildPlanError("architecture.test_ids must be a JSON object (dict) with string values.")
    return test_ids


def _previous_files(files, planned: list) -> dict:
    """{path: content} of the files of earlier features."""
    if files is None:
        return {}
    if not isinstance(files, list):
        raise BuildPlanError("files must be a list of objects with 'path' and 'content'.")
    paths, result = {f["path"] for f in planned}, {}
    for i, entry in enumerate(files):
        path = _safe_path(entry, f"files[{i}]")
        content = entry.get("content")
        if not isinstance(content, str) or not content.strip():
            raise BuildPlanError(f"files[{i}].content must be a non-empty string.")
        try:
            content.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise BuildPlanError(f"files[{i}].content is not valid UTF-8 text.") from exc
        if path in result:
            raise BuildPlanError(f"files lists {path!r} twice.")
        if path not in paths:
            raise BuildPlanError(f"files[{i}].path is not in architecture.files: {path!r}. "
                                 "The architecture must stay the same for all features.")
        result[path] = content
    return result


def _features(requirements: dict, feature) -> tuple:
    """(features, index of ``feature``). Their criteria must be known acceptance criteria."""
    if not isinstance(feature, str) or not feature:
        raise BuildPlanError("feature must be a feature id such as 'F-1'.")
    features = requirements.get("features")
    if not isinstance(features, list) or not features:
        raise BuildPlanError(f"feature {feature!r} was given, but requirements.features is empty.")
    criteria = requirements.get("acceptance_criteria")
    known = {c.get("id") for c in criteria if isinstance(c, dict)} if isinstance(criteria, list) else set()
    ids = []
    for i, entry in enumerate(features):
        if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
            raise BuildPlanError(f"requirements.features[{i}].id must be a string.")
        refs = entry.get("criteria")
        if not isinstance(refs, list) or not refs or not all(isinstance(r, str) for r in refs):
            raise BuildPlanError(f"requirements.features[{i}].criteria must be a non-empty list of strings.")
        unknown = [r for r in refs if r not in known]
        if unknown:
            raise BuildPlanError(f"requirements.features[{i}].criteria: unknown acceptance criteria {unknown}.")
        if entry["id"] in ids:
            raise BuildPlanError(f"requirements.features lists {entry['id']!r} twice.")
        ids.append(entry["id"])
    if feature not in ids:
        raise BuildPlanError(f"Unknown feature {feature!r}; expected one of {ids}.")
    return features, ids.index(feature)


# --- Pages ------------------------------------------------------------------------------

def _page_test_ids(architecture: dict, html: list, all_ids: list) -> dict:
    """{page: its data-testid values}. A single page has them all; unlisted pages are left out."""
    if len(html) == 1:
        return {html[0]: all_ids}
    pages = architecture.get("pages")
    result = {}
    for page in pages if isinstance(pages, list) else []:
        if isinstance(page, dict) and page.get("path") in html and isinstance(page.get("test_ids", []), list):
            result[page["path"]] = [t for t in page.get("test_ids", []) if t in all_ids]
    return result


def _page_assets(planned: list, order: list, html: list, kind: str) -> tuple:
    """({page: its scripts or stylesheets, in load order}, [files that name no page])."""
    depends = dependencies(planned)
    assets = [p for p in order if file_kind(p) == kind]
    if len(html) == 1:
        return {html[0]: assets}, []
    result = {}
    for page in html:
        wanted, stack = set(), [p for p in assets if page in depends[p]]
        while stack:
            path = stack.pop()
            if path not in wanted:
                wanted.add(path)
                stack += [d for d in depends[path] if d in assets]
        result[page] = [p for p in assets if p in wanted]
    attached = {p for paths in result.values() for p in paths}
    return result, [p for p in assets if p not in attached]


# --- The plan ------------------------------------------------------------------------------

@dataclass
class BuildPlan:
    requirements: dict
    architecture: dict
    planned: list
    previous: dict  # {path: content} before this run
    test_ids: dict
    order: list = field(default_factory=list)  # all planned paths, in generation order
    html: list = field(default_factory=list)
    page_ids: dict = field(default_factory=dict)
    scripts: dict = field(default_factory=dict)
    styles: dict = field(default_factory=dict)
    loose: list = field(default_factory=list)  # scripts and stylesheets that name no page
    features: list = field(default_factory=list)
    index: int = -1  # of the current feature; -1 = whole app
    required: list = field(default_factory=list)  # data-testid values that must exist after this run
    targets: list = field(default_factory=list)  # paths to write or to offer for a change, in order
    always_style: bool = False  # stylesheets are candidates even if no other file changes

    @property
    def feature(self) -> Optional[dict]:
        return self.features[self.index] if self.index >= 0 else None

    @property
    def is_last(self) -> bool:
        return self.index < 0 or self.index == len(self.features) - 1

    @property
    def available(self) -> list:
        """Planned files that exist after this run."""
        return [p for p in self.order if p in self.previous or p in self.targets]

    def pending(self, path: str) -> list:
        """Targets that are written after ``path``."""
        return self.targets[self.targets.index(path) + 1:] if path in self.targets else []

    def open_scripts(self, page: str, path: str) -> list:
        """Files written after ``path`` that may still add elements to ``page``."""
        return [p for p in self.pending(path) if p == page or p in self.scripts.get(page, [])
                or (p in self.loose and file_kind(p) == "js")]

    def must_change(self, path: str, current: dict) -> bool:
        """Whether an existing file has to change in this run, so that "no change" is not an answer."""
        if any(f.required for f in check_file(self, path, current[path], current)):
            return True
        if file_kind(path) != "html":
            return False
        # Ids that several pages share (navigation) belong into the markup of each of them.
        on_pages = [t for ids in self.page_ids.values() for t in ids]
        shared = [t for t in self.page_ids.get(path, []) if t in self.required and on_pages.count(t) > 1]
        if shared and self.missing(path, current, shared):
            return True
        loaded = {p: loaded_files(p, c) for p, c in current.items() if file_kind(p) == "html"}
        own = self.scripts.get(path, []) + self.styles.get(path, [])
        return any(p not in self.previous and file_kind(p) in ("js", "css")
                   and ((p in own and normalize_path(p) not in loaded[path])
                        or (p in self.loose and not any(normalize_path(p) in links for links in loaded.values())))
                   for p in self.targets)

    def page_files(self, page: str, current: dict) -> list:
        """The page with the scripts it loads or is planned to load."""
        loaded = loaded_files(page, current[page])
        module = re.search(r"type\s*=\s*[\"']?module", current[page]) is not None  # may import any script
        own = set(self.scripts.get(page, []))
        return [{"path": p, "content": c} for p, c in current.items() if p == page or (
            file_kind(p) == "js" and (module or p in own or normalize_path(p) in loaded))]

    def missing(self, page: Optional[str], current: dict, ids: list) -> list:
        """The ``ids`` that definitely do not exist on ``page`` (None: anywhere in the app)."""
        files = _as_files(current) if page is None else self.page_files(page, current)
        return [i for i, state in test_id_status(files, ids).items() if state == "missing"]

    def pages_with(self, path: str, current: dict) -> list:
        """Existing pages that ``path`` belongs to (the page itself, or the pages of a script)."""
        current = {path: "", **current} if file_kind(path) == "js" else current
        return [p for p in self.page_ids if p in current
                and any(f["path"] == path for f in self.page_files(p, current))]

    def needs_style(self, path: str, changed: set, current: dict) -> bool:
        """Whether an existing stylesheet is offered for a change in this run.

        Not limited to new classes: a feature can also change how existing components look. So the model
        is asked whenever a file that the stylesheet serves has changed, or a criterion may be visual;
        it can answer that nothing needs to change.
        """
        if self.always_style or self.unstyled(path, current):
            return True
        pages = self.styled_pages(path, current)
        return any(f["path"] in changed for p in pages for f in self.page_files(p, current))

    def styled_pages(self, path: str, current: dict) -> list:
        """Existing pages that load the stylesheet ``path`` or are planned to load it."""
        return [p for p in self.html if p in current
                and (path in self.styles.get(p, []) or normalize_path(path) in loaded_files(p, current[p]))]

    def unstyled(self, path: str, current: dict) -> list:
        """Elements and states created by scripts that no stylesheet of the app styles yet.

        Of several stylesheets of a page, only the last one written in this run is asked, so that each
        missing style is reported once and after all other stylesheets had their turn.
        """
        if file_kind(path) != "css":
            return []
        later = {page for p in self.pending(path) if file_kind(p) == "css" for page in self.styled_pages(p, current)}
        pages = [p for p in self.styled_pages(path, current) if p not in later]
        scripts = {f["path"]: script_text(f["path"], f["content"]) for p in pages for f in self.page_files(p, current)}
        css = "\n".join(style_text(p, c) for p, c in current.items())
        return unstyled_elements([scripts[p] for p in current if scripts.get(p)], css)


def _as_files(current: dict) -> list:
    return [{"path": p, "content": c} for p, c in current.items()]


def make_plan(requirements: dict, architecture: dict, files: Optional[list] = None,
              feature: Optional[str] = None) -> BuildPlan:
    """Validate the input and plan the run. Raises BuildPlanError."""
    if not isinstance(requirements, dict):
        raise BuildPlanError("requirements must be a JSON object (dict).")
    planned = _planned_files(architecture)
    plan = BuildPlan(requirements, architecture, planned, _previous_files(files, planned), _test_ids(architecture))
    plan.order = generation_order(planned)
    plan.html = [p for p in plan.order if file_kind(p) == "html"]
    all_ids = list(plan.test_ids.values())
    plan.page_ids = _page_test_ids(architecture, plan.html, all_ids)
    plan.scripts, loose_js = _page_assets(planned, plan.order, plan.html, "js")
    plan.styles, loose_css = _page_assets(planned, plan.order, plan.html, "css")
    plan.loose = loose_js + loose_css

    if feature is None:
        if plan.previous:
            raise BuildPlanError("files were given without a feature. Name the feature to build on top of them.")
        plan.required, plan.targets = all_ids, list(plan.order)
        return plan

    plan.features, plan.index = _features(requirements, feature)
    if plan.index > 0 and not plan.previous:
        raise BuildPlanError(f"feature {feature!r} is not the first one, so files of the earlier features are required.")
    _select(plan, all_ids)
    return plan


def _select(plan: BuildPlan, all_ids: list) -> None:
    """Set ``required``, ``targets`` and ``always_style`` for one feature."""
    design = plan.architecture.get("design")
    coverage = design.get("criteria_coverage") if isinstance(design, dict) else None
    coverage = {c: [t for t in ids if t in all_ids] for c, ids in coverage.items() if isinstance(ids, list)} \
        if isinstance(coverage, dict) else {}
    current_criteria = plan.feature["criteria"]
    built = [c for f in plan.features[:plan.index + 1] for c in f["criteria"]]

    if plan.is_last:
        plan.required = all_ids
    else:
        covered = {t for c in built for t in coverage.get(c, [])}
        plan.required = [t for t in all_ids if t in covered]

    # Criteria without test ids are visual or unknown: the stylesheet may have to change on its own.
    plan.always_style = any(not coverage.get(c) for c in current_criteria)
    known = all(c in coverage for c in current_criteria) and any(coverage[c] for c in current_criteria)
    mapped = all(any(t in ids for ids in plan.page_ids.values()) for c in current_criteria for t in coverage.get(c, []))

    if not known or not mapped:  # no reliable map from the feature to files: offer all of them
        pages, scripts = set(plan.html), {p for p in plan.order if file_kind(p) == "js"}
    else:
        pages = set()
        for criterion in current_criteria:
            on = {t: [p for p, ids in plan.page_ids.items() if t in ids] for t in coverage[criterion]}
            own = {found[0] for found in on.values() if len(found) == 1}
            # Ids shared by pages (navigation) alone mean that the criterion is about all of these pages.
            # Next to ids of one page they do not: those pages are written with their own feature.
            pages |= own or {p for found in on.values() for p in found}
        scripts = {s for p in pages for s in plan.scripts.get(p, [])}
        scripts |= {p for p in plan.loose if file_kind(p) == "js"}
    targets = pages | scripts

    if plan.html and plan.html[0] not in plan.previous:
        targets.add(plan.html[0])  # the app needs its entry page from the first feature on
    if plan.is_last:
        targets |= {p for p in plan.order if p not in plan.previous}
    targets |= {p for p in plan.order if file_kind(p) == "other" and p not in plan.previous}

    existing = [p for p in plan.page_ids if p in plan.previous]
    if len(plan.html) > 1:
        # Existing pages that lack an id this feature requires, or that have to load a new script.
        targets |= {p for p in existing
                    if plan.missing(p, plan.previous, [t for t in plan.page_ids[p] if t in plan.required])}
    targets |= {p for p in plan.html if p in plan.previous
                and any(s in targets and s not in plan.previous for s in plan.scripts.get(p, []))}

    pages_after = {p for p in plan.html if p in plan.previous or p in targets}
    for path in (p for p in plan.order if file_kind(p) == "css"):
        if path in plan.previous or path in plan.loose or any(path in plan.styles.get(p, []) for p in pages_after):
            targets.add(path)  # existing ones are skipped later unless needs_style()
            if path not in plan.previous:
                targets |= {p for p in plan.previous if path in plan.styles.get(p, [])}
    plan.targets = [p for p in plan.order if p in targets]


# --- Checks of one new or changed file -----------------------------------------------------------

def check_file(plan: BuildPlan, path: str, content: str, current: dict) -> list:
    """Findings for a new version of ``path``; ``current`` maps the paths of all other files to their content.

    Required: data-testid values that this run must provide, and existing ones that got lost.
    Unconfirmed findings that the previous version already had are not reported again, so they do
    not cost a retry in every run.
    Missing styles are reported again: they may be new in this run although the stylesheet is not.
    """
    findings = _new_version_findings(plan, path, content, current)
    if path in plan.previous:
        known = set(_new_version_findings(plan, path, plan.previous[path], current))
        findings = [f for f in findings if f.required or f not in known]
        findings += _preservation_findings(plan, path, content, {**current, path: content})
    findings += style_findings(plan, path, {**current, path: content})
    return list(dict.fromkeys(findings))


def style_findings(plan: BuildPlan, path: str, current: dict) -> list:
    """One unconfirmed finding per element or state that the stylesheet ``path`` should probably style."""
    return [Finding(f"No stylesheet styles {name}, which a script creates or switches (fine only for a mere hook).", minor=True)
            for name in plan.unstyled(path, current)]


def _new_version_findings(plan: BuildPlan, path: str, content: str, current: dict) -> list:
    kind, pending = file_kind(path), plan.pending(path)
    after = {**current, path: content}
    files = _as_files(after)
    several = len(plan.html) > 1
    findings = []

    if kind == "html":
        # Links to planned files are valid even if a later feature writes them.
        findings += link_findings(path, content, plan.order)
        findings += _page_findings(plan, path, content, current) if several else []
        if not any(file_kind(p) == "html" for p in pending):
            findings += unused_file_findings(files, [p for p in plan.available if not several or p in plan.loose])

    open_code = [p for p in pending if file_kind(p) in ("html", "js")]
    if kind in ("html", "js") or not plan.html:
        missing = {}  # value -> where
        if several:
            # The pages this file completes; after the last code file, every page.
            pages = plan.pages_with(path, after) if open_code else [p for p in plan.page_ids if p in after]
            for page in pages:
                if not plan.open_scripts(page, path):
                    ids = [t for t in plan.page_ids[page] if t in plan.required]
                    missing.update({t: f" on the page {page}" for t in plan.missing(page, after, ids)})
        if not open_code:
            missing.update({t: "" for t in plan.missing(None, after, plan.required)})
        findings += [Finding(f.message + (f" It is missing{where}." if where else ""), required=True)
                     for t, where in missing.items() for f in test_id_findings([], [t])]
    if kind == "js" or (kind == "html" and not any(file_kind(p) == "js" for p in pending)):
        findings += id_lookup_findings(path, content, files)
    return findings


def _page_findings(plan: BuildPlan, page: str, content: str, current: dict) -> list:
    findings = []
    loaded = loaded_files(page, content)
    if not re.search(r"type\s*=\s*[\"']?module", content):
        findings += [Finding(f"{page} does not load {p!r}, which is planned for this page.")
                     for p in plan.styles.get(page, []) + plan.scripts.get(page, [])
                     if p in plan.available and normalize_path(p) not in loaded]
    # Usually the navigation: in the markup of another page, but forgotten on this one.
    own = file_interface(page, content).test_ids
    shared = {t for p, c in current.items() if file_kind(p) == "html" and p != page
              for t in file_interface(p, c).test_ids}
    findings += [Finding(f'{page} must also have an element with data-testid="{t}", as the other pages do.')
                 for t in plan.page_ids.get(page, []) if t in plan.required and t in shared and t not in own]
    return findings


def _preservation_findings(plan: BuildPlan, path: str, content: str, after: dict) -> list:
    """What an existing file had before this run and lost. Static names only, not behavior."""
    old, kind = plan.previous[path], file_kind(path)
    findings = []
    if kind in ("html", "js"):
        lost = {}
        for page in [p for p in plan.pages_with(path, plan.previous) if p in after] or [None]:
            ids = plan.page_ids[page] if page else list(plan.test_ids.values())
            gone = set(plan.missing(page, after, ids)) - set(plan.missing(page, plan.previous, ids))
            lost.update({t: page for t in ids if t in gone})
        findings += [Finding(f'The change removed the existing data-testid="{t}"'
                             + (f" from the page {page}" if page and len(plan.html) > 1 else "")
                             + ". Keep it on its element as one literal string.", required=True)
                     for t, page in lost.items()]
    return findings + lost_name_findings(path, old, content, after)


def lost_name_findings(path: str, old: str, content: str, after: dict) -> list:
    """Unconfirmed findings for names that ``old`` had and the new ``content`` of ``path`` lost while
    other files still use them: element ids, functions, the styles of classes, custom properties;
    and a new version much shorter than the old one. ``after`` maps every path to its new content.
    Needs no build plan, so the Revision agent uses it too."""
    kind = file_kind(path)
    findings = []
    before, now = file_interface(path, old), file_interface(path, content)
    others = {p: c for p, c in after.items() if p != path}
    code = "\n".join(c for p, c in others.items() if file_kind(p) in ("html", "js"))
    if kind == "html":
        defined = set().union(now.ids, *(file_interface(p, c).ids for p, c in others.items()))
        used = set().union(*(file_interface(p, c).id_lookups for p, c in others.items()))
        findings += [Finding(f"The change removed the element id {i!r}, which a script still looks up.")
                     for i in sorted((before.ids & used) - defined)]
    if kind == "js":
        for name in (f.split("(")[0].strip() for f in before.functions):
            call = rf"(?<![\w$.]){re.escape(name)}\s*\("
            if re.search(call, code) and not re.search(rf"(?<![\w$.]){re.escape(name)}\s*[(=]", content):
                findings.append(Finding(f"The change removed the function {name}(), which another file still calls."))
    if kind == "css":
        used = set().union(*(file_interface(p, c).classes for p, c in others.items() if file_kind(p) != "css"))
        styled = set().union(now.classes, *(file_interface(p, c).classes for p, c in others.items() if file_kind(p) == "css"))
        gone = sorted((before.classes & used) - styled)
        if gone:
            findings.append(Finding(f"The change removed the styles of classes that are still used: {', '.join(gone)}."))
        sheets = "\n".join([content] + [c for p, c in others.items() if file_kind(p) == "css"])
        names = set(re.findall(r"(--[\w-]+)\s*:", old)) - set(re.findall(r"(--[\w-]+)\s*:", sheets))
        broken = sorted(n for n in names if re.search(rf"var\(\s*{re.escape(n)}\b", sheets + code))
        if broken:
            findings.append(Finding(f"The change removed custom properties that are still used: {', '.join(broken)}."))
    if len(content) < 0.6 * len(old):
        findings.append(Finding(f"The new version is much shorter ({len(content)} instead of {len(old)} characters). "
                                "Make sure that no existing feature was left out."))
    return findings
