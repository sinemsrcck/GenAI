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


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Requirements (Ceren) -------------------------------------------------

class AcceptanceCriterion(_Strict):
    id: str
    text: str


class Requirements(_Strict):
    id: str
    description: str
    acceptance_criteria: list[AcceptanceCriterion] = Field(min_length=1)


# --- Architecture (Zehra) -------------------------------------------------

class Stack(_Strict):
    languages: list[str]
    frameworks: list[str]
    storage: Optional[str] = None


class PlannedFile(_Strict):
    path: str
    purpose: str


class Architecture(_Strict):
    stack: Stack
    files: list[PlannedFile] = Field(min_length=1)
    design: dict[str, Any]
    test_ids: dict[str, str]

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


# --- Generated files (Sinem) ----------------------------------------------

class GeneratedFile(_Strict):
    path: str
    content: str

    @field_validator("path")
    @classmethod
    def _check_path(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("path is empty")
        if v.startswith(("/", "\\")) or PureWindowsPath(v).is_absolute() or PureWindowsPath(v).drive:
            raise ValueError(f"path {v!r} must be relative")
        parts = PurePosixPath(v.replace("\\", "/")).parts
        if ".." in parts:
            raise ValueError(f"path {v!r} must not contain '..'")
        return v


# --- QA (İrem) --------------------------------------------------------------

# Mirrors agents/qa.py (_OPS_WITHOUT_TEST_ID, _EXTRA_FIELDS, ALLOWED_OPS).
_OPS_WITHOUT_TEST_ID = frozenset({"reload"})
_STEP_EXTRA_FIELDS: dict[str, dict[str, type]] = {
    "fill": {"value": str},
    "press": {"key": str},
    "assert_checked": {"checked": bool},
    "assert_count": {"equals": int},
    "assert_text": {"equals": str},
}


class TestStep(BaseModel):
    model_config = ConfigDict(extra="allow")
    __test__ = False  # not a pytest test class

    op: Literal[
        "reload", "click", "check", "uncheck", "fill", "press",
        "assert_checked", "assert_count", "assert_text", "assert_visible", "assert_hidden",
    ]
    test_id: Optional[str] = None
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
        for field, ftype in _STEP_EXTRA_FIELDS.get(op, {}).items():
            if field not in data:
                raise ValueError(f"op {op!r} requires the {field!r} field")
            value = data[field]
            # bool is an int subclass; keep the two apart.
            if not isinstance(value, ftype) or (ftype is int and isinstance(value, bool)):
                raise ValueError(f"op {op!r}: {field!r} must be of type {ftype.__name__}")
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
    location: Optional[str] = None
    description: str
    suggestion: str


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
