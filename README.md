# DevCrewAI

DevCrewAI is a multi-agent system that builds small web applications (HTML/CSS/vanilla
JavaScript) from a single natural-language request. Six agents collaborate in a
pipeline, each with its own LLM prompt and validated hand-off contract; a real
headless-browser test runner checks the generated app before it is ever shown as
"done," and a revision loop fixes it against that real feedback instead of a
model's own claim that it works.

```
Manager ──requirements──▶ Architect ──architecture──▶ Developer ──files──▶ QA ──test_cases──▶ TestRunner ──test_report──▶ Reviewer ──review_report──▶ Revision
                                                                                                                                  │                         │
                                                                                                                                  └──────── retry? ──────────┘
```

On success, an optional Documentation step writes the generated app's README.

## The 6 agents

| Agent | Produces | Owner |
|---|---|---|
| Manager (`agents/manager.py`) | `requirements`: acceptance criteria, optionally split into features | Ceren |
| Architect (`agents/architect.py`) | `architecture`: file plan, data model, `data-testid` map, `design.criteria_coverage` | Zehra |
| Developer (`agents/developer.py`, `file_generation.py`, `build_plan.py`) | `files`: the generated HTML/CSS/JS | Sinem |
| QA (`agents/qa.py`) | `test_cases`: Playwright-style steps per acceptance criterion | İrem |
| Reviewer (`agents/reviewer.py`) | `review_report`: code-level issues found by reading the generated files | Seray |
| Revision (`agents/revision.py`) | an updated `files` list, targeted at the files QA/Reviewer flagged | Sinem |

Supporting, non-LLM pieces: `testing/runner.py` (İrem) actually executes QA's cases in
headless Chromium — nothing is taken on a model's word; `core/revision_policy.py`
(İrem, Seray) decides whether another revision pass is worth it (revision limit, time
budget, and "the last pass made no progress"); `agents/documentation.py` (Elifnaz)
writes the generated app's README after a successful run; `core/orchestrator.py`
(Ceren, Seray) wires all of the above into `run_project()`.

See [`docs/contracts.md`](docs/contracts.md) for the exact data each agent hands to the
next one, and [`docs/orchestration.md`](docs/orchestration.md) for the pipeline's
retry/feature/budget behavior in detail.

## Setup

Requires Python 3.10+ (developed and tested on 3.12).

```sh
python3.12 -m venv .venv
source .venv/bin/activate        # .venv\Scripts\activate on Windows
pip install -r requirements.txt
python -m playwright install chromium
```

Configure the LLM client (reads process environment variables, does not load `.env`
itself — see [`.env.example`](.env.example) for every setting). For a quick demo
setup with Gemini:

```sh
source setup_demo.sh             # macOS/Linux; setup_demo.ps1 on Windows
```

## Running the app

```sh
streamlit run app.py
```

Describe the application you want in the text box and click "Generate application."
On success you get a downloadable ZIP of the generated files; to view the generated
app itself, unzip it and open `index.html` in a browser, or serve the folder
(`python3 -m http.server`) so relative script/stylesheet paths and `localStorage`
behave the same way the browser-based tests already checked.

## Running the tests

```sh
python -m pytest -q
```

Everything runs against a fake/mock LLM by default, so the suite needs no API key
and no network access. The exception is `testing/runner.py`'s own tests, which launch
real headless Chromium (via Playwright) to execute generated/sample HTML+JS — still
no LLM calls, just a real browser. `evaluation/` holds the single-vs-multi-agent
comparison scripts, which do call a real LLM and are not part of the default test run.
