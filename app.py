
import streamlit as st

from ui.components import render_agent_status


# Page configuration
st.set_page_config(
    page_title="DevCrew AI",
    page_icon="🤖",
    layout="wide",
)

# Main header
st.title("🤖 DevCrew AI")
st.subheader("Multi-Agent Web Application Generator")

st.write(
    "Describe the web application you want to build. "
    "Our AI agents will work together to generate it."
)

st.divider()

# User request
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

# Agent status section
st.header("🤖 Agent Status")

agents = [
    "Architect Agent",
    "Developer Agent",
    "Reviewer Agent",
    "QA Agent",
    "Revision Agent",
    "Documentation Agent",
]

for agent in agents:
    render_agent_status(agent, "pending")

# Temporary UI behavior
if generate_button:
    if not user_prompt.strip():
        st.warning("Please describe your application first.")
    else:
        st.info(
            "Your request has been received. "
            "Agent integration will be added next."
        )
