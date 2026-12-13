"""Run the DevCrew core pipeline with the existing agents and shared schemas."""

import math
import time
from copy import deepcopy
from typing import Callable

from agents.architect import ArchitectAgent
from agents.developer import DeveloperAgent
from agents.manager import ManagerAgent
from agents.qa import QAAgent
from agents.reviewer import ReviewerAgent
from agents.revision import RevisionAgent
from core import budgets
from core import llm as shared_llm
from core.revision_policy import DEFAULT_MAX_REVISIONS, decide_revision
from core.schemas import LLMCallable, SchemaValidationError, validate_output
from testing.runner import TestRunner

StatusCallback = Callable[[dict], None]
DocumentationHook = Callable[[dict, dict, list], str]


class _StopProject(Exception):
    """A time budget or revision limit stopped the pipeline."""


def _safe_stage_error(stage: str, exc: Exception) -> tuple[str, str]:
    """Classify trusted exception types without reporting exception messages."""
    current = exc
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, shared_llm.LLMConfigurationError):
            return "llm_configuration", "Check the language model configuration."
        if isinstance(current, shared_llm.LLMRequestError):
            return "llm_request", "The language model request failed or returned an unusable response."
        if isinstance(current, SchemaValidationError):
            return "schema_validation", "The output did not match the expected schema."
        current = current.__cause__ or current.__context__
    if stage == "TestRunner":
        return "browser_execution", "Browser setup or test execution failed."
    return "stage_failure", "The stage could not complete successfully."


def _safe_revision_reason(decision: dict, tests: dict, review: dict, *,
                          limit_reached: bool, budget_reached: bool) -> str:
    """Summarize the policy inputs without revealing model-authored IDs."""
    if decision["retry"]:
        failed = sum(case["status"] == "failed" for case in tests["cases"])
        reasons = []
        if not tests["passed"]:
            reasons.append(f"{failed} failing test case(s)" if failed else "test report did not pass")
        if not review["approved"]:
            reasons.append(f"review not approved ({len(review['issues'])} reported issue(s))")
        return "Retry: " + ("; ".join(reasons) or "policy requested a revision") + "."
    if tests["passed"] and review["approved"]:
        return "Stop: tests passed and review approved."
    if budget_reached:
        return "Stop: project time budget reached."
    if limit_reached:
        return "Stop: revision limit reached."
    return "Stop: policy declined another revision."


def _feature_scopes(requirements: dict) -> list[dict]:
    """Build ordered criteria scopes for the planned incremental Developer contract."""
    features = requirements.get("features", [])
    if not isinstance(features, list):
        raise ValueError("Features must be a list.")
    if not features:
        return []
    criteria = {item["id"]: item for item in requirements["acceptance_criteria"]}
    feature_ids = set()
    assigned = set()
    scopes = []
    for feature in features:
        if not isinstance(feature, dict):
            raise ValueError("Each feature must be an object.")
        feature_id, title, refs = (feature.get(key) for key in ("id", "title", "criteria"))
        if not isinstance(feature_id, str) or not feature_id.strip() or feature_id in feature_ids:
            raise ValueError("Feature IDs must be non-empty and unique.")
        if not isinstance(title, str) or not title.strip() or not isinstance(refs, list) or not refs:
            raise ValueError("Each feature needs a title and at least one criterion.")
        feature_ids.add(feature_id)
        scope = []
        for ref in refs:
            if not isinstance(ref, str) or ref not in criteria or ref in assigned:
                raise ValueError("Each acceptance criterion must belong to exactly one feature.")
            assigned.add(ref)
            scope.append(criteria[ref])
        scopes.append({"id": feature_id, "title": title, "acceptance_criteria": scope})
    if assigned != criteria.keys():
        raise ValueError("All acceptance criteria must be assigned to features.")
    return scopes


