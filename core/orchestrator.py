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
from core import llm as shared_llm
from core.revision_policy import DEFAULT_MAX_REVISIONS, DEFAULT_TIMEOUT_SECONDS, decide_revision
from core.schemas import LLMCallable, SchemaValidationError, validate_output
from testing.runner import TestRunner

StatusCallback = Callable[[dict], None]
DocumentationHook = Callable[[dict, dict, list], str]


class _StopProject(Exception):
    """A time budget or revision limit stopped the pipeline."""


def run_project(
    request: str,
    llm: LLMCallable | None = None,
    *,
    on_event: StatusCallback | None = None,
    documentation: DocumentationHook | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> dict:
    """Return a FinalResult. Time is checked between synchronous stages."""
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
        with shared_llm.project_budget(deadline) as budget:
            try:
                output = operation(*args)
                if schema is not None:
                    output = validate_output(schema, output)
            except Exception as exc:
                if budget.blocked or time.monotonic() >= deadline:
                    emit(name, "error", f"{name} stopped at the project time budget.")
                    raise _StopProject("Project time budget reached.") from None
                if isinstance(exc, SchemaValidationError):
                    emit(name, "error", f"{name} failed output validation.")
                else:
                    emit(name, "error", f"{name} failed.")
                raise

        if name == "Revision":
            revisions += 1
        emit(name, "completed", f"{name} completed.")
        return output

    def check(files: list, cases: list) -> dict:
        report = validate_output("test_report", TestRunner().run(files, cases))
        if any(case.get("message", "").startswith("browser error:") for case in report["cases"]):
            raise RuntimeError("Browser execution failed.")
        return report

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
        architecture = stage(
            "Architect", lambda: ArchitectAgent(model).run(requirements), schema="architecture"
        )
        files = stage(
            "Developer",
            lambda: DeveloperAgent(model).run(requirements, architecture),
            schema="files",
        )
        test_cases = stage(
            "QA",
            lambda: {"cases": QAAgent(model).run(requirements, architecture)},
            schema="test_cases",
        )["cases"]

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
            reports["revision_decision"] = decision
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
            reports.clear()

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
