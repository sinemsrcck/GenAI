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
`LLM_TIMEOUT_SECONDS` is a socket timeout within the platform range, and
`LLM_MAX_RETRIES` counts additional attempts. Set `LLM_JSON_MODE=1` for models supporting Chat Completions JSON object mode.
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

Manager, Architect, Developer and QA run once. QA's case list is wrapped for schema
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
| `stopped` | The time budget, runner suite budget, or two-revision limit was reached. |

The project budget uses a monotonic clock and is checked between synchronous
stages. The shared LLM client caps each socket timeout at the remaining budget
and stops before starting an attempt or retry wait that would exhaust it.
A socket timeout limits individual blocking operations, so a synchronous response,
browser operation, or custom LLM callable can still finish after the deadline.
Stage-specific limits still apply. Runner setup exceptions stop as infrastructure
failures. Browser failures returned as failed cases remain eligible for revision. A runner report
indicating its total suite budget was reached stops the project without a revision.
Case assertions and action timeouts reported by the runner still feed the revision policy.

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
The shared Manager/Requirements schema currently has no `features` field and
Developer starts generation with an empty file list. Incremental builds need
both the shared schema and a Developer interface accepting previous files.
