"""Shared data contract for the DevCrewAI multi-agent pipeline.

Every object passed between agents is defined here. Only Zehra changes this
file; announce any change to the team (see docs/contracts.md).
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any, Callable, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

LLMCallable = Callable[[str], str]
"""Signature every agent uses for the LLM: prompt in, raw text out."""

_TEST_ID_RE = re.compile(r"^[a-z0-9-]+$")
_WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{i}" for p in ("COM", "LPT") for i in range(1, 10)}


def check_safe_path(path: str) -> str:
    """Reject paths that are unsafe on Windows or POSIX; return the path unchanged.

    Same rules as _check_safe_path in agents/developer.py. Raises ValueError.
    """
    if not path:
        raise ValueError("path is empty")
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"path is not valid UTF-8 text: {path!r}") from None
    if "\x00" in path:
        raise ValueError(f"path contains a NUL character: {path!r}")
    if PurePosixPath(path).is_absolute() or PureWindowsPath(path).anchor:
        raise ValueError(f"path {path!r} must be relative")
    if ":" in path:
        raise ValueError(f"path contains ':' (NTFS alternate data stream): {path!r}")
    parts = re.split(r"[\\/]", path)
    if ".." in parts:
        raise ValueError(f"path {path!r} must not contain '..'")
    for part in parts:
        if part in ("", "."):
            continue
        if part[-1] in " .":
            raise ValueError(f"path has a component ending with a space or dot: {path!r}")
        if part.split(".")[0].rstrip(" ").upper() in _WINDOWS_RESERVED_NAMES:
            raise ValueError(f"path uses a reserved Windows device name: {path!r}")
    return path


def _check_safe_paths(paths: list[str]) -> list[str]:
    for path in paths:
        check_safe_path(path)
    return paths


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Requirements (Ceren) -------------------------------------------------

class AcceptanceCriterion(_Strict):
    id: str
    text: str


class Feature(_Strict):
    id: str
    title: str
    criteria: list[str] = Field(min_length=1)  # AcceptanceCriterion ids

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        if not re.fullmatch(r"F-[0-9]+", v):
            raise ValueError(f"feature id {v!r} must match ^F-\\d+$")
        return v

    @field_validator("title")
    @classmethod
    def _check_title(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("feature title is empty")
        return v


class Requirements(_Strict):
    id: str
    description: str
    acceptance_criteria: list[AcceptanceCriterion] = Field(min_length=1)
    required_test_ids: list[str] = []
    features: list[Feature] = []  # list order is the development order

    @field_validator("required_test_ids")
    @classmethod
    def _check_required_test_ids(cls, v: list[str]) -> list[str]:
        seen: set[str] = set()
        for tid in v:
            if not _TEST_ID_RE.match(tid):
                raise ValueError(f"required_test_ids value {tid!r} must match ^[a-z0-9-]+$")
            if tid in seen:
                raise ValueError(f"required_test_ids value {tid!r} is listed twice")
            seen.add(tid)
        return v

    @model_validator(mode="after")
    def _check_features(self) -> Requirements:
        if not self.features:
            return self
        # Duplicate criterion ids are only rejected here, so older requirements stay valid.
        criteria: set[str] = set()
        for criterion in self.acceptance_criteria:
            if criterion.id in criteria:
                raise ValueError(f"acceptance_criteria id {criterion.id!r} is listed twice")
            criteria.add(criterion.id)
        feature_ids: set[str] = set()
        owner: dict[str, str] = {}
        for i, feature in enumerate(self.features):
            if feature.id in feature_ids:
                raise ValueError(f"features[{i}].id {feature.id!r} is used twice")
            feature_ids.add(feature.id)
            for ref in feature.criteria:
                if ref not in criteria:
                    raise ValueError(f"features[{i}].criteria: unknown acceptance criterion {ref!r}")
                if ref in owner:
                    raise ValueError(
                        f"features[{i}].criteria: {ref!r} already belongs to feature {owner[ref]!r}"
                    )
                owner[ref] = feature.id
        missing = [c.id for c in self.acceptance_criteria if c.id not in owner]
        if missing:
            raise ValueError(f"features: acceptance criteria without a feature: {missing}")
        return self


# --- Architecture (Zehra) -------------------------------------------------

class Stack(_Strict):
    languages: list[str]
    frameworks: list[str]
    storage: Optional[str] = None


class PlannedFile(_Strict):
    path: str
    purpose: str
    depends_on: list[str] = []  # other planned file paths

    @field_validator("path")
    @classmethod
    def _check_path(cls, v: str) -> str:
        return check_safe_path(v)

    @field_validator("depends_on")
    @classmethod
    def _check_depends_on(cls, v: list[str]) -> list[str]:
        return _check_safe_paths(v)


class Page(_Strict):
    path: str
    title: str
    test_ids: list[str] = []  # values from Architecture.test_ids

    @field_validator("path")
    @classmethod
    def _check_path(cls, v: str) -> str:
        check_safe_path(v)
        if not v.endswith(".html"):
            raise ValueError(f"page path {v!r} must end with .html")
        return v


class Architecture(_Strict):
    stack: Stack
    files: list[PlannedFile] = Field(min_length=1)
    design: dict[str, Any]
    test_ids: dict[str, str]
    pages: list[Page] = []

    @field_validator("test_ids")
    @classmethod
    def _check_test_ids(cls, v: dict[str, str]) -> dict[str, str]:
        seen: dict[str, str] = {}
        for name, tid in v.items():
            if not tid:
                raise ValueError(f"test_ids[{name!r}] is empty")
            if not _TEST_ID_RE.match(tid):
                raise ValueError(f"test_ids[{name!r}]={tid!r} must match ^[a-z0-9-]+$")
            if tid in seen:
                raise ValueError(f"test_ids value {tid!r} is used by both {seen[tid]!r} and {name!r}")
            seen[tid] = name
        return v

    @model_validator(mode="after")
    def _check_references(self) -> Architecture:
        planned = {f.path for f in self.files}
        for i, file in enumerate(self.files):
            for dep in file.depends_on:
                if dep == file.path:
                    raise ValueError(f"files[{i}].depends_on: {dep!r} refers to the file itself")
                if dep not in planned:
                    raise ValueError(f"files[{i}].depends_on: {dep!r} is not a planned file")
        test_ids = set(self.test_ids.values())
        page_paths: set[str] = set()
        for i, page in enumerate(self.pages):
            if page.path not in planned:
                raise ValueError(f"pages[{i}].path: {page.path!r} is not a planned file")
            if page.path in page_paths:
                raise ValueError(f"pages[{i}].path: {page.path!r} is listed twice")
            page_paths.add(page.path)
            for tid in page.test_ids:
                if tid not in test_ids:
                    raise ValueError(f"pages[{i}].test_ids: {tid!r} is not in architecture.test_ids")
        return self


# --- Generated files (Sinem) ----------------------------------------------

class GeneratedFile(_Strict):
    path: str
    content: str

    @field_validator("path")
    @classmethod
    def _check_path(cls, v: str) -> str:
        return check_safe_path(v)


# --- QA (İrem) --------------------------------------------------------------

# Mirrors agents/qa.py (_OPS_WITHOUT_TEST_ID, _EXTRA_FIELDS, ALLOWED_OPS).
_OPS_WITHOUT_TEST_ID = frozenset({"reload", "goto"})
_STEP_EXTRA_FIELDS: dict[str, dict[str, type]] = {
    "fill": {"value": str},
    "select": {"value": str},
    "press": {"key": str},
    "goto": {"path": str},
    "assert_checked": {"checked": bool},
    "assert_count": {"equals": int},
    "assert_text": {"equals": str},
    "assert_value": {"equals": str},
    "assert_any_text": {"equals": str},
    "assert_no_text": {"equals": str},
}


class Within(_Strict):
    """Scopes a step to the one container (e.g. a book row) with this text, instead of
    the page's first test_id match - see TestStep.within."""

    test_id: StrictStr
    has_text: StrictStr


