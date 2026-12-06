
import streamlit as st


def render_agent_status(agent_name: str, status: str) -> None:
    """Display an agent's current status in the UI."""

    status_icons = {
        "pending": "⏳",
        "running": "🔄",
        "completed": "✅",
        "failed": "❌",
    }

    icon = status_icons.get(status.lower(), "ℹ️")

    st.write(f"{icon} **{agent_name}** — {status.capitalize()}")
