import json
from unittest.mock import Mock

import pytest

from core import orchestrator
from core.schemas import validate_output

REQUEST = "Build a counter."
REQUIREMENTS = {
    "id": "counter",
    "description": REQUEST,
    "acceptance_criteria": [{"id": "AC-1", "text": "The count starts at 0."}],
}
ARCHITECTURE = {
    "stack": {"languages": ["HTML"], "frameworks": []},
    "files": [{"path": "index.html", "purpose": "Counter"}],
    "design": {},
    "test_ids": {"count": "count"},
}
CASES = [{
    "id": "TC-1", "criterion_id": "AC-1", "description": "Check the initial count.",
    "steps": [{"op": "assert_text", "test_id": "count", "equals": "0"}],
}]


def app(version):
    return [{"path": "index.html", "content": f"<output>{version}</output>"}]


def make_test_report(passed, message="Expected 0."):
    return {
        "passed": passed,
        "cases": [{
            "id": "TC-1", "criterion_id": "AC-1", "description": "Check the initial count.",
            "status": "passed" if passed else "failed", "message": "" if passed else message,
        }],
        "errors": [] if passed else [{"case_id": "TC-1", "message": message}],
    }



def mock_pipeline(monkeypatch, *, qa=(True,), approved=(True,)):
    calls = Mock()
    for agent, output in {
        "ManagerAgent": REQUIREMENTS,
        "ArchitectAgent": ARCHITECTURE,
        "DeveloperAgent": app(0),
        "QAAgent": CASES,
    }.items():
        mock = getattr(calls, agent)
        mock.return_value = output
        monkeypatch.setattr(orchestrator, agent, Mock(return_value=Mock(run=mock)))

    for name, outputs in {
        "TestRunner": [make_test_report(value) for value in qa],
        "ReviewerAgent": [{"approved": value, "issues": []} for value in approved],
        "RevisionAgent": [{"files": app(1)}, {"files": app(2)}],
    }.items():
        mock = getattr(calls, name)
        mock.side_effect = outputs
        monkeypatch.setattr(orchestrator, name, Mock(return_value=Mock(run=mock)))

    calls.documentation.return_value = "Mock documentation."
    return calls


@pytest.mark.parametrize(
    "qa,approved,expected_status,revisions",
    [
        ((True,), (True,), "success", 0),
        ((False, True), (True, True), "success", 1),
        ((True, True), (False, True), "success", 1),
        ((False, False, False), (False, False, False), "stopped", 2),
    ],
)
def test_pipeline(monkeypatch, qa, approved, expected_status, revisions):
    calls = mock_pipeline(monkeypatch, qa=qa, approved=approved)
    events = []
    llm = Mock()
    result = orchestrator.run_project(
        REQUEST, llm=llm, on_event=events.append, documentation=calls.documentation
    )

    assert validate_output("final_result", result) == result
    assert result["status"] == expected_status
    assert result["revisions"] == revisions
    assert result["files"] == app(revisions)
    assert result["reports"]["requirements"] == REQUIREMENTS
    assert result["reports"]["architecture"] == ARCHITECTURE
    assert result["reports"]["test_cases"] == {"cases": CASES}
    assert result["reports"]["test_report"] == make_test_report(qa[-1])
    assert result["reports"]["review_report"]["approved"] is approved[-1]
    assert result["reports"]["revision_decision"]["retry"] is False

    expected_calls = ["ManagerAgent", "ArchitectAgent", "DeveloperAgent", "QAAgent"]
    expected_stages = ["Manager", "Architect", "Developer", "QA"]
    for version in range(revisions + 1):
        expected_calls.extend(["TestRunner", "ReviewerAgent"])
        expected_stages.extend(["TestRunner", "Reviewer", "RevisionPolicy"])
        assert calls.TestRunner.call_args_list[version].args == (app(version), CASES)
        assert calls.ReviewerAgent.call_args_list[version].args[-1] == app(version)
        if version < revisions:
            expected_calls.append("RevisionAgent")
            expected_stages.append("Revision")
            assert calls.RevisionAgent.call_args_list[version].args == (
                REQUIREMENTS, ARCHITECTURE, app(version), make_test_report(qa[version]),
                {"approved": approved[version], "issues": []},
            )

    if expected_status == "success":
        expected_calls.append("documentation")
        expected_stages.append("Documentation")
        calls.documentation.assert_called_once_with(REQUIREMENTS, ARCHITECTURE, app(revisions))
        assert result["reports"]["documentation"] == "Mock documentation."
    else:
        assert revisions == 2
        calls.documentation.assert_not_called()
        assert "Revision limit reached." in result["logs"]

    assert [item[0] for item in calls.mock_calls] == expected_calls
    assert [(item["stage"], item["event"]) for item in events if item["event"] in {"started", "completed"}] == [
        (name, event) for name in expected_stages for event in ("started", "completed")
    ]
    assert [item["revisions"] for item in events if item["stage"] == "Revision"] == [
        count for index in range(revisions) for count in (index, index + 1)
    ]
    assert events[-1]["event"] == "finished"
    assert events[-1]["status"] == expected_status
    llm.assert_not_called()


