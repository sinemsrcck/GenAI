
"""Streamlit interface for DevCrew AI."""
import json
import shutil
from pathlib import Path
from uuid import uuid4

import streamlit as st

from agents.documentation import create_documentation_hook
from core.budgets import project_timeout_seconds
from core.export import create_zip
from core.orchestrator import run_project
from core.schemas import GeneratedFile
from core.workspace import save_files
from core.llm import llm
from ui.components import (
    render_file_list,
    render_pipeline,
    render_summary,
)
from ui.theme import (
    inject_theme,
    render_card_header,
    render_footer,
    render_topbar,
    render_welcome,
)


st.set_page_config(
    page_title="DevCrew AI",
    page_icon="🤖",
    layout="wide",
)

inject_theme()
render_topbar()
render_welcome()

agent_names = [
    "Manager",
    "Architect",
    "Developer",
    "QA",
    "TestRunner",
    "Reviewer",
    "RevisionPolicy",
    "Revision",
    "Documentation",
]

if "agent_statuses" not in st.session_state:
    st.session_state.agent_statuses = {
        name: "pending" for name in agent_names
    }

if "project_status" not in st.session_state:
    st.session_state.project_status = None

if "project_result" not in st.session_state:
    st.session_state.project_result = None

if "project_zip_data" not in st.session_state:
    st.session_state.project_zip_data = None

if "project_file_paths" not in st.session_state:
    st.session_state.project_file_paths = []

if "project_result_path" not in st.session_state:
    st.session_state.project_result_path = None

if "project_partial_zip_data" not in st.session_state:
    st.session_state.project_partial_zip_data = None

if "project_partial_file_paths" not in st.session_state:
    st.session_state.project_partial_file_paths = []

if "project_export_error" not in st.session_state:
    st.session_state.project_export_error = None

summary_container = st.empty()

project_column, pipeline_column = st.container(key="main_columns").columns(
    [2, 1], gap="medium"
)

with project_column:
    with st.container(key="project_card"):
        render_card_header(
            "Your project",
            "Describe the web application you want to build. "
            "Our AI agents will work together to generate it.",
        )

        user_prompt = st.text_area(
            "Describe your web application:",
            placeholder="Example: Create a modern portfolio website...",
            height=170,
        )

        generate_button = st.button(
            "Generate application",
            type="primary",
        )

with pipeline_column:
    with st.container(key="pipeline_card"):
        render_card_header(
            "Agent pipeline",
            "Follow each agent as it works on your project.",
        )
        status_container = st.empty()

results_area = st.container()


def display_agent_statuses():
    statuses = st.session_state.agent_statuses
    with summary_container.container():
        render_summary(statuses)
    with status_container.container():
        render_pipeline(statuses, st.session_state.project_status)


display_agent_statuses()


def on_agent_event(event: dict) -> None:
    """Update agent statuses using orchestrator events."""
    stage = event.get("stage")
    event_type = event.get("event")

    if stage not in st.session_state.agent_statuses:
        return

    status_mapping = {
        "started": "running",
        "completed": "completed",
        "error": "failed",
        "skipped": "skipped",
    }

    if event_type in status_mapping:
        st.session_state.agent_statuses[stage] = (
            status_mapping[event_type]
        )
        display_agent_statuses()


def finish_pipeline(result: dict) -> None:
    """Show the final project status using the orchestrator result."""
    statuses = st.session_state.agent_statuses
    if (
        result["status"] == "success"
        and not result.get("revisions")
        and statuses["Revision"] == "pending"
    ):
        statuses["Revision"] = "skipped"
    st.session_state.project_status = result["status"]
    display_agent_statuses()

def _export_application(result: dict, run_directory: Path):
    """Write the generated files and return (ZIP bytes, file paths)."""

    workspace = run_directory / "application"

    generated_files = [
        GeneratedFile.model_validate(file)
        for file in result["files"]
    ]

    reports = result.get("reports") or {}
    readme_content = reports.get("documentation")

    if readme_content:
        generated_files = [
            file for file in generated_files
            if file.path.lower() != "readme.md"
        ]

        generated_files.append(
            GeneratedFile(
                path="README.md",
                content=readme_content,
            )
        )

    save_files(generated_files, workspace)

    return create_zip(workspace), [file.path for file in generated_files]


def persist_project_result(result: dict) -> None:
    """Persist the final result and prepare downloadable artifacts."""

    st.session_state.project_result = result
    st.session_state.project_partial_zip_data = None
    st.session_state.project_partial_file_paths = []

    run_directory = Path("generated_projects") / uuid4().hex
    run_directory.mkdir(parents=True, exist_ok=False)

    result_path = run_directory / "final_result.json"

    result_path.write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    st.session_state.project_result_path = str(result_path)

    if result["status"] != "success":
        # A failed or stopped run keeps its files in separate "partial"
        # state. Any problem here must not hide the saved final result.
        files = result.get("files")

        if isinstance(files, list) and files:
            try:
                zip_data, file_paths = _export_application(
                    result, run_directory
                )
            except Exception:
                shutil.rmtree(
                    run_directory / "application", ignore_errors=True
                )
            else:
                st.session_state.project_partial_zip_data = zip_data
                st.session_state.project_partial_file_paths = file_paths

        return

    zip_data, file_paths = _export_application(result, run_directory)

    st.session_state.project_zip_data = zip_data
    st.session_state.project_file_paths = file_paths

