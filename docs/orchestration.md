# DevCrew orchestration

`core.orchestrator.run_project(request, llm=None, *, on_event=None, documentation=None, timeout_seconds=300) -> dict`
returns the project's validated `FinalResult`. `request` is a string and `llm` is the shared
`Callable[[str], str]`. Omitting `llm` uses the configured shared client. Baseline remains
independent and Compare can continue calling `run_project(request, llm=wrapped_llm)`.

## Clean setup and configuration

The core modules require Python 3.10 or newer. Development and the verification
suite were checked on Python 3.12. Install the requirements and the browser test
tools from the repository root:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt pytest==9.2.0 playwright==1.65.3
python -m playwright install chromium
unset DEVCREW_E2E_REAL
python -m pytest -q -rs
```

Playwright also needs Chromium's operating system libraries. On a supported Linux
host, `python -m playwright install --with-deps chromium` can install those
prerequisites with the host's required privileges. The test suite uses a fake LLM
unless the real-model test is explicitly enabled. The Cloud setup uses an
image-provided Chromium with a configured `PLAYWRIGHT_BROWSERS_PATH`.

The client reads process environment variables on each call. It does not
automatically load `.env`. Use `.env.example` as the list of settings and export
them from your shell or configure them through the environment's secret settings.
`LLM_API_URL` is the full HTTPS Chat Completions endpoint, `LLM_MODEL` is the
provider's model identifier, and `LLM_API_KEY` supplies the Bearer credential.
`LLM_TIMEOUT_SECONDS` is a socket timeout within the platform range (default 120), and
`LLM_MAX_RETRIES` counts additional attempts. A timed-out attempt is retried, so one stuck call can
wait up to (1 + `LLM_MAX_RETRIES`) × `LLM_TIMEOUT_SECONDS`; that wait counts against
`PROJECT_TIMEOUT_SECONDS`. Set `LLM_JSON_MODE=1` for models supporting Chat Completions JSON object mode.
The default (`0`) leaves the response format unchanged. The configured endpoint receives
both the credential and the model input, which can include project requirements
and generated files. Use the team's trusted provider endpoint.

## Calling the pipeline

```python
from core.orchestrator import run_project

