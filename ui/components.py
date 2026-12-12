"""Reusable Daylight-styled pieces of the DevCrew AI interface."""

from html import escape

import streamlit as st


AGENT_ROLES = {
    "Manager": "Requirements",
    "Architect": "Architecture plan",
    "Developer": "Writes the code",
    "QA": "Test scenarios",
    "TestRunner": "Runs browser tests",
    "Reviewer": "Code review",
    "RevisionPolicy": "Decides on revisions",
    "Revision": "Applies fixes",
    "Documentation": "Writes the README",
}

STATUS_LABELS = {
    "pending": "Pending",
    "running": "Running",
    "completed": "Done",
    "failed": "Failed",
    "skipped": "Skipped",
}

_ICON_ATTRS = (
    'viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" '
    'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" '
    'aria-hidden="true" focusable="false"'
)

STATUS_ICONS = {
    "pending": f'<svg {_ICON_ATTRS}><circle cx="8" cy="8" r="5.5"/><path d="M8 5v3l2 1.5"/></svg>',
    "running": f'<svg {_ICON_ATTRS}><path d="M13.5 8A5.5 5.5 0 1 1 8 2.5"/></svg>',
    "completed": f'<svg {_ICON_ATTRS}><path d="M3.5 8.5l3 3 6-6.5"/></svg>',
    "failed": f'<svg {_ICON_ATTRS}><path d="M4.5 4.5l7 7M11.5 4.5l-7 7"/></svg>',
    "skipped": f'<svg {_ICON_ATTRS}><path d="M4 8h8"/></svg>',
}


def _status_key(status: str) -> str:
    key = status.lower()
    return key if key in STATUS_LABELS else "pending"


def agent_status_html(agent_name: str, status: str) -> str:
    """Return one agent row of the pipeline list as HTML."""
    key = _status_key(status)
    name = escape(agent_name)
    role = escape(AGENT_ROLES.get(agent_name, "Agent"))
    return (
        f'<li class="dl-agent is-{key}">'
        f'<span class="dl-agent-icon">{STATUS_ICONS[key]}</span>'
        f'<span class="dl-agent-text"><p class="dl-agent-name">{name}</p>'
        f'<p class="dl-agent-role">{role}</p></span>'
        f'<span class="dl-pill">{STATUS_LABELS[key]}</span>'
        f"</li>"
    )


def render_agent_status(agent_name: str, status: str) -> None:
    """Display an agent's current status in the UI."""
    st.markdown(
        f'<ul class="dl-agents">{agent_status_html(agent_name, status)}</ul>',
        unsafe_allow_html=True,
    )


def _counts(statuses: dict) -> tuple:
    keys = [_status_key(value) for value in statuses.values()]
    return len(keys), keys.count("completed"), keys.count("failed"), keys.count("skipped")


def render_summary(statuses: dict) -> None:
    """Show the bento summary cards computed from the agent statuses."""
    total, completed, failed, skipped = _counts(statuses)
    remaining = total - completed - failed - skipped
    st.markdown(
        f"""
<section class="dl-stats" aria-label="Pipeline summary">
  <div class="dl-stat dl-stat-total"><p class="dl-stat-label">Agents in the crew</p><p class="dl-stat-value">{total}</p></div>
  <div class="dl-stat dl-stat-done"><p class="dl-stat-label">Completed</p><p class="dl-stat-value">{completed}</p></div>
  <div class="dl-stat dl-stat-left"><p class="dl-stat-label">Remaining</p><p class="dl-stat-value">{remaining}</p></div>
</section>
""",
        unsafe_allow_html=True,
    )


def render_pipeline(statuses: dict, project_status: str | None = None) -> None:
    """Show the progress ring and the status of every agent.

    project_status is None before the first run, "running" during a run, and the
    final result status ("success", "failed" or "stopped") afterwards.
    """
    total, completed, failed, skipped = _counts(statuses)
    # Skipped agents need no work, so they count as progress but not as done.
    percent = round((completed + skipped) * 100 / total) if total else 0
    running = [name for name, value in statuses.items() if _status_key(value) == "running"]

    if project_status == "success":
        note = "Project complete"
    elif project_status == "stopped":
        note = "Project stopped"
    elif failed:
        note = f"{failed} agent{'s' if failed != 1 else ''} failed"
    elif project_status == "failed":
        note = "Project failed"
    elif running:
        note = f"{escape(running[0])} is working"
    elif project_status == "running":
        note = "Project in progress"
    else:
        note = "Waiting for your project"
    detail = f"{completed} of {total} agents done"
    if skipped:
        detail += f", {skipped} skipped"

    rows = "".join(agent_status_html(name, value) for name, value in statuses.items())
    st.markdown(
        f"""
<div class="dl-progress">
  <div class="dl-ring" role="progressbar" aria-label="Pipeline progress" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{percent}">
    <svg viewBox="0 0 120 120" aria-hidden="true" focusable="false"><circle class="dl-ring-track" cx="60" cy="60" r="52" pathLength="100"/><circle class="dl-ring-fill" cx="60" cy="60" r="52" pathLength="100" style="stroke-dashoffset: {100 - percent}"/></svg>
    <p class="dl-ring-value">{percent}%</p>
  </div>
  <p class="dl-progress-note" aria-live="polite"><strong>{note}</strong>{detail}</p>
</div>
<ul class="dl-agents">{rows}</ul>
""",
        unsafe_allow_html=True,
    )


def render_file_list(paths: list) -> None:
    """Show generated file paths as a styled list."""
    items = "".join(f"<li>{escape(path)}</li>" for path in paths)
    st.markdown(f'<ul class="dl-files">{items}</ul>', unsafe_allow_html=True)
