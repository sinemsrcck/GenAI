# Code Review and Evaluation (Zeynep)

> Final version (17 December). No number in this file is estimated by hand; all come from `evaluation/results.csv`
> (final Gemini runs, 13-15 December). The full write-up with figures is `Zeynep_Evaluation_Summary.docx`.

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

**Question.** Does the six-agent pipeline build better small web apps than one LLM call, and what do the extra
agents cost in time and tokens?

**Systems.**
- *Single agent (baseline, `evaluation/baseline.py`)*: one LLM call turns the request into the files. No planning,
  testing or revision.
- *Multi agent*: the full pipeline from `core/orchestrator.py` (Manager, Architect, Developer, QA, Reviewer,
  Revision, Documentation), with at most two revisions.

**Model and code.** Both systems use `gemini-3.6-flash` through the Google AI Studio OpenAI-compatible endpoint,
with JSON mode on (`LLM_JSON_MODE=1`). Every run used commit `648cd4d` on main, checked out so that later merges
could not change the results. At this commit the Developer writes the app file by file as raw code.

**Tasks.** Three small apps, each with a fixed request that names the required `data-testid` values:

| Task | What it must do | Acceptance tests | Criteria |
|---|---|---|---|
| To-Do List | add, complete, delete, keep after refresh | 7 | 6 |
| Tip Calculator | total and per-person amounts, input validation | 7 | 6 |
| Word Counter | live word and character counts, clear | 7 | 5 |

**Independent acceptance tests.** The tests in `evaluation/acceptance/` were written by hand and are never shown to
either system. They run in headless Chromium through the same Playwright runner for both systems. Each task also
has a hand-written reference app (`python -m evaluation.acceptance --reference`), so a failing test means a wrong
app, not a wrong test.

**Runs.** 3 tasks x 3 repeats x 2 systems = 18 runs. The free Gemini tier allows only a few requests per day per
key, so the tasks were split between team members, each with their own AI Studio key, on the same commit:
Tip Calculator on 13 December, To-Do on 14 December, Word Counter on 15 December. Runs were separated by a 60 s
pause (30 s for Tip Calculator). Failed runs were kept and never repeated.

**Measures.**
- *Success rate*: share of runs in which every acceptance test passes.
- *Tests passed*: mean share of acceptance tests passed.
- *Requirements met*: mean share of criteria whose tests all pass.
- *Time*: generation time in seconds (the final acceptance run is not counted).
- *LLM calls* and *tokens*: tokens are estimated as characters / 4 because the LLM interface returns text only.

## 3. Results

| System | Task | Runs | Success | Tests passed | Requirements met | Time (s) | LLM calls | Tokens (est.) |
|---|---|---|---|---|---|---|---|---|
| Single agent | Tip calc. | 3 | 33% | 33% | 33% | 40.0 | 1.0 | 997 |
| Multi agent | Tip calc. | 3 | 67% | 67% | 67% | 156.1 | 6.3 | 20,334 |
| Single agent | To-Do | 3 | 67% | 67% | 67% | 27.0 | 1.0 | 1,293 |
| Multi agent | To-Do | 3 | 67% | 67% | 67% | 124.4 | 6.3 | 17,678 |
| Single agent | Word counter | 3 | 0% | 0% | 0% | 51.2 | 1.0 | 333 |
| Multi agent | Word counter | 3 | 67% | 67% | 67% | 105.5 | 6.3 | 15,292 |
| **Single agent** | **All tasks** | 9 | **33%** | **33%** | **33%** | **39.4** | 1.0 | 874 |
| **Multi agent** | **All tasks** | 9 | **67%** | **67%** | **67%** | **128.7** | 6.3 | 17,768 |

![Quality](../../evaluation/charts/quality.png)
![Cost](../../evaluation/charts/cost.png)

**Main result.** The multi-agent pipeline was clearly more reliable: 6 of 9 runs passed every acceptance test,
against 3 of 9 for the single agent. It won on two tasks and tied on To-Do. The results were all or nothing: every
successful run passed 7/7 tests and met every criterion, every failed run passed none.

**Cost.** On successful runs alone the single agent needed 1 LLM call, about 24 s and about 1,900 tokens; the multi
agent needed 9 calls, about 152 s and about 26,000 tokens, so about 14 times more tokens and 6 times more time.

**Failure analysis.**

| System | Failed runs | What happened |
|---|---|---|
| Single agent | 6 of 9 | Always invalid JSON: the whole app written as code inside one JSON answer broke (unescaped control character, missing comma). No app, all 7 tests failed. (Tip 2, To-Do 1, Word Counter 3) |
| Multi agent | 3 of 9 | Always at the Manager, the first stage: the LLM request failed or returned an unusable answer (one run per task). The Tip Calculator failure came as the day's free quota ran out. |