@pytest.mark.parametrize("agent", ["RevisionAgent", "TestRunner"])
def test_stage_exception_never_leaks_details_or_retries(monkeypatch, agent):
    calls = mock_pipeline(monkeypatch, qa=(False,))
    getattr(calls, agent).side_effect = RuntimeError("provider secret")
    events = []

    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["status"] == "failed"
    assert result["files"] == app(0)
    assert result["revisions"] == 0
    assert "provider secret" not in json.dumps([result["logs"], events])
    if agent == "TestRunner":
        calls.RevisionAgent.assert_not_called()
        calls.ReviewerAgent.assert_not_called()
    else:
        calls.RevisionAgent.assert_called_once()


def test_llm_error_from_real_manager_is_safe(monkeypatch):
    runner = Mock()
    monkeypatch.setattr(orchestrator, "TestRunner", runner)
    llm = Mock(side_effect=RuntimeError("provider secret"))

    result = orchestrator.run_project(REQUEST, llm=llm)

    assert result["status"] == "failed"
    assert result["files"] == []
    assert result["revisions"] == 0
    assert "Manager failed. The stage could not complete successfully." in result["logs"]
    assert "provider secret" not in json.dumps(result)
    llm.assert_called_once()
    runner.assert_not_called()


@pytest.mark.parametrize("message", ["browser error: navigation failed", "Assertion failed"])
def test_reported_case_failure_reaches_revision(monkeypatch, message):
    calls = mock_pipeline(monkeypatch, qa=(False, True), approved=(True, True))
    failed = make_test_report(False, message)
    calls.TestRunner.side_effect = [failed, make_test_report(True)]

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "success"
    assert result["revisions"] == 1
    assert calls.RevisionAgent.call_args.args[3] == failed


def test_runner_setup_exception_is_fatal(monkeypatch):
    from testing.runner import TestRunnerError

    calls = mock_pipeline(monkeypatch)
    calls.TestRunner.side_effect = TestRunnerError("Browser unavailable")

    assert orchestrator.run_project(REQUEST)["status"] == "failed"
    calls.RevisionAgent.assert_not_called()
    calls.ReviewerAgent.assert_not_called()


def test_runner_suite_budget_stops_without_revision(monkeypatch):
    calls = mock_pipeline(monkeypatch)
    calls.TestRunner.side_effect = [
        make_test_report(False, "Skipped: total test suite time budget exceeded.")
    ]

    assert orchestrator.run_project(REQUEST)["status"] == "stopped"
    calls.RevisionAgent.assert_not_called()
    calls.ReviewerAgent.assert_not_called()


def test_time_budget_checks_between_stages(monkeypatch):
    calls = mock_pipeline(monkeypatch)
    clock = Mock(side_effect=[10, 10, 11, 13])
    monkeypatch.setattr(orchestrator.time, "monotonic", clock)

    result = orchestrator.run_project(REQUEST, timeout_seconds=2)

    assert result["status"] == "stopped"
    assert result["revisions"] == 0
    calls.ManagerAgent.assert_called_once()
    calls.ArchitectAgent.assert_called_once()
    calls.DeveloperAgent.assert_not_called()
    assert result["reports"] == {"requirements": REQUIREMENTS, "architecture": ARCHITECTURE}
    assert "Project time budget reached." in result["logs"]


def test_invalid_revision_output_preserves_completed_files(monkeypatch):
    calls = mock_pipeline(monkeypatch, qa=(False,))
    calls.RevisionAgent.side_effect = [{"files": [{"path": "index.html"}]}]

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "failed"
    assert result["files"] == app(0)
    assert result["revisions"] == 0
    assert "Revision failed. The output did not match the expected schema." in result["logs"]


