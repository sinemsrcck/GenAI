# Code Review and Evaluation (Zeynep)

> Draft. Section 3 stays empty until the real experiment has been run. No number in this file is estimated by hand.

## 1. Code Reviewer agent

The Reviewer reads the requirements, the architecture and the generated files and returns a `review_report`
(`approved`, `issues`). It does not run the app; browser testing belongs to the QA agent.

The review has two layers:

1. **LLM review**: requirement compliance, security, correctness, duplication, readability and accessibility.
2. **Rule-based checks** that do not depend on the model: missing `data-testid` values from the architecture,
   user text written with `innerHTML` / `insertAdjacentHTML` / `document.write`, `eval` / `new Function`, and
   scripts or stylesheets loaded from other sites.

Each issue has a severity (`low`, `medium`, `high`, `critical`), a file, a location, a description and a concrete
suggestion. The decision is not left to the model: the report is not approved exactly when a `high` or `critical`
issue exists, so style notes alone do not use up a revision. Every report is validated against the shared schema.

## 2. Experiment method

**Question.** Does the multi-agent pipeline produce better small web apps than a single LLM call, and what does it cost?

**Systems.**
- *Single agent (baseline)*: one LLM call turns the request into the files. No planning, testing or revision.
- *Multi agent*: the full DevCrew AI pipeline (requirements, architecture, code, tests, review, revision).

Both use the same model and receive the same request text.

**Tasks.** Three small apps, each with a fixed request that names the required `data-testid` values:

| Task | What it must do | Acceptance tests | Criteria |
|---|---|---|---|
| To-Do List | add, complete, delete, keep after refresh | 7 | 6 |
| Tip Calculator | total and per-person amounts, input validation | 7 | 6 |
| Word Counter | live word and character counts, clear | 7 | 5 |

**Independent acceptance tests.** The tests were written by hand and are never shown to either system. They run in
headless Chromium through the same Playwright runner for both systems. Each task also has a hand-written reference
app that is used to check the tests themselves.

**Runs.** 3 tasks x 3 repeats x 2 systems = 18 runs.

**Measures.**
- *Success rate*: share of runs in which every acceptance test passes.
- *Test pass rate*: mean share of acceptance tests passed.
- *Requirements met*: mean share of criteria whose tests all pass.
- *Time*: generation time in seconds (the final acceptance run is not counted).
- *LLM calls* and *tokens*: tokens are estimated as characters / 4 because the LLM interface returns text only.

**Limitations.** Three small tasks and three repeats give an indication, not a statistically strong result. Token
counts are estimates. The apps are limited to HTML, CSS and JavaScript.

## 3. Results

_To be filled after the experiment: table from `evaluation/charts/summary.md`, `quality.png`, `cost.png`,
and a short discussion of where each system failed (`error` column of `results.csv`)._

## How to reproduce

```
python -m evaluation.acceptance --reference   # checks the tests on the reference apps
python -m evaluation.compare                  # 18 runs, writes evaluation/results.csv
python -m evaluation.charts                   # graphs and summary table
```
