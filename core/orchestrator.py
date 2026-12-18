"""Run the DevCrew core pipeline with the existing agents and shared schemas."""

import math
import time
from copy import deepcopy
from inspect import signature
from pathlib import PurePosixPath
from typing import Callable

from agents.architect import ArchitectAgent
from agents.developer import DeveloperAgent
from agents.manager import ManagerAgent
from agents.qa import QAAgent, QAAgentError, qa_error_category
from agents.reviewer import ReviewerAgent
from agents.revision import RevisionAgent
from core import budgets
from core import llm as shared_llm
from core.revision_policy import DEFAULT_MAX_REVISIONS, decide_revision, no_progress_reason
from core.schemas import LLMCallable, SchemaValidationError, validate_output
from testing.runner import TestRunner

StatusCallback = Callable[[dict], None]
DocumentationHook = Callable[[dict, dict, list], str]


class _StopProject(Exception):
    """A time budget or revision limit stopped the pipeline."""


def _safe_stage_error(stage: str, exc: Exception) -> tuple[str, str]:
    """Classify trusted exception types without reporting exception messages."""
    current = exc
    qa_error = None
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, shared_llm.LLMConfigurationError):
            return "llm_configuration", "Check the language model configuration."
        if isinstance(current, shared_llm.LLMRequestError):
            return "llm_request", "The language model request failed or returned an unusable response."
        if isinstance(current, SchemaValidationError):
            return "schema_validation", "The output did not match the expected schema."
        if stage == "QA" and qa_error is None and isinstance(current, QAAgentError):
            qa_error = current
        current = current.__cause__ or current.__context__
    if qa_error is not None:
        return qa_error_category(qa_error)
    if stage == "TestRunner":
        return "browser_execution", "Browser setup or test execution failed."
    return "stage_failure", "The stage could not complete successfully."


def _safe_revision_reason(decision: dict, tests: dict, review: dict, *,
                          limit_reached: bool, budget_reached: bool, no_progress: bool = False) -> str:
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
    if no_progress:
        return "Stop: the last revision made no progress."
    return "Stop: policy declined another revision."


def _feature_scopes(requirements: dict) -> list[dict]:
    """Build ordered criteria scopes for the planned incremental Developer contract."""
    criteria = {item["id"]: item for item in requirements["acceptance_criteria"]}
    return [
        {
            "id": feature["id"],
            "title": feature["title"],
            "acceptance_criteria": [criteria[ref] for ref in feature["criteria"]],
        }
        for feature in requirements.get("features", [])
    ]


def _validate_feature_files(output: list, previous: list, architecture: dict, *, complete: bool) -> list:
    files = validate_output("files", output)
    paths = {file["path"] for file in files}
    canonical_paths = {PurePosixPath(path.replace("\\", "/")).as_posix().casefold() for path in paths}
    planned = {file["path"] for file in architecture["files"]}
    if len(canonical_paths) != len(files) or not paths <= planned:
        raise ValueError("Feature files contain duplicate or unplanned paths.")
    if not {file["path"] for file in previous} <= paths:
        raise ValueError("Feature output dropped previously generated files.")
    if complete and paths != planned:
        raise ValueError("Final feature output is missing planned files.")
    return files


