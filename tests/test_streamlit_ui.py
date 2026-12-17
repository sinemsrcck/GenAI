"""Tests for the DevCrew AI Streamlit interface."""

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest
from streamlit.testing.v1 import AppTest

APP_PATH = Path(__file__).resolve().parents[1] / "app.py"


@pytest.fixture(autouse=True)
def isolate_generated_projects(tmp_path, monkeypatch):
    """Keep generated project artifacts outside the real workspace."""
    monkeypatch.chdir(tmp_path)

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
        at = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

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
        at = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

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
        at = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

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
        at = AppTest.from_file(str(APP_PATH), default_timeout=15).run()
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
    at = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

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
        at = AppTest.from_file(str(APP_PATH), default_timeout=15).run()

        at.text_area[0].set_value("Create a test app").run()
        at.button[0].click().run()

    assert not at.exception, at.exception
    mock_run_project.assert_called_once()

    assert mock_run_project.call_args.kwargs["timeout_seconds"] == 1500

def test_success_results_persist_after_rerun(tmp_path):
    """Verify results and artifacts survive Streamlit reruns."""

    result = fake_success_result()
    result["revisions"] = 0
    result["logs"] = [
        "Developer completed.",
        "Project finished with status success.",
    ]

    result["reports"]["test_report"] = {
        "passed": True,
        "cases": [
            {
                "id": "TC-01",
                "status": "passed",
            }
        ],
    }

    result["reports"]["feature_metrics"] = [
        {
            "feature_id": "F01",
            "feature_title": "Main application",
            "elapsed_seconds": 2.5,
            "feature_tests": {
                "passed": 1,
                "failed": 0,
                "total": 1,
            },
            "regression_tests": {
                "passed": 0,
                "failed": 0,
                "total": 0,
            },
        }
    ]

    with (
        patch(
            "core.orchestrator.run_project",
            return_value=result,
        ) as mock_run_project,
        patch(
            "agents.documentation.create_documentation_hook",
            return_value=None,
        ),
    ):
        at = AppTest.from_file(
            str(APP_PATH), default_timeout=15
        ).run()

        at.text_area[0].set_value("Create a test app").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.error

        assert at.session_state["project_result"] == result

        zip_data = at.session_state["project_zip_data"]
        assert zip_data

        result_path = Path(
            at.session_state["project_result_path"]
        )

        assert result_path.is_file()

        saved_result = json.loads(
            result_path.read_text(encoding="utf-8")
        )

        assert saved_result == result

        expected_panels = {
            "Manager — Requirements",
            "Architect — Architecture",
            "QA — Test Cases",
            "TestRunner — Test Report",
            "Feature Metrics",
            "Generated Files",
            "Execution Logs",
            "Final Result JSON",
        }

        # Simulate a rerun, such as after a download.
        at.run()

        assert not at.exception
        assert not at.error

        labels = {
            item.label for item in at.get("expander")
        }

        assert expected_panels.issubset(labels)

        assert at.session_state["project_result"] == result
        assert at.session_state["project_zip_data"] == zip_data
        assert Path(
            at.session_state["project_result_path"]
        ) == result_path

        logs_expander = next(
            item for item in at.get("expander")
            if item.label == "Execution Logs"
        )

        displayed_logs = [
            item.value
            for item in logs_expander.get("markdown")
        ]

        for message in result["logs"]:
            assert message in displayed_logs

        mock_run_project.assert_called_once()

        run_directories = list(
            (tmp_path / "generated_projects").iterdir()
        )

        assert len(run_directories) == 1

