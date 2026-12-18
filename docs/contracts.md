# DevCrewAI data contracts

The Pydantic v2 models in [`core/schemas.py`](../core/schemas.py) define every object that agents pass to each other. Every model rejects unknown fields (`extra="forbid"`), except `TestStep`.

## Rules

- **Only Zehra changes schemas.** Tell the team about every change before you merge it.
- Before you pass an agent's output on, check it with `validate_output(name, data)`. It returns plain `dict`/`list` data. If the data does not match, it raises `SchemaValidationError` with messages like `issues.0.severity: Input should be ...`.
- Example JSON: `tests/fixtures/developer/*.json` (also `tests/fixtures/qa/`, `tests/fixtures/revision_policy/`).

## LLM interface

```python
LLMCallable = Callable[[str], str]   # prompt in, raw model text out
```

Every agent receives an `LLMCallable`, so tests can inject a fake.

## Flow

```
Ceren   ──requirements──▶ Zehra ──architecture──▶ Sinem ──files──▶ İrem (test_cases → test_report)
                                                                 └──▶ Zeynep (review_report)
İrem: test_report + review_report ──▶ revision_decision ──(retry)──▶ Sinem
Ceren: final_result
```

| Name (`SCHEMAS` key) | Model | Producer | Consumers |
|---|---|---|---|
| `requirements` | `Requirements` | Ceren | Zehra, İrem, Zeynep |
| `architecture` | `Architecture` | Zehra | Sinem, İrem, Zeynep |
| `files` | `list[GeneratedFile]` | Sinem | İrem, Zeynep, Ceren |
| `test_cases` | `TestCases` | İrem | İrem (runner) |
| `test_report` | `TestReport` | İrem | İrem (revision), Sinem |
| `review_report` | `ReviewReport` | Zeynep | İrem (revision), Sinem |
| `revision_decision` | `RevisionDecision` | İrem | Ceren (orchestrator) |
| `final_result` | `FinalResult` | Ceren | user / UI |

## requirements: `Requirements`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| id | str | yes | Ceren | all |
| description | str | yes | Ceren | Zehra, Zeynep |
| acceptance_criteria | list[AcceptanceCriterion] (≥1) | yes | Ceren | Zehra, İrem |
| acceptance_criteria[].id | str | yes | Ceren | İrem |
| acceptance_criteria[].text | str | yes | Ceren | İrem |
| required_test_ids | list[str], default `[]` | no | Ceren (Manager) | Zehra (Architect) |
| features | list[Feature], default `[]` | no | Ceren (Manager) | Ceren (orchestrator), Sinem |
| features[].id | str matching `^F-\d+$` | yes | Ceren | Ceren, Sinem |
| features[].title | non-empty str | yes | Ceren | Ceren, Sinem |
| features[].criteria | list[str] (≥1): acceptance criterion ids | yes | Ceren | Ceren, Sinem |

Each `required_test_ids` value must match `^[a-z0-9-]+$` and be unique. The Architect must use every value unchanged as a `test_ids` value; otherwise `parse_response` raises `ArchitectAgentError` naming the missing values.

