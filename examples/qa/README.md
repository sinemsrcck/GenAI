# QA test_report examples

`todo/test_report_before.json` and `todo/test_report_after.json` are real outputs: QAAgent's
cases come from a mock LLM (`tests/fixtures/qa/test_cases.json`), but each `test_report` itself was
produced by actually running `TestRunner` (Playwright, headless Chromium) against
`examples/developer/todo/before/` and `.../after/` — the same to-do app Sinem's
`examples/developer/todo/revision_log.json` documents. Not hand-written.

`before` fails TC-2, TC-4 and TC-5 (the same three bugs `revision_log.json` fixes); `after`
passes all five cases. See `docs/irem/report_qa.md` for the write-up.
