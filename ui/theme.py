"""Daylight theme for the DevCrew AI Streamlit interface.

Uses the same palette, typography and card style as the Developer agent's
default "Daylight" design (see prompts/developer.txt and
examples/developer/todo/after/style.css), so the generator UI and the apps
it generates look like one product.
"""

from datetime import date

import streamlit as st


DAYLIGHT_CSS = """
<style>
:root {
  --mint: #DDF3E8;
  --mint-support: #C4E8D5;
  --burgundy: #800020;
  --burgundy-dark: #590016;
  --cream: #F5EBDD;
  --cream-light: #FAF1E5;
  --cream-dark: #F0E4D4;
  --text: #292929;
  --text-secondary: #52705F;
  --line: rgba(128, 0, 32, 0.15);
  --radius-lg: 28px;
  --radius-md: 18px;
  --radius-sm: 12px;
  --shadow: 0 1px 2px rgba(41, 41, 41, 0.05), 0 18px 40px -20px rgba(82, 112, 95, 0.45);
  --font-display: "Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif;
  --font-body: system-ui, -apple-system, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
}

/* Page. Class rules start with .stApp so they win over Streamlit's own
   markdown styles (for example its paragraph font size and margins). */

.stApp {
  background: var(--mint);
  color: var(--text);
  font-family: var(--font-body);
}

[data-testid="stHeader"] {
  background: transparent;
}

[data-testid="stMainBlockContainer"] {
  max-width: 1240px;
  padding: 1.5rem 2rem 2.5rem;
}

.stApp h1, .stApp h2, .stApp h3 {
  font-family: var(--font-display);
  font-weight: 700;
  color: var(--text);
}

/* Top bar */

.stApp .dl-topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.75rem 1.5rem;
  padding-bottom: 1.25rem;
  border-bottom: 1px solid var(--line);
}

.stApp .dl-brand {
  display: flex;
  align-items: center;
  gap: 0.6rem;
}

.stApp .dl-brand svg { display: block; }

.stApp .dl-brand-name {
  font-family: var(--font-display);
  font-size: 1.6rem;
  font-weight: 700;
  letter-spacing: -0.01em;
  color: var(--burgundy);
}

.stApp .dl-tagline {
  margin: 0;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.18em;
  text-transform: uppercase;
  color: var(--text-secondary);
}

/* Welcome */

.stApp .dl-welcome {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 2rem;
  padding: 2.5rem 0 2rem;
}

.stApp .dl-today {
  margin: 0 0 0.5rem;
  font-size: 0.85rem;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
  color: var(--burgundy);
}

.stApp .dl-welcome h1 {
  margin: 0;
  padding: 0;
  font-size: clamp(2.25rem, 5vw, 3.75rem);
  line-height: 1.05;
  letter-spacing: -0.02em;
}

.stApp .dl-subtitle {
  margin: 0.75rem 0 0;
  font-size: 1.125rem;
  color: var(--text-secondary);
}

.stApp .dl-welcome svg {
  flex-shrink: 0;
  width: 120px;
  height: auto;
}

/* Bento stats */

.stApp .dl-stats {
  display: grid;
  grid-template-columns: 1.3fr 1fr 1fr;
  gap: 1.25rem;
  margin-bottom: 0.5rem;
}

.stApp .dl-stat {
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 1rem;
  min-height: 150px;
  padding: 1.5rem 1.75rem;
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
}

.stApp .dl-stat-label {
  margin: 0;
  font-size: 0.8rem;
  font-weight: 600;
  letter-spacing: 0.12em;
  text-transform: uppercase;
}

.stApp .dl-stat-value {
  margin: 0;
  font-family: var(--font-display);
  font-size: clamp(2.75rem, 5vw, 4rem);
  font-weight: 700;
  line-height: 1;
  font-variant-numeric: tabular-nums;
}

.stApp .dl-stat-total { background: var(--burgundy); color: var(--cream); }
.stApp .dl-stat-done { background: var(--cream); color: var(--burgundy); }
.stApp .dl-stat-done .dl-stat-label { color: var(--text-secondary); }
.stApp .dl-stat-left { background: var(--mint-support); color: var(--text); }
.stApp .dl-stat-left .dl-stat-value { color: var(--burgundy); }

/* Cards (Streamlit containers created with a key) */

.st-key-project_card,
.st-key-pipeline_card,
.st-key-results_card {
  padding: 1.75rem;
  background: var(--cream-light);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow);
}

.stApp .dl-card-title {
  margin: 0;
  font-family: var(--font-display);
  font-size: 1.5rem;
  font-weight: 700;
  color: var(--text);
}

.stApp .dl-card-intro {
  margin: 0.25rem 0 0.25rem;
  font-size: 0.95rem;
  color: var(--text-secondary);
}

/* Inputs */

[data-testid="stTextArea"] label p {
  font-weight: 600;
  color: var(--text);
}

[data-testid="stTextArea"] [data-baseweb="textarea"] {
  background: #FFFFFF;
  border: 1.5px solid var(--cream-dark);
  border-radius: var(--radius-sm);
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}

[data-testid="stTextArea"] [data-baseweb="textarea"]:hover {
  border-color: rgba(128, 0, 32, 0.35);
}

[data-testid="stTextArea"] [data-baseweb="textarea"]:focus-within {
  border-color: var(--burgundy);
  box-shadow: 0 0 0 3px rgba(128, 0, 32, 0.18);
}

[data-testid="stTextArea"] textarea {
  background: #FFFFFF;
  color: var(--text);
  font-family: var(--font-body);
  line-height: 1.5;
}

[data-testid="stTextArea"] textarea::placeholder {
  color: var(--text-secondary);
  opacity: 1;
}

/* Buttons */

.stApp button {
  font-family: var(--font-body);
  font-weight: 600;
  border-radius: var(--radius-sm);
  transition: background-color 0.15s ease, color 0.15s ease, border-color 0.15s ease;
}

.stApp button:focus-visible {
  outline: 3px solid var(--burgundy);
  outline-offset: 2px;
}

[data-testid="stBaseButton-primary"] {
  padding: 0.7rem 1.5rem;
  background: var(--burgundy);
  color: var(--cream-light);
  border: none;
}

[data-testid="stBaseButton-primary"]:hover,
[data-testid="stBaseButton-primary"]:active {
  background: var(--burgundy-dark);
  color: var(--cream-light);
  border: none;
}

[data-testid="stDownloadButton"] button {
  padding: 0.7rem 1.5rem;
  background: transparent;
  color: var(--burgundy);
  border: 1.5px solid var(--burgundy);
}

[data-testid="stDownloadButton"] button:hover {
  background: var(--burgundy);
  color: var(--cream-light);
  border-color: var(--burgundy);
}

/* Expanders and alerts */

[data-testid="stExpander"] details {
  background: var(--cream);
  border: 1px solid var(--cream-dark);
  border-radius: var(--radius-md);
  transition: border-color 0.15s ease;
}

[data-testid="stExpander"] details:hover {
  border-color: rgba(128, 0, 32, 0.3);
}

[data-testid="stExpander"] summary p {
  font-weight: 600;
  color: var(--text);
}

[data-testid="stAlert"] > div {
  border-radius: var(--radius-md);
}

/* Agent pipeline */

.stApp .dl-progress {
  display: flex;
  align-items: center;
  gap: 1.25rem;
  margin: 1rem 0 1.25rem;
}

.stApp .dl-ring {
  position: relative;
  flex-shrink: 0;
  width: 112px;
  aspect-ratio: 1;
}

.stApp .dl-ring svg {
  display: block;
  width: 100%;
  height: 100%;
  transform: rotate(-90deg);
}

.stApp .dl-ring-track,
.stApp .dl-ring-fill {
  fill: none;
  stroke-width: 12;
}

.stApp .dl-ring-track { stroke: var(--cream-dark); }

.stApp .dl-ring-fill {
  stroke: var(--burgundy);
  stroke-linecap: round;
  stroke-dasharray: 100;
  transition: stroke-dashoffset 0.4s ease;
}

.stApp .dl-ring-value {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  margin: 0;
  font-family: var(--font-display);
  font-size: 1.6rem;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.stApp .dl-progress-note {
  margin: 0;
  color: var(--text-secondary);
}

.stApp .dl-progress-note strong {
  display: block;
  font-family: var(--font-display);
  font-size: 1.25rem;
  color: var(--text);
}

.stApp .dl-agents {
  display: grid;
  gap: 0.6rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.stApp .dl-agent {
  display: flex;
  align-items: center;
  gap: 0.85rem;
  margin: 0;
  padding: 0.7rem 0.9rem;
  background: var(--cream);
  border: 1px solid var(--cream-dark);
  border-radius: var(--radius-md);
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.stApp .dl-agent:hover { border-color: rgba(128, 0, 32, 0.3); }

.stApp .dl-agent-icon {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  width: 2rem;
  height: 2rem;
  border-radius: 50%;
  background: var(--cream-dark);
  color: var(--text-secondary);
}

.stApp .dl-agent-icon svg { display: block; }

.stApp .dl-agent-text {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}

.stApp .dl-agent-name {
  margin: 0;
  font-weight: 600;
  line-height: 1.25;
}

.stApp .dl-agent-role {
  margin: 0;
  font-size: 0.8rem;
  color: var(--text-secondary);
}

.stApp .dl-pill {
  flex-shrink: 0;
  padding: 0.25rem 0.7rem;
  font-size: 0.75rem;
  font-weight: 600;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  border-radius: 999px;
  background: var(--cream-dark);
  color: var(--text);
}

.stApp .dl-agent.is-running { background: var(--cream-light); border-color: var(--burgundy); }
.stApp .dl-agent.is-running .dl-agent-icon { background: var(--mint-support); color: var(--burgundy); }
.stApp .dl-agent.is-running .dl-pill { background: var(--mint-support); color: var(--burgundy); }
.stApp .dl-agent.is-running .dl-agent-icon svg { animation: dl-spin 1.2s linear infinite; }

.stApp .dl-agent.is-completed { background: var(--mint); border-color: var(--mint-support); }
.stApp .dl-agent.is-completed .dl-agent-icon { background: var(--burgundy); color: var(--cream-light); }
.stApp .dl-agent.is-completed .dl-pill { background: var(--mint-support); color: var(--text); }

.stApp .dl-agent.is-failed { border-color: var(--burgundy); }
.stApp .dl-agent.is-failed .dl-agent-icon,
.stApp .dl-agent.is-failed .dl-pill { background: var(--burgundy); color: var(--cream-light); }

@keyframes dl-spin { to { transform: rotate(360deg); } }

/* Generated files */

.stApp .dl-files {
  display: grid;
  gap: 0.4rem;
  margin: 0;
  padding: 0;
  list-style: none;
}

.stApp .dl-files li {
  margin: 0;
  padding: 0.5rem 0.8rem;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 0.9rem;
  background: var(--cream-light);
  border: 1px solid var(--cream-dark);
  border-radius: var(--radius-sm);
  overflow-wrap: anywhere;
}

/* Footer */

.stApp .dl-footer {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 0.5rem 1.5rem;
  margin-top: 2rem;
  padding-top: 1.25rem;
  border-top: 1px solid var(--line);
  font-size: 0.9rem;
  color: var(--text-secondary);
}

.stApp .dl-footer p { margin: 0; }

.stApp .dl-signature {
  font-family: var(--font-display);
  font-weight: 700;
  color: var(--burgundy);
}

/* Responsive */

/* Streamlit only stacks columns at 640px, which leaves the pipeline card too
   narrow for the agent names. Share the width first, then stack. */
@media (max-width: 1150px) {
  .st-key-main_columns [data-testid="stColumn"] { flex: 1 1 0; }
}

@media (max-width: 960px) {
  .st-key-main_columns [data-testid="stColumn"] { flex: 1 1 100%; min-width: 100%; }
}

@media (max-width: 640px) {
  [data-testid="stMainBlockContainer"] { padding: 1rem 1rem 2rem; }
  .stApp .dl-welcome { gap: 1rem; padding: 1.75rem 0 1.5rem; }
  .stApp .dl-welcome svg { width: 72px; }
  .stApp .dl-stats { grid-template-columns: 1fr; gap: 0.9rem; }
  .stApp .dl-stat {
    flex-direction: row;
    align-items: center;
    min-height: 0;
    padding: 1.1rem 1.25rem;
    border-radius: var(--radius-md);
  }
  .stApp .dl-stat-value { font-size: 2.25rem; }
  .st-key-project_card,
  .st-key-pipeline_card,
  .st-key-results_card { padding: 1.25rem; border-radius: var(--radius-md); }
  [data-testid="stBaseButton-primary"],
  [data-testid="stDownloadButton"] button { width: 100%; }
}

/* Small phones: tighter agent rows keep long names such as "Documentation" on one line. */
@media (max-width: 380px) {
  .stApp .dl-agent { gap: 0.5rem; padding: 0.7rem 0.6rem; }
  .stApp .dl-agent-icon { width: 1.75rem; height: 1.75rem; }
  .stApp .dl-pill { padding: 0.25rem 0.5rem; }
}

@media (prefers-reduced-motion: reduce) {
  .stApp *, .stApp *::before, .stApp *::after {
    transition: none !important;
    animation: none !important;
  }
}
</style>
"""


