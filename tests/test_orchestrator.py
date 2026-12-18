import json
from unittest.mock import Mock

import pytest

from agents.qa import QAAgentError, qa_error_category
from core import llm as shared_llm, orchestrator
from core.schemas import SchemaValidationError, validate_output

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
    assert retry["attempt"] == 2 and retry["wait_seconds"] == 30.0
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

    def legacy_developer(requirements, architecture):
        return calls.DeveloperAgent(requirements, architecture)

    monkeypatch.setattr(orchestrator, "DeveloperAgent", Mock(return_value=Mock(run=legacy_developer)))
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


@pytest.fixture
def feature_pipeline(monkeypatch):
    calls = mock_pipeline(monkeypatch)
    requirements = {
        **REQUIREMENTS,
        "acceptance_criteria": [*REQUIREMENTS["acceptance_criteria"], {"id": "AC-2", "text": "View details."}],
        "features": [
            {"id": "F-2", "title": "Counter", "criteria": ["AC-1"]},
            {"id": "F-1", "title": "Details", "criteria": ["AC-2"]},
        ],
    }
    architecture = {
        **ARCHITECTURE,
        "files": [*ARCHITECTURE["files"], {"path": "details.html", "purpose": "Details", "depends_on": ["index.html"]}],
        "pages": [
            {"path": "index.html", "title": "Counter", "test_ids": ["count"]},
            {"path": "details.html", "title": "Details", "test_ids": ["details"]},
        ],
        "test_ids": {"count": "count", "details": "details"},
        "design": {"criteria_coverage": {"AC-1": ["count"], "AC-2": ["details"]}},
    }
    calls.ManagerAgent.return_value = requirements
    calls.ArchitectAgent.return_value = architecture
    details = {"path": "details.html", "content": "<output>Details</output>"}
    calls.DeveloperAgent.side_effect = [app(0), [*app(2), details]]

    def developer(requirements, architecture, *, files=None, feature=None):
        return calls.DeveloperAgent(requirements, architecture, files=files, feature=feature)

    monkeypatch.setattr(orchestrator, "DeveloperAgent", Mock(return_value=Mock(run=developer)))
    calls.QAAgent.side_effect = [
        CASES,
        [{
            **CASES[0], "criterion_id": "AC-2",
            "steps": [
                {"op": "goto", "path": "details.html"},
                {"op": "assert_text", "test_id": "details", "equals": "Details"},
            ],
        }],
    ]

    def runner(_files, cases):
        return {
            "passed": True,
            "cases": [{
                "id": case["id"], "criterion_id": case["criterion_id"],
                "description": case["description"], "status": "passed", "message": "",
            } for case in cases],
            "errors": [],
        }

    calls.TestRunner.side_effect = runner
    return calls, requirements, architecture, details


@pytest.mark.parametrize(
    "message,category",
    [
        ("within.test_id must not be the same as", "self_scoped_within"),
        ("architecture.pages only lists on", "wrong_page"),
        ("uses an unknown test id", "unknown_test_id"),
        ("has an unknown criterion_id", "unknown_criterion_id"),
        ("No test case covers acceptance criteria", "missing_criterion_coverage"),
        ("is not valid JSON", "invalid_json"),
        (" step[0] rejected", "invalid_step"),
        ("cases[0] rejected", "invalid_shape"),
        ("unrecognized QA validation error", "qa_validation"),
    ],
)
def test_feature_qa_error_reports_safe_category(feature_pipeline, message, category, caplog):
    calls, _, _, _ = feature_pipeline
    error = QAAgentError(f"{message}: private-test-id private-key private-prompt private-output")
    calls.QAAgent.side_effect = error
    events = []

    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["status"] == "failed"
    calls.DeveloperAgent.assert_called_once()
    calls.TestRunner.assert_not_called()
    event, = [event for event in events if event["event"] == "error" and event["stage"] == "QA"]
    assert event["stage"] == "QA"
    assert event["category"] == category
    assert event["detail"] == qa_error_category(error)[1]
    assert event["message"] == f"QA failed [{category}]. {event['detail']}"
    assert event["message"] in result["logs"]
    emitted = json.dumps([result["logs"], events]) + caplog.text
    for secret in ("private-test-id", "private-key", "private-prompt", "private-output"):
        assert secret not in emitted