if generate_button:
    with results_area:
        if not user_prompt.strip():
            st.warning("Please describe your application first.")
        else:
            st.session_state.project_result = None
            st.session_state.project_zip_data = None
            st.session_state.project_file_paths = []
            st.session_state.project_partial_zip_data = None
            st.session_state.project_partial_file_paths = []
            st.session_state.project_result_path = None
            st.session_state.project_export_error = None

            st.session_state.agent_statuses = {
                name: "pending" for name in agent_names
            }
            st.session_state.project_status = "running"
            display_agent_statuses()

            try:
                with st.spinner(
                    "AI agents are generating your project..."
                ):
                    documentation_hook = create_documentation_hook(llm)

                    result = run_project(
                        user_prompt.strip(),
                        llm=llm,
                        on_event=on_agent_event,
                        documentation=documentation_hook,
                        timeout_seconds=project_timeout_seconds(900),
                    )

                finish_pipeline(result)

                persist_project_result(result)

            except Exception as exc:
                if st.session_state.project_status == "running":
                    st.session_state.project_status = "failed"
                    display_agent_statuses()

                st.session_state.project_export_error = (
                    f"An error occurred: {exc}"
                )


# Render persisted results independently of the Generate button.
result = st.session_state.project_result

with results_area:
    if result is not None:
        with st.container(key="results_card"):
            render_card_header(
                "Results",
                "What each agent produced for your project.",
            )

            status = result["status"]
            reports = result.get("reports") or {}

            if "requirements" in reports:
                with st.expander("Manager — Requirements"):
                    st.json(reports["requirements"])

            if "architecture" in reports:
                with st.expander("Architect — Architecture"):
                    st.json(reports["architecture"])

            if "test_cases" in reports:
                with st.expander("QA — Test Cases"):
                    st.json(reports["test_cases"])

            if "test_report" in reports:
                with st.expander("TestRunner — Test Report"):
                    st.json(reports["test_report"])

            if "review_report" in reports:
                with st.expander("Reviewer — Review Report"):
                    st.json(reports["review_report"])

            if "feature_metrics" in reports:
                with st.expander("Feature Metrics"):
                    st.json(reports["feature_metrics"])

            if status == "success":
                if st.session_state.project_zip_data is not None:
                    st.success(
                        "Application generated successfully!"
                    )

                    st.download_button(
                        label="Download project ZIP",
                        data=st.session_state.project_zip_data,
                        file_name="devcrew_project.zip",
                        mime="application/zip",
                    )

                    st.write(
                        f"Generated "
                        f"{len(st.session_state.project_file_paths)} "
                        f"files."
                    )

                    with st.expander("Generated Files"):
                        render_file_list(
                            st.session_state.project_file_paths
                        )
                else:
                    st.warning(
                        "Project generation succeeded, "
                        "but project export is unavailable."
                    )

            else:
                if status == "stopped":
                    st.warning(
                        "Project generation stopped before completion."
                    )
                else:
                    st.error("Project generation failed.")

                st.markdown("#### Failure details")
                st.json(result)

                if st.session_state.project_partial_zip_data is not None:
                    st.warning(
                        "Tests did not all pass; these files may be "
                        "incomplete or broken."
                    )

                    st.download_button(
                        label="Download partial project ZIP",
                        data=st.session_state.project_partial_zip_data,
                        file_name="devcrew_project_partial.zip",
                        mime="application/zip",
                    )

                    st.write(
                        f"Generated "
                        f"{len(st.session_state.project_partial_file_paths)} "
                        f"files."
                    )

                    with st.expander("Generated Files"):
                        render_file_list(
                            st.session_state.project_partial_file_paths
                        )

            with st.expander("Execution Logs"):
                for message in result.get("logs", []):
                    st.write(message)

            with st.expander("Final Result JSON"):
                st.json(result)

            st.download_button(
                label="Download Final Result JSON",
                data=json.dumps(
                    result,
                    ensure_ascii=False,
                    indent=2,
                ).encode("utf-8"),
                file_name="final_result.json",
                mime="application/json",
            )

            if st.session_state.project_result_path:
                st.caption(
                    "Final Result JSON saved to: "
                    f"{st.session_state.project_result_path}"
                )

    if st.session_state.project_export_error:
        st.error(st.session_state.project_export_error)


render_footer()