def _feature_test_cases(model, requirements: dict, architecture: dict, files: list, scope: dict) -> list:
    criteria = scope["acceptance_criteria"]
    ids = {criterion["id"] for criterion in criteria}
    paths = {file["path"] for file in files}
    qa_requirements = deepcopy(requirements)
    qa_requirements.pop("features", None)
    qa_requirements["acceptance_criteria"] = deepcopy(criteria)

    qa_architecture = deepcopy(architecture)
    qa_architecture["files"] = [file for file in qa_architecture["files"] if file["path"] in paths]
    pages = qa_architecture.get("pages", [])
    existing_pages = [page for page in pages if page["path"] in paths]
    unavailable_ids = (
        {test_id for page in pages for test_id in page.get("test_ids", [])}
        - {test_id for page in existing_pages for test_id in page.get("test_ids", [])}
    )
    coverage = architecture["design"].get("criteria_coverage", {})
    active_criteria = set(ids)
    for feature in requirements.get("features", []):
        if feature["id"] == scope["id"]:
            break
        active_criteria.update(feature["criteria"])
    active_ids = {
        test_id for criterion in active_criteria for test_id in coverage.get(criterion, [])
    }
    future_ids = {
        test_id for criterion, test_ids in coverage.items() if criterion not in active_criteria
        for test_id in test_ids
    }
    # A shared selector or a required current selector must remain testable,
    # even if the current implementation does not create its element yet.
    unavailable_ids = (unavailable_ids | future_ids) - active_ids
    if "pages" in qa_architecture:
        qa_architecture["pages"] = [
            {**page, "test_ids": [test_id for test_id in page.get("test_ids", [])
                                 if test_id not in unavailable_ids]}
            for page in existing_pages
        ]
    qa_architecture["test_ids"] = {
        name: test_id for name, test_id in qa_architecture["test_ids"].items()
        if test_id not in unavailable_ids
    }
    if "required_test_ids" in qa_requirements:
        qa_requirements["required_test_ids"] = [
            test_id for test_id in qa_requirements["required_test_ids"] if test_id not in unavailable_ids
        ]
    design = qa_architecture["design"]
    if "criteria_coverage" in design:
        design["criteria_coverage"] = {
            criterion: [test_id for test_id in test_ids if test_id not in unavailable_ids]
            for criterion, test_ids in design["criteria_coverage"].items() if criterion in ids
        }

    cases = validate_output("test_cases", {
        "cases": QAAgent(model).run(qa_requirements, qa_architecture)
    })["cases"]
    if {case["criterion_id"] for case in cases} != ids or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Feature QA did not cover exactly its criteria with unique cases.")
    for case in cases:
        if any(step["op"] == "goto" and step["path"] not in paths for step in case["steps"]):
            raise ValueError("Feature QA targets a page that has not been generated.")
        case["id"] = f"{scope['id']}:{case['id']}"
    return cases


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
                message = f"{name} failed [{category}]. {detail}" if name == "QA" else f"{name} failed. {detail}"
                emit(name, "error", message, category=category, detail=detail)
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

    def clear_file_reports() -> None:
        for key in ("test_report", "review_report", "revision_decision"):
            reports.pop(key, None)

    def record_feature_metrics(
        scope: dict, new_cases: list | None, feature_started: float, deferred_tests: list[dict],
    ) -> None:
        elapsed_seconds = time.monotonic() - feature_started
        report = reports.get("test_report")
        counts = {"feature_tests": None, "regression_tests": None}
        if new_cases is not None and report is not None:
            current_ids = {case["id"] for case in new_cases}
            for key, current in (("feature_tests", True), ("regression_tests", False)):
                cases = [case for case in report["cases"] if (case["id"] in current_ids) == current]
                passed = sum(case["status"] == "passed" for case in cases)
                counts[key] = {"passed": passed, "failed": len(cases) - passed, "total": len(cases)}

        metrics = {
            "feature_id": scope["id"],
            "feature_title": scope["title"],
            "elapsed_seconds": elapsed_seconds,
            **counts,
        }
        if deferred_tests:
            metrics["deferred_tests"] = deferred_tests
        reports.setdefault("feature_metrics", []).append(metrics)
        tests = counts["feature_tests"]
        summary = f"{tests['passed']}/{tests['total']} feature tests passed" if tests else "no runner report"
        emit("Developer", "feature_metrics",
             f"Feature {scope['id']} took {elapsed_seconds:.3f}s: {summary}.", **deepcopy(metrics))

    def verify(test_cases: list, *, final: bool = True, feature_build: bool = False) -> list[dict]:
        nonlocal files
        last_revision = {}  # the reports the last revision fixed, and whether it changed files
        while True:
            test_report = stage("TestRunner", check, files, test_cases)
            reports["test_report"] = test_report
            if any(
                case.get("message", "") == "Skipped: total test suite time budget exceeded."
                for case in test_report["cases"]
            ):
                raise _StopProject("Browser test suite time budget reached.")
            if not final and test_report["passed"]:
                return []
            review_report = {"approved": True, "issues": []}
            if final:
                review_report = stage(
                    "Reviewer",
                    lambda: ReviewerAgent(model).run(requirements, architecture, files),
                    schema="review_report",
                )
                reports["review_report"] = review_report
            check_time()
            max_revisions = DEFAULT_MAX_REVISIONS
            if feature_build and final and test_report["passed"] and not review_report["approved"]:
                max_revisions += 1
            limit_reached = revisions >= max_revisions
            decision = stage(
                "RevisionPolicy",
                lambda: decide_revision(
                    test_report,
                    review_report,
                    revisions,
                    max_revisions=max_revisions,
                    elapsed_seconds=time.monotonic() - started,
                    timeout_seconds=timeout_seconds,
                    **last_revision,
                ),
                schema="revision_decision",
            )
            no_progress = no_progress_reason(test_report, review_report, **last_revision) is not None
            reason = _safe_revision_reason(
                decision, test_report, review_report,
                limit_reached=limit_reached,
                budget_reached=time.monotonic() >= deadline,
                no_progress=no_progress,
            )
            deferred = []
            if not decision["retry"] and feature_build and not final and no_progress:
                stop_reason = "Revision made no progress."
                if limit_reached:
                    stop_reason += " Revision limit reached."
                deferred = [
                    {"test_id": case["id"], "criterion_id": case["criterion_id"], "reason": stop_reason}
                    for case in test_report["cases"] if case["status"] == "failed"
                ]
                if deferred:
                    reason = (f"Continue: {stop_reason} Deferred {len(deferred)} unresolved test(s) "
                              "until final verification.")
            reports["revision_decision"] = {"retry": decision["retry"], "reason": reason}
            emit("RevisionPolicy", "decision", reason, retry=decision["retry"], reason=reason)
            check_time()
            if deferred:
                return deferred
            if not decision["retry"]:
                if test_report["passed"] and review_report["approved"]:
                    return []
                if limit_reached:
                    raise _StopProject("Revision limit reached.")
                if no_progress:
                    raise _StopProject("Revision made no progress.")
                raise RuntimeError("Revision policy declined another attempt.")

            def revise_current():
                updated = revise(requirements, architecture, deepcopy(files), test_report, review_report)
                if feature_build:
                    return _validate_feature_files(updated, files, architecture, complete=final)
                return updated

            extra_revision = revisions == DEFAULT_MAX_REVISIONS
            before = files
            files = stage("Revision", revise_current, schema="files")
            last_revision = {"previous_test_report": test_report, "previous_review_report": review_report,
                             "last_revision_changed": files != before}
            clear_file_reports()
            if extra_revision:
                emit("Revision", "extra_revision", "Extra final review revision used.")

    try:
        requirements = stage("Manager", lambda: ManagerAgent(model).run(request), schema="requirements")
        reports["requirements"] = requirements
        scopes = _feature_scopes(requirements)
        if scopes:
            developer = DeveloperAgent(model)
            try:
                signature(developer.run).bind(requirements, {}, files=None, feature=scopes[0]["id"])
            except (TypeError, ValueError):
                emit("FeaturePlanning", "error", "Feature builds require an incremental Developer interface.",
                     category="incremental_developer_unavailable")
                raise RuntimeError("Incremental Developer interface unavailable.") from None
        architecture = stage(
            "Architect", lambda: ArchitectAgent(model).run(requirements), schema="architecture"
        )
        reports["architecture"] = architecture

        if not scopes:
            files = stage(
                "Developer", lambda: DeveloperAgent(model).run(requirements, architecture), schema="files"
            )
            reports["test_cases"] = stage(
                "QA", lambda: {"cases": QAAgent(model).run(requirements, architecture)}, schema="test_cases"
            )
            verify(reports["test_cases"]["cases"])
        else:
            test_cases = []
            deferred_test_ids = set()
            for index, scope in enumerate(scopes):
                check_time()
                feature_started = time.monotonic()
                feature_id = scope["id"]
                final = index == len(scopes) - 1
                emit("Developer", "feature", f"Developing feature {feature_id} ({index + 1}/{len(scopes)}).",
                     feature=feature_id, feature_index=index + 1, feature_count=len(scopes))

                def develop_feature():
                    output = developer.run(
                        deepcopy(requirements), deepcopy(architecture),
                        files=deepcopy(files) if index else None, feature=feature_id,
                    )
                    return _validate_feature_files(output, files, architecture, complete=final)

                new_cases = None
                deferred_tests = []
                try:
                    files = stage("Developer", develop_feature)
                    clear_file_reports()
                    new_cases = stage("QA", _feature_test_cases, model, requirements, architecture, files, scope)
                    test_cases = test_cases + new_cases
                    reports["test_cases"] = {"cases": list(test_cases)}
                    active_cases = test_cases if final else [
                        case for case in test_cases if case["id"] not in deferred_test_ids
                    ]
                    deferred_tests = verify(active_cases, final=final, feature_build=True)
                    deferred_test_ids.update(case["test_id"] for case in deferred_tests)
                finally:
                    record_feature_metrics(scope, new_cases, feature_started, deferred_tests)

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