@pytest.mark.parametrize(
    "error_type,category",
    [
        (shared_llm.LLMConfigurationError, "llm_configuration"),
        (shared_llm.LLMRequestError, "llm_request"),
        (SchemaValidationError, "schema_validation"),
    ],
)
@pytest.mark.parametrize("explicit_cause", [True, False])
def test_qa_error_preserves_underlying_category(monkeypatch, error_type, category, explicit_cause):
    calls = mock_pipeline(monkeypatch)

    def fail_qa(*args):
        try:
            raise error_type("private provider value")
        except error_type as exc:
            error = QAAgentError("uses an unknown test id: private-test-id")
            if explicit_cause:
                raise error from exc
            raise error

    calls.QAAgent.side_effect = fail_qa
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    event, = [event for event in events if event["event"] == "error" and event["stage"] == "QA"]
    assert event["stage"] == "QA"
    assert event["category"] == category
    assert event["message"] in result["logs"]
    assert f"[{category}]" in event["message"]
    assert "private" not in json.dumps([result["logs"], events])
    assert result["status"] == "failed"
    calls.TestRunner.assert_not_called()


@pytest.mark.parametrize("stage", ["QA", "Developer"])
def test_unknown_stage_error_uses_generic_category(monkeypatch, stage):
    calls = mock_pipeline(monkeypatch)
    error = RuntimeError("private runtime value") if stage == "QA" else QAAgentError("private-test-id is not valid JSON")
    getattr(calls, f"{stage}Agent").side_effect = error
    events = []

    result = orchestrator.run_project(REQUEST, on_event=events.append)

    event, = [event for event in events if event["event"] == "error" and event["stage"] == stage]
    assert event["stage"] == stage
    assert event["category"] == "stage_failure"
    assert event["detail"] == "The stage could not complete successfully."
    assert event["message"] in result["logs"]
    assert "private" not in json.dumps([result["logs"], events])
    assert result["status"] == "failed"
    calls.TestRunner.assert_not_called()


def test_feature_order_cumulative_qa_and_final_delivery(feature_pipeline):
    calls, requirements, architecture, details = feature_pipeline
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append, documentation=calls.documentation)

    assert result["status"] == "success", result["logs"]
    assert result["files"] == [*app(2), details]
    calls.ManagerAgent.assert_called_once()
    calls.ArchitectAgent.assert_called_once_with(requirements)
    for index, call in enumerate(calls.DeveloperAgent.call_args_list):
        assert call.args == (requirements, architecture)
        assert call.kwargs == {"files": app(0) if index else None, "feature": ["F-2", "F-1"][index]}
    first_qa, second_qa = [call.args for call in calls.QAAgent.call_args_list]
    assert [c["id"] for c in first_qa[0]["acceptance_criteria"]] == ["AC-1"]
    assert [c["id"] for c in second_qa[0]["acceptance_criteria"]] == ["AC-2"]
    assert first_qa[1]["pages"] == architecture["pages"][:1]
    assert first_qa[1]["test_ids"] == {"count": "count"}
    assert [c["id"] for c in calls.TestRunner.call_args_list[0].args[1]] == ["F-2:TC-1"]
    assert [c["id"] for c in calls.TestRunner.call_args_list[1].args[1]] == ["F-2:TC-1", "F-1:TC-1"]
    assert result["reports"]["test_report"]["passed"]
    calls.ReviewerAgent.assert_called_once_with(requirements, architecture, result["files"])
    calls.documentation.assert_called_once_with(requirements, architecture, result["files"])
    assert [e["feature"] for e in events if e["event"] == "feature"] == ["F-2", "F-1"]