def test_new_run_clears_previous_success_artifacts(tmp_path):
    """Verify a stopped run does not expose an older project's ZIP."""

    success_result = fake_success_result()
    success_result["revisions"] = 0

    stopped_result = {
        "status": "stopped",
        "files": [],
        "reports": {},
        "logs": ["Project time budget reached."],
        "revisions": 0,
    }

    with (
        patch(
            "core.orchestrator.run_project",
            side_effect=[success_result, stopped_result],
        ) as mock_run_project,
        patch(
            "agents.documentation.create_documentation_hook",
            return_value=None,
        ),
    ):
        at = AppTest.from_file(
            str(APP_PATH), default_timeout=15
        ).run()

        # First project succeeds.
        at.text_area[0].set_value("Create the first app").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.error
        assert at.session_state["project_zip_data"]

        first_result_path = Path(
            at.session_state["project_result_path"]
        )

        # Second project stops.
        at.text_area[0].set_value("Create the second app").run()
        at.button[0].click().run()

        assert not at.exception
        assert not at.error

        assert at.session_state["project_result"] == stopped_result
        assert at.session_state["project_zip_data"] is None
        assert at.session_state["project_file_paths"] == []

        second_result_path = Path(
            at.session_state["project_result_path"]
        )

        assert first_result_path != second_result_path
        assert first_result_path.is_file()
        assert second_result_path.is_file()

        assert json.loads(
            second_result_path.read_text(encoding="utf-8")
        ) == stopped_result

        # Verify the stopped result survives another rerun.
        at.run()

        assert not at.exception
        assert not at.error

        assert at.session_state["project_result"] == stopped_result
        assert at.session_state["project_zip_data"] is None

        labels = {
            item.label for item in at.get("expander")
        }

        assert "Generated Files" not in labels
        assert "Execution Logs" in labels
        assert "Final Result JSON" in labels

        assert mock_run_project.call_count == 2

        run_directories = list(
            (tmp_path / "generated_projects").iterdir()
        )

        assert len(run_directories) == 2

def test_export_failure_preserves_project_result():
    """Verify export failure does not discard pipeline results."""

    result = fake_success_result()
    result["revisions"] = 0
    result["logs"] = [
        "Project finished with status success."
    ]

    with (
        patch(
            "core.orchestrator.run_project",
            return_value=result,
        ) as mock_run_project,
        patch(
            "agents.documentation.create_documentation_hook",
            return_value=None,
        ),
        patch(
            "core.export.create_zip",
            side_effect=OSError("Mock ZIP export failure"),
        ) as mock_create_zip,
    ):
        at = AppTest.from_file(
            str(APP_PATH), default_timeout=15
        ).run()

        at.text_area[0].set_value("Create a test app").run()
        at.button[0].click().run()

        assert not at.exception

        assert at.session_state["project_result"] == result
        assert at.session_state["project_zip_data"] is None

        result_path = Path(
            at.session_state["project_result_path"]
        )

        assert result_path.is_file()

        assert json.loads(
            result_path.read_text(encoding="utf-8")
        ) == result

        assert any(
            "Mock ZIP export failure" in item.value
            for item in at.error
        )

        # Results must remain accessible after rerun.
        at.run()

        assert not at.exception

        labels = {
            item.label for item in at.get("expander")
        }

        assert "Final Result JSON" in labels
        assert "Execution Logs" in labels
        assert "Manager — Requirements" in labels
        assert "Generated Files" not in labels

        assert at.session_state["project_result"] == result
        assert at.session_state["project_zip_data"] is None

        assert any(
            "Mock ZIP export failure" in item.value
            for item in at.error
        )

        mock_run_project.assert_called_once()
        mock_create_zip.assert_called_once()


PARTIAL_WARNING = (
    "Tests did not all pass; these files may be incomplete or broken."
)


def run_projects(*results):
    """Run the app once per result (one Generate click each), without Gemini."""
    with (
        patch(
            "core.orchestrator.run_project",
            side_effect=list(results),
        ),
        patch(
            "agents.documentation.create_documentation_hook",
            return_value=None,
        ),
    ):
        at = AppTest.from_file(
            str(APP_PATH), default_timeout=15
        ).run()

        for number in range(len(results)):
            at.text_area[0].set_value(f"Create app {number}").run()
            at.button[0].click().run()

        return at


def download_labels(at):
    return {item.proto.label for item in at.get("download_button")}