def test_missing_documentation_keeps_core_success(monkeypatch):
    mock_pipeline(monkeypatch)
    events = []

    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["status"] == "success"
    assert "documentation" not in result["reports"]
    assert events[-2]["stage"] == "Documentation"
    assert events[-2]["event"] == "skipped"


def test_callback_error_does_not_break_pipeline(monkeypatch):
    mock_pipeline(monkeypatch)
    callback = Mock(side_effect=RuntimeError("private data"))

    result = orchestrator.run_project(REQUEST, on_event=callback)

    assert result["status"] == "success"
    assert "Status callback failed. Further events were disabled." in result["logs"]
    assert "private data" not in json.dumps(result)
    callback.assert_called_once()


def test_documentation_cannot_mutate_evaluated_files(monkeypatch):
    mock_pipeline(monkeypatch)

    def document(requirements, architecture, files):
        files[0]["path"] = "../changed.html"
        files[0]["content"] = "Changed after evaluation."
        return "Mock documentation."

    result = orchestrator.run_project(REQUEST, documentation=document)

    assert result["status"] == "success"
    assert result["files"] == app(0)
    assert result["reports"]["documentation"] == "Mock documentation."


@pytest.mark.parametrize("pass_wrapper", [False, True])
def test_llm_retry_budget_stops_project_through_agent(monkeypatch, pass_wrapper):
    from urllib.error import HTTPError

    from core import llm as client

    monkeypatch.setenv("LLM_API_URL", "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    monkeypatch.setenv("LLM_API_KEY", "fake-key")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "30")
    monkeypatch.setattr(client.time, "monotonic", lambda: 10.0)
    sleep = Mock()
    monkeypatch.setattr(client.time, "sleep", sleep)
    opener = Mock()
    opener.open.side_effect = HTTPError(
        "https://example.invalid/v1/chat/completions", 429, "upstream secret",
        {"Retry-After": "15"}, None,
    )
    monkeypatch.setattr(client, "build_opener", lambda _: opener)
    events = []

    def wrapped(prompt):
        return client.llm(prompt)

    result = orchestrator.run_project(
        REQUEST, llm=wrapped if pass_wrapper else None, on_event=events.append, timeout_seconds=2
    )

    assert validate_output("final_result", result) == result
    assert result["status"] == "stopped"
    assert result["revisions"] == 0 and result["files"] == []
    assert "Project time budget reached." in result["logs"]
    assert "upstream secret" not in json.dumps(events)
    assert events[-1]["status"] == "stopped"
    opener.open.assert_called_once()
    assert opener.open.call_args.kwargs["timeout"] == 2.0
    sleep.assert_not_called()


def test_wrapped_llm_error_has_safe_category(monkeypatch):
    from core import llm as client

    events = []
    llm = Mock(side_effect=client.LLMConfigurationError("private key from provider"))
    result = orchestrator.run_project(REQUEST, llm=llm, on_event=events.append)

    error = next(event for event in events if event["stage"] == "Manager" and event["event"] == "error")
    assert error["category"] == "llm_configuration"
    assert error["detail"] == "Check the language model configuration."
    assert error["message"] in result["logs"]
    assert "private key from provider" not in json.dumps([result["logs"], events])


def test_revision_reasons_keep_history_without_model_ids(monkeypatch):
    calls = mock_pipeline(monkeypatch, qa=(False, False, True))
    report = make_test_report(False)
    report["cases"][0]["id"] = "private-case-identifier"
    calls.TestRunner.side_effect = [report, report, make_test_report(True)]
    calls.ReviewerAgent.side_effect = [
        {"approved": False, "issues": [{
            "id": "private-review-identifier", "severity": "high", "category": "quality",
            "file": "index.html", "description": "private model output", "suggestion": "Fix",
        }]},
        {"approved": True, "issues": []},
        {"approved": True, "issues": []},
    ]
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    reasons = [e for e in events if e["event"] == "decision"]
    assert [(e["revisions"], e["retry"], e["reason"]) for e in reasons] == [
        (0, True, "Retry: 1 failing test case(s); review not approved (1 reported issue(s))."),
        (1, True, "Retry: 1 failing test case(s)."),
        (2, False, "Stop: tests passed and review approved."),
    ]
    assert all(e["reason"] in result["logs"] for e in reasons)
    assert "private-" not in json.dumps([result["logs"], events])
    assert "private model output" not in json.dumps([result["logs"], events])
    assert result["reports"]["revision_decision"]["reason"] == reasons[-1]["reason"]


def test_llm_retry_reaches_project_callback(monkeypatch):
    from urllib.error import HTTPError

    from core import llm as client

    monkeypatch.setenv("LLM_API_URL", "https://example.invalid/v1/chat/completions")
    monkeypatch.setenv("LLM_MODEL", "fake-model")
    monkeypatch.setenv("LLM_API_KEY", "fake-key")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    monkeypatch.setattr(client.time, "sleep", Mock())
    opener = Mock()
    opener.open.side_effect = [
        HTTPError("https://example.invalid", 503, "upstream secret", {}, None),
        HTTPError("https://example.invalid", 401, "upstream secret", {}, None),
    ]
    monkeypatch.setattr(client, "build_opener", lambda _: opener)
    events = []

    result = orchestrator.run_project(REQUEST, on_event=events.append)

    retry = next(event for event in events if event["event"] == "retry")
    assert retry["stage"] == "Manager"
    assert retry["attempt"] == 2 and retry["wait_seconds"] == 0.5
    assert retry["reason"] == "LLM endpoint returned HTTP 503."
    assert retry["message"] in result["logs"]
    assert "upstream secret" not in json.dumps([result["logs"], events])


def test_invalid_qa_output_only_keeps_validated_intermediates(monkeypatch):
    calls = mock_pipeline(monkeypatch)
    calls.QAAgent.return_value = [{"id": "incomplete"}]

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "failed"
    assert result["reports"] == {"requirements": REQUIREMENTS, "architecture": ARCHITECTURE}
    calls.TestRunner.assert_not_called()


def test_failure_after_revision_clears_stale_reports_but_keeps_intermediates(monkeypatch):
    calls = mock_pipeline(monkeypatch)
    calls.TestRunner.side_effect = [make_test_report(False), RuntimeError("Runner unavailable")]

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "failed"
    assert result["revisions"] == 1
    assert result["files"] == app(1)
    assert result["reports"] == {
        "requirements": REQUIREMENTS,
        "architecture": ARCHITECTURE,
        "test_cases": {"cases": CASES},
    }


@pytest.mark.parametrize("features", [{}, {"features": []}])
def test_feature_planning_keeps_legacy_scope(features):
    assert orchestrator._feature_scopes({**REQUIREMENTS, **features}) == []


def test_feature_planning_preserves_feature_and_criteria_order():
    first = {"id": "AC-1", "text": "First"}
    second = {"id": "AC-2", "text": "Second"}
    requirements = {**REQUIREMENTS, "acceptance_criteria": [first, second], "features": [
        {"id": "F-2", "title": "Second", "criteria": ["AC-2"]},
        {"id": "F-1", "title": "First", "criteria": ["AC-1"]},
    ]}
    scopes = orchestrator._feature_scopes(validate_output("requirements", requirements))
    assert [s["id"] for s in scopes] == ["F-2", "F-1"]
    assert [s["acceptance_criteria"] for s in scopes] == [[second], [first]]
    requirements["features"] = [{"id": "F-1", "title": "Both", "criteria": ["AC-2", "AC-1"]}]
    assert orchestrator._feature_scopes(validate_output("requirements", requirements))[0]["acceptance_criteria"] == [second, first]


@pytest.mark.parametrize("refs", [["AC-9"], ["AC-1", "AC-1"], ["AC-1"], []])
def test_feature_planning_rejects_invalid_coverage(refs):
    with pytest.raises(orchestrator.SchemaValidationError):
        validate_output("requirements", {
            **REQUIREMENTS,
            "acceptance_criteria": [*REQUIREMENTS["acceptance_criteria"], {"id": "AC-2", "text": "Other"}],
            "features": [{"id": "F-1", "title": "Feature", "criteria": refs}],
        })


@pytest.mark.parametrize("features", [[], [{"id": "F-1", "title": "Counter", "criteria": ["AC-1"]}]])
def test_shared_feature_contract_at_pipeline_boundary(monkeypatch, features):
    calls = mock_pipeline(monkeypatch)
    calls.ManagerAgent.return_value = {**REQUIREMENTS, "features": features}
    events = []

    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["reports"]["requirements"]["features"] == features
    if features:
        assert result["status"] == "failed"
        assert any(e.get("category") == "incremental_developer_unavailable" for e in events)
        calls.DeveloperAgent.assert_not_called()
    else:
        assert result["status"] == "success"
        calls.DeveloperAgent.assert_called_once()