**Interpretation.** Writing code per file seems to help reliability: the multi-agent Developer never needs the long
JSON answer that broke the single agent. Once the pipeline got past the Manager it never failed: all 6 runs that
reached the Architect ended with 7/7 tests passed. The price is cost, and on a rate-limited free tier the quota
also runs out much faster.

## 4. Case study: Athena Library, a two-page app

On 17 December the final pipeline (Manager splits criteria into features and carries the requested colours and
fonts into the requirements, Developer builds one feature at a time) was run on a larger request: Athena Library,
with a member catalog page and a separate admin page. The run produced seven files:

| File | Role |
|---|---|
| `index.html`, `app.js` | member catalog: statistics, search, category and availability filters, borrow and return |
| `admin.html`, `admin.js` | admin portal: one form to add and edit books, delete, success and error messages |
| `store.js` | shared localStorage store with seed data, validation and statistics, loaded by both pages |
| `style.css` | shared stylesheet with the requested palette (forest green, ivory, gold) and serif headings |
| `README.md` | written by the Documentation agent |

We tested the downloaded ZIP in headless Chrome with our own Playwright script, not seen by the system. The ZIP
holds only the app and its README, not this run's requirements, so we wrote 19 checks from the features the README
promises: **all 19 passed**, with no JavaScript errors. They cover the seed books and live statistics, every field on
the cards, search by title and author, category and availability filters, borrow and return with statistics,
add, edit and delete, rejection of a blank title, author or category, of a spaces-only author (add and edit) and of
an invalid year, admin controls hidden on the member page, navigation, and data kept after a reload.

An earlier run of a simpler version of the same request, also on 17 December, met 12 of 13 criteria in the same
kind of check; its one gap was that the edit dialog accepted a spaces-only author. Athena Library rejects this case.
Neither generated app was changed by hand.

A run before that stopped before the member features were built: a generated test scoped a row to itself, could
never pass, and the Revision agent spent both revisions on correct files. This led to two Revision changes on
main: the JavaScript files loaded by failing pages are now revision targets too, and the loop stops early when a
revision changed no file or left exactly the same tests failing. The Athena Library ZIP has no run logs, so it does
not show how many revisions this run used.

## 5. Limitations

- Three small tasks and three repeats give an indication, not a statistically strong result.
- The free Gemini tier caused 429 (quota) and 503 (overloaded) errors. Runs clearly ruined by an outage were
  discarded and run again later; failures inside a valid run were kept. Some Manager failures may come from the API.
- Tasks ran on different days with different members' keys, all on the same commit and settings.
- Token counts are estimates (characters / 4) and do not include retried requests.
- The Athena Library check was written from the README, because the exported ZIP holds no requirements or logs
  (see section 4).
- An earlier pilot on 7 December (Groq `openai/gpt-oss-120b`, older pipeline) favoured the single agent (7/9 against
  2/9). It used a different model and code version, so it is not mixed with these results.

**Limits of the pipeline itself**, seen in the larger library runs (known limitations of the delivered version):

- *The revision limit is two for the whole project, not per feature* (`DEFAULT_MAX_REVISIONS` in
  `core/revision_policy.py`). If the first feature uses both revisions, the project stops and later features never
  start. The first library run stopped this way.
- *One error stops the whole project.* Each agent retries an invalid answer once, but if a stage still fails (for
  example a Manager model error, a file outside the plan, or test cases that do not match the feature's criteria),
  the run ends as failed. There is no resume from the last finished feature, and a stopped or failed run offers no
  ZIP in the interface, only the result JSON.
- *A wrong generated test uses up revisions.* Revision can change only app files, not test cases, and the pipeline
  does not decide whether a failure is the app's fault or the test's. The no-progress check stops wasted attempts,
  but it still ends the project.
- *The Reviewer runs only after the last feature.* A high-severity issue found there uses the remaining revisions;
  if none are left, the project stops.

Next steps: a retry when the Manager gets an unusable answer, saving the requirements with every exported ZIP, a
revision limit per feature with resume from the last finished feature, sending test faults back to QA instead of
Revision, and a higher rate limit so that more tasks and repeats can run on one day with one key.

## How to reproduce

```
git checkout 648cd4d
python -m evaluation.acceptance --reference   # checks the tests on the reference apps
python -m evaluation.compare --tasks <task> --pause 60 --results evaluation/results_<task>.csv
python -m evaluation.charts                   # graphs and summary table from evaluation/results.csv
```