def test_feature_metrics_separate_regression_on_stop(feature_pipeline, monkeypatch):
    calls, _, _, _ = feature_pipeline
    now = [100.0]
    monkeypatch.setattr(orchestrator.time, "monotonic", lambda: now[0])
    passing = calls.TestRunner.side_effect

    def runner(files, cases):
        now[0] += 2.5
        report = passing(files, cases)
        if len(cases) == 2:
            report["passed"] = False
            report["cases"][0]["status"] = "failed"
            report["cases"][0]["message"] = "Skipped: total test suite time budget exceeded."
        return report

    calls.TestRunner.side_effect = runner
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["status"] == "stopped"
    metrics = result["reports"]["feature_metrics"]
    assert metrics == [
        {"feature_id": "F-2", "feature_title": "Counter", "elapsed_seconds": 2.5,
         "feature_tests": {"passed": 1, "failed": 0, "total": 1},
         "regression_tests": {"passed": 0, "failed": 0, "total": 0}},
        {"feature_id": "F-1", "feature_title": "Details", "elapsed_seconds": 2.5,
         "feature_tests": {"passed": 1, "failed": 0, "total": 1},
         "regression_tests": {"passed": 0, "failed": 1, "total": 1}},
    ]
    events = [event for event in events if event["event"] == "feature_metrics"]
    assert [{key: event[key] for key in row} for event, row in zip(events, metrics, strict=True)] == metrics


def test_feature_metrics_without_runner_report(feature_pipeline):
    calls, _, _, _ = feature_pipeline
    calls.DeveloperAgent.side_effect = [app(0), RuntimeError("developer failed")]

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "failed"
    first, second = result["reports"]["feature_metrics"]
    assert first["feature_tests"]["passed"] == 1
    assert second["feature_id"] == "F-1"
    assert second["feature_tests"] is None
    assert second["regression_tests"] is None


def test_feature_revision_hands_updated_files_to_next_feature(feature_pipeline):
    calls, _, _, _ = feature_pipeline
    passing = calls.TestRunner.side_effect
    failure = make_test_report(False, "browser error: navigation")
    failure["errors"][0]["paths"] = ["index.html"]

    def run_tests(files, cases):
        if files == app(0):
            return failure
        return passing(files, cases)

    calls.TestRunner.side_effect = run_tests
    result = orchestrator.run_project(REQUEST)
    assert result["status"] == "success"
    assert result["revisions"] == 1
    assert calls.DeveloperAgent.call_args.kwargs["files"] == app(1)
    assert calls.RevisionAgent.call_args.args[3] == failure
    assert calls.RevisionAgent.call_args.args[4]["issues"] == []
    calls.ReviewerAgent.assert_called_once()


@pytest.mark.parametrize("bad_output", [
    [],
    app(2),
    [*app(2), *app(2)],
    [*app(2), {"path": "../escape.html", "content": "bad"}],
])
def test_invalid_final_files_do_not_replace_previous_state(feature_pipeline, bad_output):
    calls, _, _, _ = feature_pipeline
    calls.DeveloperAgent.side_effect = [app(0), bad_output]
    result = orchestrator.run_project(REQUEST)
    assert result["status"] == "failed"
    assert result["files"] == app(0)
    calls.ReviewerAgent.assert_not_called()


def test_failed_developer_cannot_mutate_prior_files(feature_pipeline):
    from agents.developer import DeveloperAgentError

    calls, _, _, _ = feature_pipeline

    def develop(_requirements, _architecture, *, files, feature):
        if files is None:
            return app(0)
        files[0]["content"] = "unvalidated change"
        raise DeveloperAgentError("Generation failed.")

    calls.DeveloperAgent.side_effect = develop
    result = orchestrator.run_project(REQUEST)
    assert result["status"] == "failed"
    assert result["files"] == app(0)