`description` may contain a "Visual preferences:" sentence (the user's stated colors, fonts, theme, style or layout) that the Developer's CSS step follows.

### Manager rules

These are checked by `agents/manager.py`, not by the schema.

- `id`, `description` and every acceptance criterion's `id` and `text` are not blank, and criterion ids are unique.
- `features` may be empty or filled. The Features rules below are checked by the schema.

The Manager prompt also asks for the following; `parse_response` does not check it:

- A small app (one main behavior, or fewer than 6 acceptance criteria) has `"features": []`.
- Otherwise there are 2 to 4 features with ids `F-1`, `F-2`, ... in build order: the foundation (data model and main page) first, then the behaviors that depend on it, and roles and navigation last.
- Feature titles are short and user-facing.
- Every criterion is testable with its own and earlier features only, and stays true after later features are added (QA cases run again after each feature).
- A form with all its fields, and any role switch or gate that other actions depend on, belong to the first feature that needs them. Of the role and navigation criteria, only cross-page navigation and checks that admin actions are absent come last.
- With more than one role, one criterion shows that the lower-privilege page or view offers no admin actions (hidden or absent elements).
- With more than one page, one criterion moves between the pages with their links.

If an answer fails validation, `ManagerAgent.run()` asks the model once more, with the problem added to the prompt. If that answer also fails, `ManagerAgentError` reports both errors, without quoting model output. Failed LLM calls (timeout, HTTP errors, cut-off output) are not retried by the agent.

### Features

The Manager produces `features`. The order of the list is the development order. An empty or missing list means the app is built in one step. When the list is not empty:

- feature ids are unique;
- acceptance criterion ids are unique;
- every id in `features[].criteria` exists in `acceptance_criteria`;
- every acceptance criterion belongs to exactly one feature (none missing, none repeated).

The orchestrator builds a non-empty list feature by feature (see `docs/orchestration.md`).

## architecture: `Architecture`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| stack.languages | list[str] | yes | Zehra | Sinem |
| stack.frameworks | list[str] | yes | Zehra | Sinem |
| stack.storage | str \| null | no | Zehra | Sinem |
| files | list[PlannedFile] (≥1): `path`, `purpose`, `depends_on` | yes | Zehra | Sinem |
| files[].depends_on | list[str], default `[]`: other planned files this file uses | no | Zehra | Sinem |
| design | dict (free-form, except `criteria_coverage`) | yes | Zehra | Sinem, Zeynep |
| design.criteria_coverage | dict[str, list[str]]: acceptance criterion id → `data-testid` values | no | Zehra | Sinem, İrem |
| test_ids | dict[str, str]: element name → `data-testid` | yes | Zehra | Sinem, İrem |
| pages | list[Page], default `[]` | no | Zehra | Sinem, İrem |
| pages[].path | str: a planned `.html` file | yes | Zehra | Sinem, İrem |
| pages[].title | str | yes | Zehra | Sinem |
| pages[].test_ids | list[str], default `[]`: `data-testid` values on this page | no | Zehra | Sinem, İrem |

Each `test_ids` value must be non-empty, unique, and match `^[a-z0-9-]+$`.

- Every `depends_on` entry is exactly the `path` of a planned file (no normalization: `./app.js` does not match `app.js`) and is not the file itself.
- Every `pages[].path` ends with `.html`, is the `path` of a planned file, and is listed once.
- Every `pages[].test_ids` entry is one of the `test_ids` **values**. The same id may be on several pages (for example, a menu).

### Architect rules

These are checked by `parse_response` in `agents/architect.py`, not by the schema.

- At most 10 files, only `.html`, `.css` and `.js`, with unique paths; `index.html` is required.
- With **two or more** `.html` files, `pages` is required: every `.html` file is listed (including `index.html`), and every `test_ids` value is on at least one page. QA can use this to know which page to open with `goto`.
- With one `.html` file, `pages` is optional and may list only some test ids.
- `design.criteria_coverage` is optional for validation (the Architect prompt asks for it). If present, every acceptance criterion id is a key, there are no unknown ids, and every value is a list of `test_ids` **values**. The list may be empty (for example, a purely visual criterion).

The Architect prompt also asks for the following; `parse_response` does not check it:

- Each script's `purpose` names, by file name, the page or pages that load it (shared scripts too).
- A stylesheet's `depends_on` lists the HTML pages it styles and the scripts that create elements or add classes it styles.
- A shared script (for example a data store) does not need an `.html` file in its `depends_on`.
- Every navigation link test id is in the `design.criteria_coverage` list of at least one criterion.
- A criterion that requires something to be absent (for example no admin actions on the member page) lists the `test_ids` values of the elements that must not be there; QA checks them with `assert_hidden` or `assert_count` 0.

If an answer fails validation, `ArchitectAgent.run()` asks the model once more, with the error added to the prompt. If that answer also fails, `ArchitectAgentError` reports both errors. Failed LLM calls (timeout, HTTP errors, cut-off output) are not retried by the agent.

## files: `list[GeneratedFile]`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| path | str: safe relative path (see Path rules) | yes | Sinem | İrem, Zeynep, Ceren |
| content | str | yes | Sinem | İrem, Zeynep, Ceren |

### Path rules

`check_safe_path` in `core/schemas.py` (same rules as the Developer agent) checks `PlannedFile.path`, `PlannedFile.depends_on[]`, `Page.path`, `GeneratedFile.path`, `TestError.paths[]`, `ReviewIssue.paths[]` and the `path` of a `goto` test step. `ReviewIssue.file` and `TestError.file` are not checked. A path is rejected if it:

- is empty or contains a NUL character;
- is absolute (leading `/` or `\`, or a Windows drive/anchor such as `C:\` or `C:`);
- contains `:` anywhere (NTFS alternate data streams);
- has a `..` component (split on both `/` and `\`);
- has a component ending with a space or a dot (`app.js.`, `app .js `);
- uses a reserved Windows name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), case-insensitive, checked on the part before the first dot (`con.css`, `LPT1.js`).

Nested relative paths such as `css/style.css` are allowed.

## test_cases: `TestCases`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| cases[].id | str | yes | İrem | runner |
| cases[].criterion_id | str | yes | İrem | runner |
| cases[].description | str | yes | İrem | runner |
| cases[].steps | list[TestStep] | yes | İrem | runner |
| steps[].op | one of the operations below | yes | İrem | runner |
| steps[].test_id | non-empty str | every op except `reload` and `goto` | İrem | runner |
| steps[].within | object `{"test_id": str, "has_text": str}`, both non-empty; `test_id` must be one of the `architecture.test_ids` values and must differ from the step's own `test_id` (a container never contains itself) | no; any op except `reload` and `goto` | İrem | runner |
| steps[].has_text | non-empty str (not only whitespace); `null` is the same as leaving it out | no; any op except `reload` and `goto` | İrem | runner |
| steps[].path | str: safe relative path (see Path rules) | `goto` | İrem | runner |
| steps[].value | str | `fill`, `select` | İrem | runner |
| steps[].key | str | `press` | İrem | runner |
| steps[].checked | bool | `assert_checked` | İrem | runner |
| steps[].equals | int (not bool) for `assert_count`; str for `assert_text`, `assert_value`, `assert_any_text` and `assert_no_text` | `assert_count`, `assert_text`, `assert_value`, `assert_any_text`, `assert_no_text` | İrem | runner |

### Test step operations

| op | Extra fields | What the runner does |
|---|---|---|
| `click` | | Clicks the element. |
| `fill` | `value` | Types `value` into a text `<input>` or `<textarea>`. |
| `select` | `value` | Chooses the `<option>` of a `<select>` that matches `value` (QA writes the `value` attribute). |
| `check` / `uncheck` | | Sets the checkbox state. |
| `hover` | | Moves the mouse over the element. |
| `press` | `key` | Presses a keyboard key on the element. |
| `reload` | | Reloads the page. |
| `goto` | `path` | Opens another page of the app, for example `about.html`. No full URLs or leading `/`. |
| `assert_visible` / `assert_hidden` | | Waits until the element is visible / hidden or absent. |
| `assert_enabled` / `assert_disabled` | | Checks that the element is enabled / disabled. |
| `assert_checked` | `checked` | Checks the checkbox state. |
| `assert_count` | `equals` (int) | Counts all elements with the `test_id`. |
| `assert_text` | `equals` (str) | Compares the visible element's text, with surrounding whitespace removed. |
| `assert_value` | `equals` (str) | Compares the live value of an `<input>`, `<textarea>` or `<select>`. |
| `assert_any_text` | `equals` (str) | Passes if at least one element with the `test_id` has exactly this text (surrounding whitespace removed). Content-based, not positional. |
| `assert_no_text` | `equals` (str) | Passes if no element with the `test_id` has this text. Like `assert_hidden`, it is exempt from the page rule (the element may be absent). |

Except for `assert_count`, `assert_any_text` and `assert_no_text`, element operations act on the first element with the `test_id`.

Optional `within` scopes a step to a container instead of the first match on the page: the runner picks the elements with `within.test_id` whose text contains `within.has_text`, then looks for the step's `test_id` inside them. This lets a step reach one specific row or card (for example the newly added item) rather than seed data. It applies to every op except `reload` and `goto`, including `assert_count`, `assert_any_text` and `assert_no_text`. The page rule always applies to `within.test_id`: it is a presence reference, so it is never exempt, even when the step's own op is `assert_hidden`, `assert_no_text` or `assert_count` 0.

Optional step-level `has_text` keeps only the elements with the step's own `test_id` whose whole text, after leading and trailing whitespace is removed, is exactly `has_text`. The match is case-sensitive, and any run of whitespace inside the text counts as one space. It is not a locator of its own: it only narrows the `test_id`. It differs from `within.has_text`, which selects a surrounding container whose text contains the value as a case-insensitive substring and then looks inside it, while `has_text` picks among the elements themselves by their exact text. Both can be used in one step: the runner first scopes to the `within` container, then applies the `has_text` filter inside it. For an operation on a single element, more than one exact match fails the step as "ambiguous". `assert_count`, `assert_any_text` and `assert_no_text` allow several matches and count or search only the elements that match `has_text`. Use `has_text` when the repeated element itself shows the distinguishing text (an answer option, a choice button, a tab); use `within` to reach an element inside a row or card.

The schema checks the fields above. Types are strict: values are not converted (for example, `"1"` is not accepted as `1`). `TestStep` allows extra fields. `agents/qa.py` also requires that:

- every `test_id` is one of the `architecture.test_ids` **values**;
- every acceptance criterion has at least one case, and each `criterion_id` is a known one;
- case ids are unique, and `cases` and each `steps` list are not empty.

## test_report: `TestReport`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| passed | bool | yes | İrem | revision, Ceren |
| cases[] | CaseResult: `id`, `criterion_id`, `description`, `status` (`passed`/`failed`), `message` (default `""`) | yes | İrem | revision, Sinem |
| errors[].case_id | str | yes | İrem | Sinem |
| errors[].message | str | yes | İrem | Sinem |
| errors[].criterion_id / file / location / type | str \| null | no | İrem | Sinem |
| errors[].paths | list[str] (default `[]`): files related to the error; each a safe path | no | İrem | Sinem |
| errors[].steps | list[TestStep] (default `[]`): the failing case's full steps | no | İrem | Sinem |
| errors[].failed_step | int \| null (≥0): index into `steps` of the one that failed, when known | no | İrem | Sinem |
| errors[].console_errors | list[str] (default `[]`): JS errors the page logged during the failing case (uncaught exceptions, `console.error`), at most 5, each ≤300 chars; omitted when none. A JS error alone does not fail a case | no | İrem | Sinem |

## review_report: `ReviewReport`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| approved | bool | yes | Zeynep | revision, Ceren |
| issues[].id | str | yes | Zeynep | Sinem |
| issues[].severity | `low` `medium` `high` `critical` | yes | Zeynep | revision, Sinem |
| issues[].category | str | yes | Zeynep | Sinem |
| issues[].file | str | yes | Zeynep | Sinem |
| issues[].paths | list[str] (default `[]`): files to change; 1 = single-file, 2+ = cross-file, empty = general; each a safe path | no | Zeynep | Sinem |
| issues[].location | str \| null | no | Zeynep | Sinem |
| issues[].description | str | yes | Zeynep | Sinem |
| issues[].suggestion | str | yes | Zeynep | Sinem |

## revision_decision: `RevisionDecision`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| retry | bool | yes | İrem | Ceren |
| reason | str | yes | İrem | Ceren, logs |

## final_result: `FinalResult`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| status | `success` `failed` `stopped` | yes | Ceren | user / UI |
| files | list[GeneratedFile] | yes | Ceren | user / UI |
| reports | dict (e.g. `test_report`, `review_report`) | yes | Ceren | user / UI |
| logs | list[str] | yes | Ceren | user / UI |
| revisions | int ≥ 0 | yes | Ceren | user / UI |