class TestStep(BaseModel):
    model_config = ConfigDict(extra="allow")
    __test__ = False  # not a pytest test class

    op: Literal[
        "reload", "goto", "click", "check", "uncheck", "hover", "fill", "select", "press",
        "assert_checked", "assert_count", "assert_text", "assert_value", "assert_any_text",
        "assert_no_text", "assert_visible", "assert_hidden", "assert_enabled", "assert_disabled",
    ]
    test_id: Optional[str] = None
    within: Optional[Within] = None
    # Picks, among the step's own test_id matches, the ones whose trimmed text is exactly this
    # (case-sensitive). None is the same as leaving it out.
    has_text: Optional[StrictStr] = None
    path: Optional[StrictStr] = None
    value: Optional[StrictStr] = None
    key: Optional[StrictStr] = None
    checked: Optional[StrictBool] = None
    equals: Optional[Union[StrictInt, StrictStr]] = None

    @model_validator(mode="before")
    @classmethod
    def _check_op_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        op = data.get("op")
        if not isinstance(op, str):
            return data  # field validation reports the bad/missing op
        if op not in _OPS_WITHOUT_TEST_ID:
            tid = data.get("test_id")
            if not isinstance(tid, str) or not tid.strip():
                raise ValueError(f"op {op!r} requires a non-empty 'test_id'")
            within = data.get("within")
            if isinstance(within, dict) and within.get("test_id") == tid:
                # Mirrors agents/qa.py's own check: a container never contains itself,
                # so Playwright's container.locator(selector) can never match - this
                # step would time out waiting for an element that cannot exist.
                raise ValueError(
                    f"'within.test_id' must not be the same as the step's own 'test_id' ({tid!r}): "
                    "a container never contains itself"
                )
        has_text = data.get("has_text")
        if has_text is not None:
            if op in _OPS_WITHOUT_TEST_ID:
                raise ValueError(f"op {op!r} does not take 'has_text'")
            if not isinstance(has_text, str) or not has_text.strip():
                raise ValueError("'has_text' must be a non-empty string")
            try:
                has_text.encode("utf-8")
            except UnicodeEncodeError:
                raise ValueError("'has_text' is not valid UTF-8 text") from None
        for field, ftype in _STEP_EXTRA_FIELDS.get(op, {}).items():
            if field not in data:
                raise ValueError(f"op {op!r} requires the {field!r} field")
            value = data[field]
            # bool is an int subclass; keep the two apart.
            if not isinstance(value, ftype) or (ftype is int and isinstance(value, bool)):
                raise ValueError(f"op {op!r}: {field!r} must be of type {ftype.__name__}")
        if op == "goto":
            check_safe_path(data["path"])
        return data