def run_project(
    request: str,
    llm: LLMCallable | None = None,
    *,
    on_event: StatusCallback | None = None,
    documentation: DocumentationHook | None = None,
    timeout_seconds: float | None = None,
) -> dict:
    """Return a FinalResult. Time is checked between synchronous stages.

    timeout_seconds=None reads PROJECT_TIMEOUT_SECONDS from the environment (default 300 s).
    """
    if timeout_seconds is None:
        timeout_seconds = budgets.project_timeout_seconds()
    # Fail on a bad TEST_* value now, before any LLM call is spent.
    budgets.test_suite_timeout_seconds()
    budgets.test_step_timeout_ms()
    if (
        not isinstance(timeout_seconds, (int, float))
        or isinstance(timeout_seconds, bool)
        or not math.isfinite(timeout_seconds)
        or timeout_seconds < 0
    ):
        raise ValueError("timeout_seconds must be a finite non-negative number.")

    model = shared_llm.llm if llm is None else llm
    started = time.monotonic()
    deadline = started + timeout_seconds
    files = []
    reports = {}
    logs = []
    revisions = 0
    status = "failed"

    def emit(stage: str, event: str, message: str, **fields) -> None:
        nonlocal on_event
        logs.append(message)
        if on_event is not None:
            try:
                on_event({
                    "stage": stage,
                    "event": event,
                    "revisions": revisions,
                    "message": message,
                    **fields,
                })
            except Exception:
                logs.append("Status callback failed. Further events were disabled.")
                on_event = None

    def check_time() -> None:
        if time.monotonic() >= deadline:
            raise _StopProject("Project time budget reached.")

    def stage(name, operation, *args, schema=None):
        nonlocal revisions
        check_time()
        emit(name, "started", f"{name} started.")
        def on_retry(reason: str, attempt: int, wait_seconds: float) -> None:
            emit(name, "retry", f"{name} LLM retry: {reason} Attempt {attempt}, waiting {wait_seconds:g} seconds.",
                 reason=reason, attempt=attempt, wait_seconds=wait_seconds)

        with shared_llm.project_budget(deadline, on_retry=on_retry) as budget:
            try:
                output = operation(*args)
                if schema is not None:
                    output = validate_output(schema, output)
            except Exception as exc:
                if budget.blocked or time.monotonic() >= deadline:
                    emit(name, "error", f"{name} stopped at the project time budget.",
                         category="time_budget", detail="The stage exhausted its available time.")
                    raise _StopProject("Project time budget reached.") from None
                category, detail = _safe_stage_error(name, exc)
                emit(name, "error", f"{name} failed. {detail}", category=category, detail=detail)
                raise

        if name == "Revision":
            revisions += 1
        emit(name, "completed", f"{name} completed.")
        return output

    def check(files: list, cases: list) -> dict:
        return validate_output("test_report", TestRunner().run(files, cases))

    def document(requirements: dict, architecture: dict, files: list) -> str:
        result = documentation(deepcopy(requirements), deepcopy(architecture), deepcopy(files))
        if not isinstance(result, str) or not result.strip():
            raise ValueError("Documentation must return non-empty text.")
        return result

    def revise(requirements: dict, architecture: dict, files: list,
               test_report: dict, review_report: dict) -> list:
        return RevisionAgent(model).run(
            requirements, architecture, files, test_report, review_report
        )["files"]

    try:
        requirements = stage("Manager", lambda: ManagerAgent(model).run(request), schema="requirements")
        reports["requirements"] = requirements
        if requirements.get("features"):
            scopes = stage("FeaturePlanning", _feature_scopes, requirements)
            if scopes:
                emit("FeaturePlanning", "error", "Feature builds require an incremental Developer interface.",
                     category="incremental_developer_unavailable")
                raise RuntimeError("Incremental Developer interface unavailable.")
        architecture = stage(
            "Architect", lambda: ArchitectAgent(model).run(requirements), schema="architecture"
        )
        reports["architecture"] = architecture
        files = stage(
            "Developer",
            lambda: DeveloperAgent(model).run(requirements, architecture),
            schema="files",
        )
        reports["test_cases"] = stage(
            "QA",
            lambda: {"cases": QAAgent(model).run(requirements, architecture)},
            schema="test_cases",
        )
        test_cases = reports["test_cases"]["cases"]

        while True:
            test_report = stage("TestRunner", check, files, test_cases)
            reports["test_report"] = test_report
            if any(
                case.get("message", "") == "Skipped: total test suite time budget exceeded."
                for case in test_report["cases"]
            ):
                raise _StopProject("Browser test suite time budget reached.")
            review_report = stage(
                "Reviewer",
                lambda: ReviewerAgent(model).run(requirements, architecture, files),
                schema="review_report",
            )
            reports["review_report"] = review_report
            check_time()
            decision = stage(
                "RevisionPolicy",
                lambda: decide_revision(
                    test_report,
                    review_report,
                    revisions,
                    max_revisions=DEFAULT_MAX_REVISIONS,
                    elapsed_seconds=time.monotonic() - started,
                    timeout_seconds=timeout_seconds,
                ),
                schema="revision_decision",
            )
            reason = _safe_revision_reason(
                decision, test_report, review_report,
                limit_reached=revisions >= DEFAULT_MAX_REVISIONS,
                budget_reached=time.monotonic() >= deadline,
            )
            reports["revision_decision"] = {"retry": decision["retry"], "reason": reason}
            emit("RevisionPolicy", "decision", reason, retry=decision["retry"], reason=reason)
            check_time()
            if not decision["retry"]:
                if test_report["passed"] and review_report["approved"]:
                    break
                if revisions >= DEFAULT_MAX_REVISIONS:
                    raise _StopProject("Revision limit reached.")
                raise RuntimeError("Revision policy declined another attempt.")

            files = stage(
                "Revision", revise, requirements, architecture, files, test_report, review_report,
                schema="files",
            )
            for key in ("test_report", "review_report", "revision_decision"):
                reports.pop(key, None)

        if documentation is None:
            emit("Documentation", "skipped", "Documentation skipped. No integration was supplied.")
        else:
            reports["documentation"] = stage(
                "Documentation", document, requirements, architecture, files
            )
        check_time()
        status = "success"
    except _StopProject as exc:
        emit("Project", "stopped", str(exc))
        status = "stopped"
    except Exception:
        emit("Project", "error", "Project failed.")

    emit("Project", "finished", f"Project finished with status {status}.", status=status)
    return validate_output("final_result", {
        "status": status,
        "files": files,
        "reports": reports,
        "logs": logs,
        "revisions": revisions,
    })