def test_global_revision_limit_applies_to_final_regression(feature_pipeline):
    calls, _, _, details = feature_pipeline
    passing = calls.TestRunner.side_effect
    # Each failure differs, so every revision made progress and only the limit stops the loop.
    failures = iter(make_test_report(False, f"Earlier feature regressed ({n}).") for n in range(3))
    verified = iter([False, False, True, False])
    calls.TestRunner.side_effect = lambda files, cases: passing(files, cases) if next(verified) else next(failures)
    calls.RevisionAgent.side_effect = [{"files": app(1)}, {"files": app(2)}]
    calls.DeveloperAgent.side_effect = [app(0), [*app(3), details]]
    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "stopped"
    assert result["revisions"] == 2
    assert calls.RevisionAgent.call_count == 2
    assert len(calls.TestRunner.call_args.args[1]) == 2
    assert result["reports"]["test_report"]["passed"] is False


def fail_first_case(report, message):
    case = report["cases"][0]
    case.update(status="failed", message=message)
    report["passed"] = False
    report["errors"] = [{"case_id": case["id"], "criterion_id": case["criterion_id"], "message": message}]
    return report


@pytest.mark.parametrize("final_passed,revision_changed", [(True, True), (False, True), (True, False)])
def test_intermediate_no_progress_defers_failure_until_final(feature_pipeline, final_passed, revision_changed):
    calls, _, _, details = feature_pipeline
    passing = calls.TestRunner.side_effect

    def runner(files, cases):
        report = passing(files, cases)
        if len(cases) == 1 or not final_passed:
            return fail_first_case(report, "Same unresolved failure.")
        return report

    calls.TestRunner.side_effect = runner
    calls.RevisionAgent.side_effect = [
        {"files": app(1 if revision_changed else 0)}, {"files": [*app(3), details]},
    ]
    calls.ReviewerAgent.side_effect = [{"approved": True, "issues": []}] * 2
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["status"] == ("success" if final_passed else "stopped"), result["logs"]
    assert calls.DeveloperAgent.call_count == 2
    assert calls.RevisionAgent.call_count == (1 if final_passed else 2)
    assert calls.ReviewerAgent.call_count == (1 if final_passed else 2)
    final_ids = ["F-2:TC-1", "F-1:TC-1"]
    assert [case["id"] for case in result["reports"]["test_cases"]["cases"]] == final_ids
    for call in calls.TestRunner.call_args_list[2:]:
        assert [case["id"] for case in call.args[1]] == final_ids
    assert result["reports"]["test_report"]["passed"] is final_passed

    first, final = result["reports"]["feature_metrics"]
    assert first["feature_tests"] == {"passed": 0, "failed": 1, "total": 1}
    assert first["deferred_tests"] == [
        {"test_id": "F-2:TC-1", "criterion_id": "AC-1", "reason": "Revision made no progress."},
    ]
    assert final["regression_tests"] == {"passed": int(final_passed), "failed": int(not final_passed), "total": 1}
    metrics_event = next(e for e in events if e["event"] == "feature_metrics")
    assert metrics_event["deferred_tests"] == first["deferred_tests"]
    decision = next(e for e in events if e["event"] == "decision" and e["reason"].startswith("Continue:"))
    assert decision["reason"] in result["logs"]


