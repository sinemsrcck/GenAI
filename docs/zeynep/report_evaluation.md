# Code Review and Evaluation (Zeynep)

> Draft. Section 3 reports the first full run (7 December). No number in this file is estimated by hand; all come from
> `evaluation/results.csv`.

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

Both use the same model and receive the same request text. Model: `openai/gpt-oss-120b` through the Groq API
(OpenAI-compatible endpoint, free tier). JSON mode was switched on (`LLM_JSON_MODE=1`) for both systems, because
without it the model often broke the JSON when it wrote code inside it. The team model `gemini-3.6-flash` could
not be used: its free tier allows only 20 requests per day, while one full experiment needs about 100.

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

First full run: 18 runs on 7 December, 30 s pause between runs (`python -m evaluation.compare --pause 30`).

| System | Task | Runs | Success | Tests passed | Requirements met | Time (s) | LLM calls | Tokens (est.) |
|---|---|---|---|---|---|---|---|---|
| Single agent | Tip calc. | 3 | 100% | 100% | 100% | 3.9 | 1.0 | 1,263 |
| Multi agent | Tip calc. | 3 | 33% | 62% | 61% | 113.3 | 5.0 | 13,041 |
| Single agent | To-Do | 3 | 100% | 100% | 100% | 3.9 | 1.0 | 1,119 |
| Multi agent | To-Do | 3 | 0% | 0% | 0% | 34.4 | 2.3 | 4,527 |
| Single agent | Word counter | 3 | 33% | 52% | 47% | 4.1 | 1.0 | 765 |
| Multi agent | Word counter | 3 | 33% | 33% | 33% | 317.6 | 3.0 | 4,759 |
| **Single agent** | **All tasks** | 9 | **78%** | **84%** | **82%** | **4.0** | 1.0 | 1,049 |
| **Multi agent** | **All tasks** | 9 | **22%** | **32%** | **31%** | **155.1** | 3.4 | 7,443 |

![Quality](../../evaluation/charts/quality.png)
![Cost](../../evaluation/charts/cost.png)

**Main result.** In this run the single agent was clearly better: 7 of 9 runs passed every acceptance test, against
2 of 9 for the multi-agent pipeline. It was also about 40 times faster and used about 7 times fewer tokens.

**Where the multi-agent pipeline failed.** 7 of its 9 runs did not finish with status `success`:

- *Developer* (3 runs): the model's answer did not match the files contract, e.g. a planned file (`app.js`) was
  missing. The pipeline stops at once; the revision loop only handles failing tests, not invalid output.
- *Manager / Architect* (3 runs): two word-counter runs stopped at about 300 s, which is the project time budget.
  Most of that time was spent waiting for the free-tier limit of 8,000 tokens per minute, so these failures say
  more about the API limit than about the agents. One To-Do run failed at Manager after 3 s.
- *Revision* (1 run): the word-counter app already passed all 7 acceptance tests, but the run ended with `failed`
  because the revision step broke. The acceptance tests count it as a success.

When the pipeline did finish, the results were good: tip calculator 7/7 and 6/7, word counter 7/7.

**Where the single agent failed.** Only on the word counter (2 of 3 runs, 2/7 tests each). The live counts did not
match the expected word and character counts, which is exactly the kind of error the multi-agent test-and-revise
loop is designed to catch.

**Interpretation.** With a strict output contract, every extra LLM call is another chance for a format error, and
the pipeline has no retry for that. The multi-agent design therefore lost on reliability before its testing and
revision steps could help. Two changes would make the comparison fairer and are planned before 14 December:
a retry when an agent returns invalid output (Developer), and a paid or higher rate limit so that runs are not
stopped by the time budget.

**Limits of this run.** 3 tasks x 3 repeats on one model; the free-tier rate limit affected the multi-agent times
and two of its failures. Token counts are estimates (characters / 4) and do not include retried requests.

## How to reproduce

```
python -m evaluation.acceptance --reference   # checks the tests on the reference apps
python -m evaluation.compare                  # 18 runs, writes evaluation/results.csv
python -m evaluation.charts                   # graphs and summary table
```