class TestCase(_Strict):
    __test__ = False

    id: str
    criterion_id: str
    description: str
    steps: list[TestStep]


class TestCases(_Strict):
    __test__ = False

    cases: list[TestCase]


class CaseResult(_Strict):
    id: str
    criterion_id: str
    description: str
    status: Literal["passed", "failed"]
    message: str = ""


class TestError(_Strict):
    __test__ = False

    case_id: str
    message: str
    criterion_id: Optional[str] = None
    file: Optional[str] = None
    location: Optional[str] = None
    type: Optional[str] = None
    paths: list[str] = []  # files related to the error
    steps: list[TestStep] = []  # the failing case's full steps, so Revision can see what ran
    failed_step: Optional[int] = Field(default=None, ge=0)  # index into steps of the one that failed
    console_errors: list[str] = []  # JS errors the page logged during the case (uncaught or console.error)

    @field_validator("paths")
    @classmethod
    def _check_paths(cls, v: list[str]) -> list[str]:
        return _check_safe_paths(v)


class TestReport(_Strict):
    __test__ = False

    passed: bool
    cases: list[CaseResult]
    errors: list[TestError]


# --- Review (Zeynep) --------------------------------------------------------

class ReviewIssue(_Strict):
    id: str
    severity: Literal["low", "medium", "high", "critical"]
    category: str
    file: str
    # Files to change to fix the issue: one for a single-file issue, several for a
    # cross-file issue, empty for a general issue. Optional, so older reports stay valid.
    paths: list[str] = []
    location: Optional[str] = None
    description: str
    suggestion: str

    @field_validator("paths")
    @classmethod
    def _check_paths(cls, v: list[str]) -> list[str]:
        return _check_safe_paths(v)


class ReviewReport(_Strict):
    approved: bool
    issues: list[ReviewIssue]


# --- Revision / final ---------------------------------------------------------

class RevisionDecision(_Strict):
    retry: bool
    reason: str


class FinalResult(_Strict):
    status: Literal["success", "failed", "stopped"]
    files: list[GeneratedFile]
    reports: dict[str, Any]
    logs: list[str]
    revisions: int = Field(ge=0)


# --- Registry and helpers ---------------------------------------------------

SCHEMAS: dict[str, Any] = {
    "requirements": Requirements,
    "architecture": Architecture,
    "files": TypeAdapter(list[GeneratedFile]),
    "test_cases": TestCases,
    "test_report": TestReport,
    "review_report": ReviewReport,
    "revision_decision": RevisionDecision,
    "final_result": FinalResult,
}


class SchemaValidationError(Exception):
    """Raised when agent output does not match its contract."""


def _format_errors(name: str, exc: ValidationError) -> str:
    lines = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "<root>"
        lines.append(f"{loc}: {err['msg']}")
    return f"{name}: " + "; ".join(lines)


def validate_output(name: str, data: Any) -> Any:
    """Validate ``data`` against schema ``name``; return plain dict/list.

    Raises SchemaValidationError with "field.path: problem" messages.
    """
    schema = SCHEMAS.get(name)
    if schema is None:
        raise SchemaValidationError(f"unknown schema {name!r}; expected one of {sorted(SCHEMAS)}")
    try:
        if isinstance(schema, TypeAdapter):
            validated = schema.validate_python(data)
            return schema.dump_python(validated, mode="json", exclude_unset=True)
        return schema.model_validate(data).model_dump(mode="json", exclude_unset=True)
    except ValidationError as exc:
        raise SchemaValidationError(_format_errors(name, exc)) from None