def test_deferred_failure_does_not_spend_next_feature_revision(feature_pipeline):
    calls, requirements, _, details = feature_pipeline
    requirements["acceptance_criteria"].append({"id": "AC-3", "text": "Check final feature."})
    requirements["features"].append({"id": "F-3", "title": "Final feature", "criteria": ["AC-3"]})
    first_case = {**CASES[0], "steps": [{"op": "assert_text", "test_id": "count", "equals": "0"}]}
    calls.QAAgent.side_effect = [
        [first_case], [{**CASES[0], "criterion_id": "AC-2"}], [{**CASES[0], "criterion_id": "AC-3"}],
    ]
    calls.DeveloperAgent.side_effect = [app(0), [*app(2), details], [*app(3), details]]
    calls.RevisionAgent.side_effect = [{"files": app(1)}]
    passing = calls.TestRunner.side_effect

    def runner(files, cases):
        report = passing(files, cases)
        if files != [*app(3), details] and cases[0]["criterion_id"] == "AC-1":
            return fail_first_case(report, "Still failing.")
        return report

    calls.TestRunner.side_effect = runner
    result = orchestrator.run_project(REQUEST)

    assert (result["status"], result["revisions"]) == ("success", 1), result["logs"]
    calls.RevisionAgent.assert_called_once()
    assert calls.DeveloperAgent.call_count == 3
    assert [[case["criterion_id"] for case in call.args[1]] for call in calls.TestRunner.call_args_list] == [
        ["AC-1"], ["AC-1"], ["AC-2"], ["AC-1", "AC-2", "AC-3"],
    ]
    original = calls.TestRunner.call_args_list[0].args[1][0]
    assert calls.TestRunner.call_args.args[1][0] == result["reports"]["test_cases"]["cases"][0] == original
    assert original["steps"][0]["equals"] == "0"
    assert result["reports"]["feature_metrics"][1]["regression_tests"] == {"passed": 0, "failed": 0, "total": 0}
    calls.ReviewerAgent.assert_called_once()


@pytest.mark.parametrize("same_failure", [True, False])
def test_intermediate_limit_only_continues_with_confirmed_no_progress(feature_pipeline, same_failure):
    calls, requirements, _, details = feature_pipeline
    for index in (3, 4):
        criterion = f"AC-{index}"
        requirements["acceptance_criteria"].append({"id": criterion, "text": f"Check page {index}."})
        requirements["features"].append({"id": f"F-{index}", "title": f"Page {index}", "criteria": [criterion]})
    calls.QAAgent.side_effect = [
        CASES, *[[{**CASES[0], "criterion_id": f"AC-{i}"}] for i in (2, 3, 4)]
    ]
    calls.DeveloperAgent.side_effect = [app(0), [*app(2), details], [*app(4), details], [*app(5), details]]
    calls.RevisionAgent.side_effect = [{"files": app(1)}, {"files": [*app(3), details]}]
    passing = calls.TestRunner.side_effect

    def runner(files, cases):
        report = passing(files, cases)
        if len(cases) == 1 and cases[0]["criterion_id"] in ("AC-1", "AC-2"):
            message = "Still failing."
            if not same_failure and files == [*app(3), details]:
                message = "A different failure."
            return fail_first_case(report, message)
        return report

    calls.TestRunner.side_effect = runner
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert result["status"] == ("success" if same_failure else "stopped")
    assert result["revisions"] == calls.RevisionAgent.call_count == 2
    assert calls.DeveloperAgent.call_count == (4 if same_failure else 2)
    metrics = result["reports"]["feature_metrics"]
    assert metrics[0]["deferred_tests"][0]["test_id"] == "F-2:TC-1"
    if same_failure:
        assert metrics[1]["deferred_tests"] == [
            {"test_id": "F-1:TC-1", "criterion_id": "AC-2",
             "reason": "Revision made no progress. Revision limit reached."},
        ]
        assert metrics[2]["regression_tests"] == {"passed": 0, "failed": 0, "total": 0}
        assert metrics[3]["regression_tests"] == {"passed": 3, "failed": 0, "total": 3}
        assert [[case["id"] for case in call.args[1]] for call in calls.TestRunner.call_args_list] == [
            ["F-2:TC-1"], ["F-2:TC-1"], ["F-1:TC-1"], ["F-1:TC-1"], ["F-3:TC-1"],
            ["F-2:TC-1", "F-1:TC-1", "F-3:TC-1", "F-4:TC-1"],
        ]
        calls.ReviewerAgent.assert_called_once()
    else:
        assert "deferred_tests" not in metrics[1]
        assert "Revision limit reached." in result["logs"]
        calls.ReviewerAgent.assert_not_called()


