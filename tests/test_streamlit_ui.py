"""Tests for the DevCrew AI Streamlit interface."""

import re
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


def fake_success_result():
    """Return a successful project result without calling Gemini."""
    return {
        "status": "success",
        "files": [
            {
                "path": "index.html",
                "content": "<h1>Test App</h1>",
            }
        ],
        "reports": {
            "requirements": {
                "id": "test-app",
                "description": "A simple test application",
            },
            "architecture": {
                "files": ["index.html"],
                "test_ids": ["TC-01"],
            },
            "test_cases": {
                "cases": [
                    {
                        "id": "TC-01",
                        "description": "Check application output",
                    }
                ]
            },
        },
        "logs": [],
    }
def test_agent_output_panels_success():
    """Verify all three agent output panels appear on success."""

    with (
        patch("core.orchestrator.run_project", return_value=fake_success_result()),
        patch("agents.documentation.create_documentation_hook", return_value=None),
        patch("core.workspace.save_files"),
        patch("core.export.create_zip", return_value=b"fake-zip"),
    ):
        at = AppTest.from_file("../app.py", default_timeout=15).run()

        at.text_area[0].set_value("Create a simple test app").run()
        at.button[0].click().run()

    assert not at.exception, at.exception

    expander_labels = [item.label for item in at.get("expander")]

    assert "Manager — Requirements" in expander_labels
    assert "Architect — Architecture" in expander_labels
    assert "QA — Test Cases" in expander_labels

def test_agent_output_panels_failed():
    """Verify completed agent outputs remain visible after failure."""

    fake_result = {
        "status": "failed",
        "reports": {
            "requirements": {
                "id": "notes-app",
                "description": "A notes application",
            },
            "architecture": {
                "files": ["index.html", "style.css"],
            },
        },
        "logs": ["QA agent failed"],
    }

    with (
        patch("core.orchestrator.run_project", return_value=fake_result),
        patch("agents.documentation.create_documentation_hook", return_value=None),
    ):
        at = AppTest.from_file("../app.py", default_timeout=15).run()

        at.text_area[0].set_value("Create a notes app").run()
        at.button[0].click().run()

    assert not at.exception, at.exception

    expander_labels = [item.label for item in at.get("expander")]

    assert "Manager — Requirements" in expander_labels
    assert "Architect — Architecture" in expander_labels
    assert "QA — Test Cases" not in expander_labels
    assert "Execution Logs" in expander_labels    
    
def test_agent_output_panels_stopped():
    """Verify agent outputs, failure details and logs remain visible when stopped."""

    fake_result = {
        "status": "stopped",
        "files": [],
        "reports": {
            "requirements": {
                "id": "test-app",
                "description": "A test application",
            },
            "architecture": {
                "files": ["index.html", "style.css"],
            },
            "test_cases": {
                "cases": [
                    {
                        "id": "TC-01",
                        "description": "Check application output",
                    }
                ],
            },
        },
        "logs": [
            "Developing feature F02 (2/4).",
            "Developer started.",
            "Developer completed.",
            "QA started.",
            "QA stopped at the project time budget.",
            "Project time budget reached.",
            "Project finished with status stopped.",
        ],
        "revisions": 0,
    }

    with (
        patch("core.orchestrator.run_project", return_value=fake_result),
        patch("agents.documentation.create_documentation_hook", return_value=None),
    ):
        at = AppTest.from_file("../app.py", default_timeout=15).run()

        at.text_area[0].set_value("Create a test app").run()
        at.button[0].click().run()

    assert not at.exception, at.exception

    expander_labels = [item.label for item in at.get("expander")]

    assert "Manager — Requirements" in expander_labels
    assert "Architect — Architecture" in expander_labels
    assert "QA — Test Cases" in expander_labels
    assert "Execution Logs" in expander_labels

    assert any(
        item.value == "Project generation stopped before completion."
        for item in at.warning
    )

    assert any(
        item.value == "#### Failure details"
        for item in at.markdown
    )

    logs_expander = next(
        item for item in at.get("expander")
        if item.label == "Execution Logs"
    )

    displayed_logs = [
        item.value for item in logs_expander.get("markdown")
    ]

    for message in fake_result["logs"]:
        assert message in displayed_logs

    assert not at.error


BEFORE_REVISION = [
    "Manager", "Architect", "Developer", "QA",
    "TestRunner", "Reviewer", "RevisionPolicy",
]
REVISION_ROUND = ["Revision", "TestRunner", "Reviewer", "RevisionPolicy"]


