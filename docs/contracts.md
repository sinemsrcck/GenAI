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

Each `required_test_ids` value must match `^[a-z0-9-]+$` and be unique. The Architect must use every value unchanged as a `test_ids` value; otherwise `parse_response` raises `ArchitectAgentError` naming the missing values.

## architecture: `Architecture`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| stack.languages | list[str] | yes | Zehra | Sinem |
| stack.frameworks | list[str] | yes | Zehra | Sinem |
| stack.storage | str \| null | no | Zehra | Sinem |
| files | list[PlannedFile] (≥1): `path`, `purpose` | yes | Zehra | Sinem |
| design | dict (free-form) | yes | Zehra | Sinem, Zeynep |
| test_ids | dict[str, str]: element name → `data-testid` | yes | Zehra | Sinem, İrem |

Each `test_ids` value must be non-empty, unique, and match `^[a-z0-9-]+$`.

## files: `list[GeneratedFile]`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| path | str: safe relative path (see Path rules) | yes | Sinem | İrem, Zeynep, Ceren |

### Path rules

`PlannedFile.path` and `GeneratedFile.path` are both checked by `check_safe_path` in `core/schemas.py` (same rules as the Developer agent). A path is rejected if it:

- is empty or contains a NUL character;
- is absolute (leading `/` or `\`, or a Windows drive/anchor such as `C:\` or `C:`);
- contains `:` anywhere (NTFS alternate data streams);
- has a `..` component (split on both `/` and `\`);
- has a component ending with a space or a dot (`app.js.`, `app .js `);
- uses a reserved Windows name (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9`), case-insensitive, checked on the part before the first dot (`con.css`, `LPT1.js`).

Nested relative paths such as `css/style.css` are allowed.
| content | str | yes | Sinem | İrem, Zeynep, Ceren |

## test_cases: `TestCases`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| cases[].id | str | yes | İrem | runner |
| cases[].criterion_id | str | yes | İrem | runner |
| cases[].description | str | yes | İrem | runner |
| cases[].steps | list[TestStep] | yes | İrem | runner |
| steps[].op | `reload` `click` `check` `uncheck` `fill` `press` `assert_checked` `assert_count` `assert_text` `assert_visible` `assert_hidden` | yes | İrem | runner |
| steps[].test_id | non-empty str | every op except `reload` | İrem | runner |
| steps[].value | str | `fill` | İrem | runner |
| steps[].key | str | `press` | İrem | runner |
| steps[].checked | bool | `assert_checked` | İrem | runner |
| steps[].equals | int (not bool) for `assert_count`; str for `assert_text` | `assert_count`, `assert_text` | İrem | runner |

These rules match `_validate_step` / `ALLOWED_OPS` in `agents/qa.py`. Types are strict: values are not converted (for example, `"1"` is not accepted as `1`). `TestStep` allows extra fields.

## test_report: `TestReport`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| passed | bool | yes | İrem | revision, Ceren |
| cases[] | CaseResult: `id`, `criterion_id`, `description`, `status` (`passed`/`failed`), `message` (default `""`) | yes | İrem | revision, Sinem |
| errors[].case_id | str | yes | İrem | Sinem |
| errors[].message | str | yes | İrem | Sinem |
| errors[].criterion_id / file / location / type | str \| null | no | İrem | Sinem |

## review_report: `ReviewReport`

| Field | Type | Required | Producer | Consumer |
|---|---|---|---|---|
| approved | bool | yes | Zeynep | revision, Ceren |
| issues[].id | str | yes | Zeynep | Sinem |
| issues[].severity | `low` `medium` `high` `critical` | yes | Zeynep | revision, Sinem |
| issues[].category | str | yes | Zeynep | Sinem |
| issues[].file | str | yes | Zeynep | Sinem |
| issues[].paths | list[str] (default `[]`): files to change; 1 = single-file, 2+ = cross-file, empty = general | no | Zeynep | Sinem |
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