def test_legacy_no_progress_stops_without_deferring(monkeypatch):
    calls = mock_pipeline(monkeypatch, qa=(False, False), approved=(True, True))
    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "stopped"
    calls.RevisionAgent.assert_called_once()
    assert "Revision made no progress." in result["logs"]
    assert "feature_metrics" not in result["reports"]


def test_one_deadline_stops_next_feature(feature_pipeline, monkeypatch):
    calls, _, _, _ = feature_pipeline
    now = [100]
    passing = calls.TestRunner.side_effect
    monkeypatch.setattr(orchestrator.time, "monotonic", lambda: now[0])

    def run_tests(files, cases):
        now[0] = 103
        return passing(files, cases)

    calls.TestRunner.side_effect = run_tests
    result = orchestrator.run_project(REQUEST, timeout_seconds=2)

    assert result["status"] == "stopped"
    calls.DeveloperAgent.assert_called_once()
    calls.ReviewerAgent.assert_not_called()


def test_final_review_revision_rechecks_every_feature(feature_pipeline):
    calls, _, _, details = feature_pipeline
    calls.ReviewerAgent.side_effect = [
        {"approved": False, "issues": []},
        {"approved": True, "issues": []},
    ]
    calls.RevisionAgent.side_effect = [{"files": [*app(4), details]}]

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "success"
    assert result["files"] == [*app(4), details]
    assert result["revisions"] == 1
    assert calls.ReviewerAgent.call_count == 2
    assert calls.TestRunner.call_count == 3
    assert calls.TestRunner.call_args.args == (result["files"], result["reports"]["test_cases"]["cases"])
    assert len(result["reports"]["test_report"]["cases"]) == 2


@pytest.mark.parametrize(
    "outcome,status,revisions,final_runs",
    [
        ("approved", "success", 3, 2),
        ("unapproved", "stopped", 3, 2),
        ("regression_before", "stopped", 2, 1),
        ("regression_after", "stopped", 3, 2),
        ("deadline", "stopped", 2, 1),
    ],
)
def test_extra_final_review_revision(feature_pipeline, monkeypatch, outcome, status, revisions, final_runs):
    calls, _, _, details = feature_pipeline
    now = [100.0]
    monkeypatch.setattr(orchestrator.time, "monotonic", lambda: now[0])
    passing = calls.TestRunner.side_effect
    calls.RevisionAgent.side_effect = [
        {"files": app(1)}, {"files": app(2)}, {"files": [*app(4), details]},
    ]

    def run_tests(files, cases):
        report = passing(files, cases)
        version = files[0]["content"]
        if version in (app(0)[0]["content"], app(1)[0]["content"]) or (
            outcome == "regression_before" and len(cases) == 2
        ) or (outcome == "regression_after" and files == [*app(4), details]):
            report["passed"] = False
            report["cases"][0].update(status="failed", message=f"Regression on {version}")
        return report

    def review(requirements, architecture, files):
        if outcome == "deadline":
            now[0] = 103.0
        return {"approved": outcome == "approved" and files == [*app(4), details], "issues": []}

    calls.TestRunner.side_effect = run_tests
    calls.ReviewerAgent.side_effect = review
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append, timeout_seconds=3)

    assert (result["status"], result["revisions"]) == (status, revisions)
    assert calls.RevisionAgent.call_count == revisions
    assert calls.ReviewerAgent.call_count == final_runs
    assert calls.TestRunner.call_count == 3 + final_runs
    for call in calls.TestRunner.call_args_list[-final_runs:]:
        assert [case["id"] for case in call.args[1]] == ["F-2:TC-1", "F-1:TC-1"]
    extra = [event for event in events if event["event"] == "extra_revision"]
    assert len(extra) == (revisions == 3)
    if extra:
        assert extra[0]["revisions"] == 3
        assert extra[0]["message"] in result["logs"]
        assert calls.ReviewerAgent.call_args.args[-1] == result["files"] == [*app(4), details]
    if outcome == "deadline":
        assert "Project time budget reached." in result["logs"]
    elif status == "stopped":
        assert "Revision limit reached." in result["logs"]


