
"""Streamlit interface for DevCrew AI."""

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


if generate_button:
    with results_area:
        if not user_prompt.strip():
            st.warning("Please describe your application first.")
        else:
            st.session_state.agent_statuses = {
                name: "pending" for name in agent_names
            }
            st.session_state.project_status = "running"
            display_agent_statuses()

            try:
                with st.spinner("AI agents are generating your project..."):
                    documentation_hook = create_documentation_hook(llm)

                    result = run_project(
                        user_prompt.strip(),
                        llm=llm,
                        on_event=on_agent_event,
                        documentation=documentation_hook,
                        timeout_seconds=project_timeout_seconds(900),
                    )

                finish_pipeline(result)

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

                    if status == "success":
                        workspace = Path("generated_projects") / uuid4().hex

                        generated_files = [
                            GeneratedFile.model_validate(file)
                            for file in result["files"]
                        ]

                        readme_content = result["reports"].get(
                            "documentation"
                        )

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
                        zip_data = create_zip(workspace)

                        st.success("Application generated successfully!")

                        st.download_button(
                            label="Download project ZIP",
                            data=zip_data,
                            file_name="devcrew_project.zip",
                            mime="application/zip",
                        )

                        st.write(
                            f"Generated {len(generated_files)} files."
                        )

                        with st.expander("Generated Files"):
                            render_file_list(
                                [file.path for file in generated_files]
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

                        with st.expander("Execution Logs"):
                            for message in result.get("logs", []):
                                st.write(message)

            except Exception as exc:
                if st.session_state.project_status == "running":
                    st.session_state.project_status = "failed"
                    display_agent_statuses()
                st.error(f"An error occurred: {exc}")

render_footer()