BRAND_ICON = """
<svg viewBox="0 0 32 32" width="32" height="32" aria-hidden="true" focusable="false">
  <rect width="32" height="32" rx="9" fill="#800020"/>
  <path d="M12.5 11 7.5 16l5 5M19.5 11l5 5-5 5" fill="none" stroke="#F5EBDD"
        stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
</svg>
"""

WELCOME_ART = """
<svg viewBox="0 0 120 160" width="120" height="160" aria-hidden="true" focusable="false">
  <g fill="none" stroke="#800020" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round">
    <rect x="14" y="34" width="92" height="70" rx="12"/>
    <path d="M14 52h92"/>
    <circle cx="26" cy="43" r="2.5" fill="#800020"/>
    <circle cx="35" cy="43" r="2.5" fill="#800020"/>
    <path d="M44 68l-10 10 10 10M76 68l10 10-10 10M64 64l-8 28"/>
    <path d="M60 104v40"/>
    <path d="M60 134c-13 0-23-8-27-20 13 0 23 8 27 20z"/>
    <path d="M60 122c11 0 20-7 24-17-11 0-20 7-24 17z"/>
    <circle cx="60" cy="18" r="6" fill="#800020"/>
    <path d="M60 4v4M74 18h-4M50 18h-4M69.9 8.1l-2.8 2.8M50.1 8.1l2.8 2.8"/>
  </g>
</svg>
"""