def test_extra_final_review_revision_respects_no_progress(feature_pipeline):
    calls, _, _, details = feature_pipeline
    passing = calls.TestRunner.side_effect

    def run_tests(files, cases):
        if files == app(0):
            return make_test_report(False)
        return passing(files, cases)

    calls.TestRunner.side_effect = run_tests
    calls.ReviewerAgent.side_effect = [{"approved": False, "issues": []}] * 2
    calls.RevisionAgent.side_effect = [{"files": app(1)}, {"files": [*app(2), details]}]
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert (result["status"], result["revisions"]) == ("stopped", 2)
    assert calls.RevisionAgent.call_count == 2
    assert "Revision made no progress." in result["logs"]
    assert not any(event["event"] == "extra_revision" for event in events)


def test_legacy_review_keeps_two_revision_limit(monkeypatch):
    calls = mock_pipeline(monkeypatch, qa=(True,) * 3, approved=(False,) * 3)
    events = []
    result = orchestrator.run_project(REQUEST, on_event=events.append)

    assert (result["status"], result["revisions"]) == ("stopped", 2)
    assert calls.RevisionAgent.call_count == 2
    assert "Revision limit reached." in result["logs"]
    assert not any(event["event"] == "extra_revision" for event in events)


def test_single_feature_uses_incremental_interface(monkeypatch):
    calls = mock_pipeline(monkeypatch)
    calls.ManagerAgent.return_value = {
        **REQUIREMENTS, "features": [{"id": "F-1", "title": "Counter", "criteria": ["AC-1"]}],
    }

    result = orchestrator.run_project(REQUEST)

    assert result["status"] == "success"
    calls.DeveloperAgent.assert_called_once_with(calls.ManagerAgent.return_value, ARCHITECTURE,
                                                 files=None, feature="F-1")
    calls.ReviewerAgent.assert_called_once()


def test_multifeature_mock_developer_with_real_qa_and_browser(feature_pipeline, monkeypatch):
    from agents.qa import QAAgent
    from testing.runner import TestRunner

    calls, _, _, _ = feature_pipeline
    valid_index = {"path": "index.html", "content": '<output data-testid="count">0</output>'}
    valid_details = {"path": "details.html", "content": '<output data-testid="details">Details</output>'}
    calls.DeveloperAgent.side_effect = [[valid_index], [valid_index, valid_details]]
    qa_responses = [
        {"cases": CASES},
        {"cases": [{
            **CASES[0], "criterion_id": "AC-2",
            "steps": [
                {"op": "goto", "path": "details.html"},
                {"op": "assert_text", "test_id": "details", "equals": "Details"},
            ],
        }]},
    ]
    llm = Mock(side_effect=[json.dumps(response) for response in qa_responses])
    monkeypatch.setattr(orchestrator, "QAAgent", QAAgent)
    monkeypatch.setattr(orchestrator, "TestRunner", TestRunner)

    result = orchestrator.run_project(REQUEST, llm=llm)

    assert result["status"] == "success", result["logs"]
    assert result["files"] == [valid_index, valid_details]
    assert result["revisions"] == 0
    assert llm.call_count == 2
    assert [case["criterion_id"] for case in result["reports"]["test_report"]["cases"]] == ["AC-1", "AC-2"]
    assert result["reports"]["test_report"]["passed"]


