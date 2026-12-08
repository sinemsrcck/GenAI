
"""Streamlit interface for DevCrew AI."""

from pathlib import Path
from uuid import uuid4

import streamlit as st

from agents.documentation import create_documentation_hook
from core.export import create_zip
from core.orchestrator import run_project
from core.schemas import GeneratedFile
from core.workspace import save_files
from core.llm import llm
from ui.components import render_agent_status


st.set_page_config(
    page_title="DevCrew AI",
    page_icon="🤖",
    layout="wide",
)

st.title("🤖 DevCrew AI")
st.subheader("Multi-Agent Web Application Generator")

st.write(
    "Describe the web application you want to build. "
    "Our AI agents will work together to generate it."
)

st.divider()

st.header("📝 Your Project")

user_prompt = st.text_area(
    "Describe your web application:",
    placeholder="Example: Create a modern portfolio website...",
    height=150,
)

generate_button = st.button(
    "🚀 Generate Application",
    type="primary",
)

st.divider()
st.header("🤖 Agent Status")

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

status_container = st.empty()


def display_agent_statuses():
    with status_container.container():
        for name in agent_names:
            render_agent_status(
                name,
                st.session_state.agent_statuses[name],
            )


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
        "skipped": "pending",
    }

    if event_type in status_mapping:
        st.session_state.agent_statuses[stage] = (
            status_mapping[event_type]
        )
        display_agent_statuses()


if generate_button:
    if not user_prompt.strip():
        st.warning("Please describe your application first.")
    else:
        st.session_state.agent_statuses = {
            name: "pending" for name in agent_names
        }
        display_agent_statuses()

        try:
            with st.spinner("AI agents are generating your project..."):
                documentation_hook = create_documentation_hook(llm)

                result = run_project(
                    user_prompt.strip(),
                    llm=llm,
                    on_event=on_agent_event,
                    documentation=documentation_hook,
                    timeout_seconds=900,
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
                    label="📦 Download Project ZIP",
                    data=zip_data,
                    file_name="devcrew_project.zip",
                    mime="application/zip",
                )

                st.write(
                    f"Generated {len(generated_files)} files."
                )

                with st.expander("Generated Files"):
                    for file in generated_files:
                        st.write(f"📄 {file.path}")

            elif status == "stopped":
                st.warning(
                    "Project generation stopped before completion."
                )
            else:
                st.error("Project generation failed.")

                st.subheader("Failure Details")
                st.json(result)

                with st.expander("Execution Logs"):
                    for message in result.get("logs", []):
                        st.write(message)

        except Exception as exc:
            st.error(f"An error occurred: {exc}")