def inject_theme() -> None:
    """Add the Daylight stylesheet to the page."""
    st.markdown(DAYLIGHT_CSS, unsafe_allow_html=True)


def render_topbar() -> None:
    """Show the brand bar at the top of the page."""
    st.markdown(
        f"""
<header class="dl-topbar">
  <div class="dl-brand">{BRAND_ICON}<span class="dl-brand-name">DevCrew AI</span></div>
  <p class="dl-tagline">Multi-agent web application generator</p>
</header>
""",
        unsafe_allow_html=True,
    )


def render_welcome() -> None:
    """Show the greeting section with today's date."""
    today = date.today().strftime("%A, %d %B %Y")
    st.markdown(
        f"""
<section class="dl-welcome" aria-labelledby="dl-welcome-title">
  <div>
    <p class="dl-today">{today}</p>
    <h1 id="dl-welcome-title">Describe it. Your crew builds it.</h1>
    <p class="dl-subtitle">Nine AI agents plan, code, test and review your web application together.</p>
  </div>
  {WELCOME_ART}
</section>
""",
        unsafe_allow_html=True,
    )


def render_card_header(title: str, intro: str) -> None:
    """Show a serif card title with a short intro line."""
    st.markdown(
        f'<h2 class="dl-card-title">{title}</h2>'
        f'<p class="dl-card-intro">{intro}</p>',
        unsafe_allow_html=True,
    )


def render_footer() -> None:
    """Show the page footer."""
    st.markdown(
        """
<footer class="dl-footer">
  <p>Built by a crew of agents, reviewed before you download.</p>
  <p class="dl-signature">DevCrew AI</p>
</footer>
""",
        unsafe_allow_html=True,
    )