# The test harness supplies fake_llm. An application can omit llm to use core.llm.
result = run_project("Build a counter.", llm=fake_llm)
assert result["status"] in {"success", "failed", "stopped"}
```

The initial Manager, Architect, Developer and QA stages each run once. Manager,
Architect and QA can make one validation retry; Developer calls the model per file.
QA's case list is wrapped for schema
validation, then the same cases run against each new file version. Review also runs
against each version. The existing `decide_revision` policy receives both validated
reports and the count of completed revisions. The count advances only after Revision
returns a valid replacement file list. The validated `requirements`, `architecture`
and `test_cases` (as `{"cases": [...]}`) stay in `reports` once their stages complete,
even if the project later fails or stops. On a successful revision the prior
`test_report`, `review_report` and `revision_decision` are cleared so that only
reports for the current file version are returned.

| Status | Meaning |
| --- | --- |
| `success` | Browser checks passed and Reviewer approved. If a documentation hook was configured, it also completed. |
| `failed` | A stage raised an error or returned invalid output. Last validated files, intermediate outputs and any reports for that version remain available. |
| `stopped` | The time budget, runner suite budget, or applicable revision limit was reached. |

The project budget uses a monotonic clock and is checked between synchronous
stages. The shared LLM client caps each socket timeout at the remaining budget
and stops before starting an attempt or retry wait that would exhaust it.
A socket timeout limits individual blocking operations, so a synchronous response,
browser operation, or custom LLM callable can still finish after the deadline.
Stage-specific limits still apply. Runner setup exceptions stop as infrastructure
failures. Browser failures returned as failed cases remain eligible for revision. A runner report
indicating its total suite budget was reached stops the project without a revision.
Case assertions and action timeouts reported by the runner still feed the revision policy.

QA stage failures include a safe category and detail in the execution log
(`FinalResult.logs`) and the `error` callback. QA validation categories come
from `qa_error_category()`. A recognized LLM configuration, LLM request, or
schema error in the exception chain keeps its original category. Unrecognized
stage errors use the generic message. Raw exceptions, prompts, model responses,
credentials, and generated test IDs are excluded from these error messages.
A failed QA stage stops the pipeline before the Runner starts for that feature.

## Status events for Streamlit

`on_event` is an optional synchronous `Callable[[dict], None]`. Zehra's existing
two-argument call remains valid. Elifnaz can use the keyword argument to record
events in a UI adapter:

```python
events = []
result = run_project("Build a counter.", llm=fake_llm, on_event=events.append)
```

An event contains `stage`, `event`, `revisions`, and `message`. The final event
also contains `status`. Revision events use the `Revision` stage. Its start carries
the count before that pass and completion carries the incremented count.

```json
{"stage":"Revision","event":"started","revisions":0,"message":"Revision started."}
{"stage":"Revision","event":"completed","revisions":1,"message":"Revision completed."}
{"stage":"Project","event":"finished","revisions":1,"message":"Project finished with status success.","status":"success"}
```

Stages emit `started`, followed by `completed` or `error`. A skipped Documentation
stage emits `skipped`; a project stop emits `stopped` before `finished`. Callback
exceptions disable subsequent callback delivery and add a generic log entry.
Error events include a safe `category` and `detail`. `RevisionPolicy` emits a
`decision` event with `retry` and a safe `reason` for each round. The reason also
appears in the project logs. LLM `retry` events include `reason`, the next
`attempt` number (one-based), and `wait_seconds`. Retry details are also available
through Python logging at INFO level on `core.llm`. These messages omit prompts,
provider error bodies, and model-authored identifiers.
The final result keeps `logs` as a list of strings.

## Documentation and product delivery

The future documentation adapter can implement
`documentation(requirements: dict, architecture: dict, files: list) -> str`
and pass it as `run_project(..., documentation=adapter)`. The hook runs after
tests pass and review is approved. The hook receives copies of the validated data.
The returned text is stored in
`reports["documentation"]`. With no hook, the skip is logged and core success
remains possible. A configured hook that fails produces a failed result with
the evaluated files and reports available.

Once DocumentationAgent has a concrete signature, the adapter can translate
these validated inputs into its actual call using the same model. Persistent
workspace writes, Streamlit rendering and ZIP export belong to the delivery
layer. Core success indicates the generated app passed the core checks.

The files in [examples/orchestrator](../examples/orchestrator/) contain logs
captured from deterministic mock runs of the implementation. They cover initial
success, success after one revision, and stopping at the revision limit.

## File generation and provider pacing

Use `with core.llm.text_mode():` around a raw file generation call. The override
is local to the current execution context and restores the previous mode on exit.
A provider token cutoff raises `core.llm.LLMTruncatedResponseError` without a
client retry. The file generation layer can use that signal for one file-level
retry. HTTP 413 signals the request size limit. HTTP 429 keeps its bounded
Retry-After/backoff handling.

`LLM_MIN_INTERVAL_SECONDS=0` disables pacing. For example, `12` spaces request
starts across sessions in the same process. Retries use the later of the
pacing interval and provider/backoff delay, subject to the project deadline.
This does not enforce daily quotas, token-per-minute quotas, or limits shared
across processes.

## Incremental development contract

Feature planning validates ordered, nonoverlapping coverage of acceptance criteria.
The shared Requirements schema validates `features` and exact criteria coverage.
With a nonempty list, Manager and Architect still run one logical stage each.
The same full requirements and architecture go to each Developer call:
`run(requirements, architecture, files=previous_files, feature=feature_id)`.
The first call receives `files=None`; subsequent calls receive a copy of the
latest validated files, including revisions. The returned list replaces that
state only after validation. Earlier paths must remain, duplicate and unplanned
paths are rejected, and the last round must contain every planned file. An
intermediate build may omit future pages but needs the runner entry point.

QA generates cases once per new feature. It scopes the plan to existing pages
and uses `design.criteria_coverage` to hide selectors mapped only to later
features, even when they share the current page. Shared selectors and selectors
required by active criteria stay testable, including missing elements. When
coverage does not identify a selector's feature, QA retains the existing page
rules rather than guessing from names. Each run reuses earlier cases, so it checks the cumulative set
and distinguishes regressions. Case IDs are namespaced by feature ID. Reviewer
runs only in the final round and is repeated after final fixes. All rounds share
one revision counter and one deadline. The two normal revisions apply across the
project. A feature build can use a third revision only during final verification
when all cumulative tests pass and the Reviewer withholds approval. The same
deadline, no-progress checks, and file validation apply. The orchestrator records
a completed extra revision in the execution log and emits a Revision callback
with event `extra_revision`. It then reruns all cumulative tests and the Reviewer.
Documentation runs only after the final review and cumulative regression pass.

When an intermediate revision makes no progress, the build proceeds to the
next feature. The decision log records the reason and number of unresolved
tests. The feature metrics and callback include a `deferred_tests` list with
`test_id`, `criterion_id`, and `reason` for each newly deferred test. Deferred
cases keep their failure counts in the round that deferred them and are skipped
in subsequent intermediate runs. Final verification runs every original case,
including deferred cases, and still requires Reviewer approval. A deferred
failure may be an application defect. Reaching the revision limit alone still
stops the project. If no progress and the limit coincide during an intermediate
round, the decision records both and defers the unresolved tests.

With no features or an empty list the legacy two-argument Developer flow is used.
Developer supports the keyword-only `files` and `feature` arguments and returns
all files built so far.

The Manager returns an empty features list for small apps and groups larger apps into 2 to 4 features (see docs/contracts.md).
This behavior takes effect when [PR #53](https://github.com/sinemsrcck/GenAI/pull/53)
is merged. Avoid unnecessary splits: the team estimated one three-feature example could rise
from about 9 to 17 LLM calls. Actual counts depend on files, QA and retries.

## HTTP 503 backoff

HTTP 503 retry delays are 30, 45, and 60 seconds. Additional retries keep the
60-second delay. The default `LLM_MAX_RETRIES=2` schedules 75 seconds of backoff
before the third primary attempt, excluding request time. A longer valid
`Retry-After` takes precedence up to the existing 60-second cap. The retry delay
and minimum request interval overlap. If the remaining project budget cannot
fit the next retry, the request stops with a budget error. Fallback remains
eligible after the primary exhausts its retries, provided there is time left
for the fallback call.

## Optional fallback provider

Set all three fallback variables or leave all three blank. After the primary
provider exhausts its retries on HTTP 429, HTTP 503, or a timeout, the same
prompt can go to the fallback once. Permanent errors and token truncation retain
their current handling. A failed fallback preserves the primary error. Subsequent
calls start with the primary provider. Both endpoints use the same JSON/text
context, per-attempt timeout, pacing and project deadline. The final 429 delay or a final 503 Retry-After header
still applies before switching. Logs record only the fallback host, model and
safe failure category.

For a demo, set the primary to Gemini and optionally configure Groq as backup:

```dotenv
LLM_API_URL=https://generativelanguage.googleapis.com/v1beta/openai/chat/completions
# Set the team-approved Gemini model ID.
LLM_MODEL=
LLM_API_KEY=
LLM_FALLBACK_API_URL=https://api.groq.com/openai/v1/chat/completions
LLM_FALLBACK_MODEL=openai/gpt-oss-120b
LLM_FALLBACK_API_KEY=
```

Supply separate Gemini and Groq keys through environment secrets. Keep fallback disabled for
controlled comparisons so each run measures one model.

## Measuring a live demo

Use a To-Do List, a library management system and a university management system
in ascending complexity. Record total and per-stage time, model attempts,
provider usage tokens when available, fallback usage, criterion coverage and actual
browser results. Track retained files and full regression once feature builds are
available. Ten planned files can yield more than twenty requests from generation
and review alone, before validation, revision, or fallback. A 12-second interval
adds at least 240 seconds between the first and twenty-first starts in an otherwise
instantaneous run. Compare measured latency to the project budget before tuning
it. Browser budgets are separate: the suite limit can scale by case count, and
the per-step timeout remains independent. No default was changed here.