def run_app_with_events(events, result):
    """Run the app with a mock pipeline that sends the given (stage, event) pairs."""

    def fake_run_project(request, *, on_event, **kwargs):
        for stage, event in events:
            on_event({"stage": stage, "event": event, "revisions": 0, "message": ""})
        if isinstance(result, Exception):
            raise result
        return result

    with (
        patch("core.orchestrator.run_project", side_effect=fake_run_project),
        patch("agents.documentation.create_documentation_hook", return_value=None),
        patch("core.workspace.save_files"),
        patch("core.export.create_zip", return_value=b"fake-zip"),
    ):
        at = AppTest.from_file("../app.py", default_timeout=15).run()
        at.text_area[0].set_value("Create a simple test app").run()
        at.button[0].click().run()

    assert not at.exception, at.exception
    return at


def completed(stages):
    return [(stage, event) for stage in stages for event in ("started", "completed")]


def pipeline_state(at):
    """Read the progress, message, counters and agent labels shown to the user."""
    html = "\n".join(item.value for item in at.markdown)
    return {
        "percent": re.search(r'dl-ring-value">(\d+%)<', html).group(1),
        "note": re.search(r"<strong>(.*?)</strong>", html).group(1),
        "completed": re.search(r'>Completed</p><p class="dl-stat-value">(\d+)<', html).group(1),
        "remaining": re.search(r'>Remaining</p><p class="dl-stat-value">(\d+)<', html).group(1),
        "agents": dict(re.findall(
            r'dl-agent-name">(\w+)<.*?dl-pill">(\w+)<', html
        )),
    }


def test_pipeline_before_first_run():
    at = AppTest.from_file("../app.py", default_timeout=15).run()

    state = pipeline_state(at)

    assert state["note"] == "Waiting for your project"
    assert state["percent"] == "0%"
    assert state["remaining"] == "9"


def test_pipeline_success_without_revision():
    """A revision that was not needed is skipped, never shown as done."""
    at = run_app_with_events(
        completed(BEFORE_REVISION + ["Documentation"]),
        {**fake_success_result(), "revisions": 0},
    )

    state = pipeline_state(at)

    assert state["note"] == "Project complete"
    assert state["percent"] == "100%"
    assert state["completed"] == "8"
    assert state["remaining"] == "0"
    assert state["agents"]["Revision"] == "Skipped"
    assert state["agents"]["Documentation"] == "Done"

    at.run()  # for example after a download click
    assert pipeline_state(at) == state


def test_pipeline_success_with_revision():
    at = run_app_with_events(
        completed(BEFORE_REVISION + REVISION_ROUND + ["Documentation"]),
        {**fake_success_result(), "revisions": 1},
    )

    state = pipeline_state(at)

    assert state["note"] == "Project complete"
    assert state["percent"] == "100%"
    assert state["remaining"] == "0"
    assert set(state["agents"].values()) == {"Done"}


def test_pipeline_success_with_skipped_documentation():
    at = run_app_with_events(
        completed(BEFORE_REVISION) + [("Documentation", "skipped")],
        {**fake_success_result(), "revisions": 0},
    )

    state = pipeline_state(at)

    assert state["percent"] == "100%"
    assert state["completed"] == "7"
    assert state["agents"]["Documentation"] == "Skipped"


def test_pipeline_failed_agent():
    at = run_app_with_events(
        completed(["Manager", "Architect"])
        + [("Developer", "started"), ("Developer", "error")],
        {"status": "failed", "files": [], "reports": {}, "logs": [], "revisions": 0},
    )

    state = pipeline_state(at)

    assert state["note"] == "1 agent failed"
    assert state["percent"] == "22%"
    assert state["agents"]["Developer"] == "Failed"
    assert state["agents"]["Revision"] == "Pending"


def test_pipeline_stopped():
    at = run_app_with_events(
        completed(BEFORE_REVISION + REVISION_ROUND),
        {"status": "stopped", "files": [], "reports": {}, "logs": [], "revisions": 1},
    )

    state = pipeline_state(at)

    assert state["note"] == "Project stopped"
    assert state["percent"] == "89%"
    assert state["agents"]["Documentation"] == "Pending"


def test_pipeline_unexpected_error():
    at = run_app_with_events(completed(["Manager"]), RuntimeError("mock error"))

    assert pipeline_state(at)["note"] == "Project failed"
def test_project_timeout_from_environment(monkeypatch):
    """Verify the configured project timeout reaches the orchestrator."""

    monkeypatch.setenv("PROJECT_TIMEOUT_SECONDS", "1500")

    fake_result = {
        "status": "stopped",
        "files": [],
        "reports": {},
        "logs": ["Project time budget reached."],
        "revisions": 0,
    }

    with (
        patch(
            "core.orchestrator.run_project",
            return_value=fake_result,
        ) as mock_run_project,
        patch(
            "agents.documentation.create_documentation_hook",
            return_value=None,
        ),
    ):
        at = AppTest.from_file("../app.py", default_timeout=15).run()

        at.text_area[0].set_value("Create a test app").run()
        at.button[0].click().run()

    assert not at.exception, at.exception
    mock_run_project.assert_called_once()

    assert mock_run_project.call_args.kwargs["timeout_seconds"] == 1500