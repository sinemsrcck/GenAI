"""Tests for the DevCrew AI Streamlit interface."""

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
    """Verify available agent outputs remain visible when stopped."""

    fake_result = {
        "status": "stopped",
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
                ]
            },
        },
        "logs": ["Project stopped after QA"],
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