def test_single_page_feature_qa_hides_future_targets_but_keeps_missing_current(monkeypatch):
    requirements = {
        **REQUIREMENTS,
        "acceptance_criteria": [*REQUIREMENTS["acceptance_criteria"], {"id": "AC-2", "text": "Search."}],
        "features": [
            {"id": "F-1", "title": "Counter", "criteria": ["AC-1"]},
            {"id": "F-2", "title": "Search", "criteria": ["AC-2"]},
        ],
        "required_test_ids": ["count", "search", "nav"],
    }
    architecture = {
        **ARCHITECTURE,
        "pages": [{"path": "index.html", "title": "App", "test_ids": ["count", "search", "nav"]}],
        "test_ids": {"count": "count", "search": "search", "nav": "nav"},
        "design": {"criteria_coverage": {"AC-1": ["count", "nav"], "AC-2": ["search", "nav"]}},
    }
    qa = Mock()
    monkeypatch.setattr(orchestrator, "QAAgent", Mock(return_value=Mock(run=qa)))
    first, second = orchestrator._feature_scopes(requirements)
    qa.return_value = CASES
    orchestrator._feature_test_cases(Mock(), requirements, architecture, [
        {"path": "index.html", "content": '<nav data-testid="nav"></nav>'},
    ], first)
    scoped_requirements, scoped_architecture = qa.call_args.args
    assert scoped_architecture["test_ids"] == {"count": "count", "nav": "nav"}
    assert scoped_architecture["pages"][0]["test_ids"] == ["count", "nav"]
    assert scoped_requirements["required_test_ids"] == ["count", "nav"]
    assert scoped_architecture["design"]["criteria_coverage"] == {"AC-1": ["count", "nav"]}

    qa.return_value = [{**CASES[0], "criterion_id": "AC-2"}]
    orchestrator._feature_test_cases(Mock(), requirements, architecture, app(0), second)
    assert qa.call_args.args[1]["test_ids"] == architecture["test_ids"]
    assert architecture["pages"][0]["test_ids"] == ["count", "search", "nav"]
    assert requirements["required_test_ids"] == ["count", "search", "nav"]


@pytest.mark.parametrize("missing_current", [False, True])
def test_single_page_scope_with_real_qa_and_chromium(feature_pipeline, monkeypatch, missing_current):
    from agents.qa import QAAgent
    from testing.runner import TestRunner

    calls, _, architecture, _ = feature_pipeline
    architecture["files"] = ARCHITECTURE["files"]
    architecture["pages"] = [{"path": "index.html", "title": "App", "test_ids": ["count", "details"]}]
    first = {"path": "index.html", "content": '<output data-testid="count">0</output>'}
    second = {**first, "content": first["content"] + '<input data-testid="details">'}
    initial = {**first, "content": "<output>0</output>"} if missing_current else first
    calls.DeveloperAgent.side_effect = [[initial], [second]]
    calls.RevisionAgent.side_effect = [{"files": [first]}]

    def qa_response(prompt):
        second_round = "AC-2" in prompt
        assert ('"details"' in prompt) == second_round
        case = CASES[0] if not second_round else {
            **CASES[0], "criterion_id": "AC-2",
            "steps": [{"op": "assert_visible", "test_id": "details"}],
        }
        return json.dumps({"cases": [case]})

    runner = Mock(wraps=TestRunner(action_timeout_ms=1000).run)
    monkeypatch.setattr(orchestrator, "QAAgent", QAAgent)
    monkeypatch.setattr(orchestrator, "TestRunner", Mock(return_value=Mock(run=runner)))
    result = orchestrator.run_project(REQUEST, llm=Mock(side_effect=qa_response))

    assert result["status"] == "success", result["logs"]
    assert result["revisions"] == int(missing_current)
    assert calls.RevisionAgent.call_count == int(missing_current)
    assert [case["criterion_id"] for case in runner.call_args.args[1]] == ["AC-1", "AC-2"]
    assert result["reports"]["test_report"]["passed"]
    if missing_current:
        assert calls.RevisionAgent.call_args.args[3]["cases"][0]["status"] == "failed"