@pytest.mark.parametrize("status", ["failed", "stopped"])
def test_unsuccessful_run_saves_partial_files(tmp_path, status):
    """Verify files of a failed or stopped run are saved as a partial project."""

    result = fake_success_result()
    result["status"] = status
    result["revisions"] = 0
    result["reports"]["documentation"] = "# Partial README"

    at = run_projects(result)

    assert not at.exception

    # A failed run shows its own error; there must be no export error.
    assert [item.value for item in at.error] == (
        ["Project generation failed."] if status == "failed" else []
    )
    assert at.session_state["project_export_error"] is None

    result_path = Path(at.session_state["project_result_path"])
    application = result_path.parent / "application"

    assert json.loads(result_path.read_text(encoding="utf-8")) == result
    assert (application / "index.html").read_text(
        encoding="utf-8"
    ) == "<h1>Test App</h1>"
    assert (application / "README.md").is_file()

    assert at.session_state["project_partial_zip_data"]
    assert at.session_state["project_partial_file_paths"] == [
        "index.html",
        "README.md",
    ]

    # The success state stays empty.
    assert at.session_state["project_zip_data"] is None
    assert at.session_state["project_file_paths"] == []

    assert any(item.value == PARTIAL_WARNING for item in at.warning)

    labels = download_labels(at)
    assert "Download partial project ZIP" in labels
    assert "Download project ZIP" not in labels
    assert "Download Final Result JSON" in labels
    assert "Generated Files" in {item.label for item in at.get("expander")}


def test_stopped_run_without_files_saves_only_final_result(tmp_path):
    """Verify an empty file list leaves only final_result.json."""

    stopped_result = {
        "status": "stopped",
        "files": [],
        "reports": {},
        "logs": ["Project time budget reached."],
        "revisions": 0,
    }

    at = run_projects(stopped_result)

    assert not at.exception
    assert not at.error

    result_path = Path(at.session_state["project_result_path"])

    assert result_path.is_file()
    assert [item.name for item in result_path.parent.iterdir()] == [
        "final_result.json"
    ]

    assert at.session_state["project_partial_zip_data"] is None
    assert at.session_state["project_partial_file_paths"] == []
    assert at.session_state["project_zip_data"] is None
    assert "Download partial project ZIP" not in download_labels(at)


def test_unsafe_partial_files_do_not_crash_or_leave_files(tmp_path):
    """Verify an unsafe path in a stopped run is contained."""

    stopped_result = {
        "status": "stopped",
        "files": [{"path": "../evil.txt", "content": "x"}],
        "reports": {},
        "logs": [],
        "revisions": 0,
    }

    at = run_projects(stopped_result)

    assert not at.exception
    assert not at.error
    assert at.session_state["project_export_error"] is None

    result_path = Path(at.session_state["project_result_path"])

    assert result_path.is_file()
    assert not (result_path.parent / "application").exists()
    assert not (result_path.parent / "evil.txt").exists()

    assert at.session_state["project_partial_zip_data"] is None
    assert at.session_state["project_partial_file_paths"] == []
    assert "Download partial project ZIP" not in download_labels(at)


def test_new_run_clears_previous_partial_files(tmp_path):
    """Verify a later successful run does not expose an older partial ZIP."""

    failed_result = fake_success_result()
    failed_result["status"] = "failed"
    failed_result["revisions"] = 0

    success_result = fake_success_result()
    success_result["revisions"] = 0

    at = run_projects(failed_result)

    assert at.session_state["project_partial_zip_data"]

    with (
        patch(
            "core.orchestrator.run_project",
            return_value=success_result,
        ),
        patch(
            "agents.documentation.create_documentation_hook",
            return_value=None,
        ),
    ):
        at.text_area[0].set_value("Create the next app").run()
        at.button[0].click().run()

    assert not at.exception
    assert not at.error

    assert at.session_state["project_zip_data"]
    assert at.session_state["project_partial_zip_data"] is None
    assert at.session_state["project_partial_file_paths"] == []

    labels = download_labels(at)
    assert "Download project ZIP" in labels
    assert "Download partial project ZIP" not in labels
