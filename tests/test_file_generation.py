"""Tests for the shared raw-code generation module. No real LLM is called."""

import contextlib
import unittest
from unittest import mock

from agents import file_generation as fg
from agents.file_generation import (
    FileGenerationError,
    FileOutputError,
    Finding,
    build_context,
    file_interface,
    generate_file,
    generation_order,
    id_lookup_findings,
    link_findings,
    output_instructions,
    parse_file_output,
    test_id_findings,
    test_id_status,
    unstyled_elements,
    unused_file_findings,
)
from core.llm import LLMIncompleteResponseError, LLMRequestError, LLMTruncatedResponseError
from tests.file_llm import file_answer, requested_path

JS = 'const label = `Mark "${task.text}" as done`;\nconst re = /\\d+\\n/;\n// 100% {{X}} <<<'


def f(path, content=""):
    return {"path": path, "content": content}


class TestParseFileOutput(unittest.TestCase):
    def rejected(self, raw, part, path="app.js", **kwargs):
        with self.assertRaises(FileOutputError) as ctx:
            parse_file_output(raw, path, **kwargs)
        self.assertIn(part, str(ctx.exception))
        return ctx.exception

    def test_raw_code_needs_no_escaping(self):
        self.assertEqual(parse_file_output(file_answer("app.js", JS), "app.js"), JS)

    def test_outer_whitespace_crlf_and_unicode(self):
        raw = "\n  <<<FILE a/app.js>>>\r\nlet s = 'Görev ✓';\r\nrun();\r\n<<<END FILE a/app.js>>>\n\n"
        self.assertEqual(parse_file_output(raw, "a/app.js"), "let s = 'Görev ✓';\r\nrun();")

    def test_content_is_returned_unchanged(self):
        for content in ("x\n", "\n\nx", "  x  ", "x\n\n\n"):
            with self.subTest(content=content):
                self.assertEqual(parse_file_output(file_answer("app.js", content), "app.js"), content)

    def test_cut_off_answer(self):
        whole = file_answer("app.js", JS)
        for cut in (len(whole) - 1, len(whole) - 12, 40):
            with self.subTest(cut=cut):
                self.assertTrue(self.rejected(whole[:cut], "cut off").truncated)

    def test_other_problems_are_not_truncation(self):
        good = file_answer("app.js", "run();")
        for raw, part in (("", "empty"), (None, "must be a string"), ("run();", "must start with"),
                          ("Here is the file:\n" + good, "must start with"), (good + "\nDone!", "text after"),
                          ("```js\n" + good + "\n```", "must start with"),
                          (file_answer("style.css", "a{}"), "Wrong file"),
                          ("<<<FILE app.js>>>\nx\n<<<END FILE b.js>>>", "Wrong file"),
                          (file_answer("app.js", "  \n"), "content is empty"),
                          (file_answer("app.js", "```js\nrun();\n```"), "code fence"),
                          (file_answer("app.js", "let s = '\ud800';"), "not valid UTF-8")):
            with self.subTest(raw=str(raw)[:30]):
                self.assertFalse(self.rejected(raw, part).truncated)

    def test_second_file_in_the_answer(self):
        self.rejected(file_answer("app.js", "run();\n<<<END FILE app.js>>>\n<<<FILE b.js>>>\nx"), "more marker lines")

    def test_json_instead_of_code(self):
        self.rejected('{"files": []}', "JSON mode")
        self.rejected(file_answer("app.js", '{"content": "run();"}'), "JSON object")
        self.assertEqual(parse_file_output(file_answer("data.json", '{"a": 1}'), "data.json"), '{"a": 1}')
        self.assertEqual(parse_file_output(file_answer("app.js", "{ let a = 1; }"), "app.js"), "{ let a = 1; }")

    def test_no_change_only_when_allowed(self):
        raw = "<<<NO CHANGE app.js>>>"
        self.assertIsNone(parse_file_output(raw, "app.js", allow_no_change=True))
        self.rejected(raw, "must start with")
        self.rejected("<<<NO CHANGE b.js>>>", "must start with", allow_no_change=True)

    def test_instructions_match_the_parser(self):
        text = output_instructions("app.js")
        self.assertEqual(requested_path(text), "app.js")
        self.assertIn("<<<END FILE app.js>>>", text)
        self.assertNotIn("NO CHANGE", text)
        self.assertIn("<<<NO CHANGE app.js>>>", output_instructions("app.js", allow_no_change=True))


class TestGenerateFile(unittest.TestCase):
    NO_CHANGE_NOW = ("If you answer NO CHANGE now, your previous version is kept, unless it still has a required problem "
                     "(such as a removed data-testid); then it is rejected.")
    GOOD = file_answer("app.js", "good();")

    def run_with(self, *answers, **kwargs):
        self.llm = mock.Mock(side_effect=list(answers))
        return generate_file(self.llm, "PROMPT", "app.js", **kwargs)

    def prompt(self, call):
        return self.llm.call_args_list[call].args[0]

    def test_valid_answer_needs_one_call(self):
        self.assertEqual(self.run_with(self.GOOD), "good();")
        self.llm.assert_called_once_with("PROMPT")

    def test_invalid_then_valid(self):
        self.assertEqual(self.run_with("sorry", self.GOOD), "good();")
        self.assertTrue(self.prompt(1).startswith("PROMPT"))
        self.assertIn("YOUR PREVIOUS RESPONSE WAS REJECTED:\n- The answer must start with", self.prompt(1))
        self.assertNotIn("clearly shorter", self.prompt(1))

    def test_cut_off_retry_asks_for_shorter_code(self):
        self.run_with(self.GOOD[:-5], self.GOOD)
        self.assertIn("cut off", self.prompt(1))
        self.assertIn("clearly shorter", self.prompt(1))
        self.assertIn("Keep every feature, data-testid and safety rule, and keep fixed data complete: "
                      "every item and value, in the same order.", self.prompt(1))

    def test_token_limit_uses_the_same_single_retry(self):
        cut = LLMTruncatedResponseError("LLM output was cut off at the token limit.")
        self.assertEqual(self.run_with(cut, self.GOOD), "good();")
        self.assertIn("clearly shorter", self.prompt(1))
        for second in (LLMTruncatedResponseError("again"), self.GOOD[:-5], "bad"):
            with self.subTest(second=second), self.assertRaises(FileGenerationError) as ctx:
                self.run_with(cut, second, self.GOOD)
            self.assertEqual(self.llm.call_count, 2)
            self.assertIn("first attempt: The answer was cut off: LLM output", str(ctx.exception))
        with self.assertRaises(FileGenerationError) as ctx:
            self.run_with("bad", cut, self.GOOD)
        self.assertEqual(self.llm.call_count, 2)
        self.assertIs(ctx.exception.__cause__, cut)  # the orchestrator classifies by cause

    def test_token_limit_during_a_consistency_retry_keeps_the_usable_version(self):
        with self.assertLogs("agents.file_generation", "WARNING"):
            self.assertEqual(self.checked({"v1": [Finding("maybe")]}, "v1", LLMTruncatedResponseError("x")), "v1")

    def test_other_llm_errors_are_not_retried(self):
        for error in (LLMRequestError("HTTP 413"), LLMIncompleteResponseError("content filter")):
            with self.subTest(error=error), self.assertRaises(FileGenerationError) as ctx:
                self.run_with(error, self.GOOD)
            self.assertEqual(self.llm.call_count, 1)
            self.assertIs(ctx.exception.__cause__, error)

    def test_real_text_mode_is_active_and_restored(self):
        seen = []

        def llm(prompt):
            seen.append(fg.shared_llm._json_mode())
            return self.GOOD

        with mock.patch.dict("os.environ", {"LLM_JSON_MODE": "1"}):
            generate_file(llm, "PROMPT", "app.js")
            self.assertEqual((seen, fg.shared_llm._json_mode()), ([False], True))

    def test_two_invalid_answers(self):
        with self.assertRaises(FileGenerationError) as ctx:
            self.run_with("bad", self.GOOD[:-5], self.GOOD)
        self.assertEqual(self.llm.call_count, 2)
        for part in ("app.js: output was still invalid after one retry", "cut off", "first attempt: The answer must"):
            self.assertIn(part, str(ctx.exception))

    def test_failed_call_is_not_retried(self):
        with self.assertRaises(FileGenerationError) as ctx:
            self.run_with(ConnectionError("quota"), self.GOOD)
        self.assertEqual(self.llm.call_count, 1)
        self.assertEqual(str(ctx.exception), "LLM call failed: quota")
        self.assertIsInstance(ctx.exception.__cause__, ConnectionError)

    def test_failed_call_during_retry_keeps_both_errors(self):
        with self.assertRaises(FileGenerationError) as ctx:
            self.run_with("bad", TimeoutError("slow"))
        self.assertIn("LLM call failed: slow (during the retry; first attempt: The answer must", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TimeoutError)

    # check() findings

    def checked(self, findings, *answers):
        """findings: {content: [Finding, ...]}"""
        return self.run_with(*[a if isinstance(a, Exception) else file_answer("app.js", a) for a in answers],
                             check=lambda content: findings.get(content, []))

    def test_finding_is_fixed_by_the_retry(self):
        self.assertEqual(self.checked({"v1": [Finding("no id x")]}, "v1", "v2"), "v2")
        self.assertIn("- no id x", self.prompt(1))
        self.assertIn("YOUR PREVIOUS VERSION OF app.js:\nv1", self.prompt(1))

    def test_required_finding_left_is_an_error(self):
        must = [Finding("test id missing", required=True)]
        with self.assertRaises(FileGenerationError) as ctx:
            self.checked({"v1": must, "v2": must}, "v1", "v2")
        self.assertIn("test id missing", str(ctx.exception))
        self.assertEqual(self.llm.call_count, 2)

    def test_optional_finding_left_is_logged_and_accepted(self):
        maybe, two = [Finding("maybe")], [Finding("maybe"), Finding("other")]
        for findings, expected in (({"v1": maybe, "v2": maybe}, "v2"), ({"v1": maybe, "v2": two}, "v1"),
                                   ({"v1": maybe, "v2": [Finding("must", required=True)]}, "v1")):
            with self.subTest(findings=findings), self.assertLogs("agents.file_generation", "WARNING") as logs:
                self.assertEqual(self.checked(findings, "v1", "v2"), expected)
            self.assertIn("maybe", logs.output[0])

    def test_usable_first_version_survives_a_failed_retry(self):
        maybe = {"v1": [Finding("maybe")]}
        with self.assertLogs("agents.file_generation", "WARNING"):
            self.assertEqual(self.checked(maybe, "v1", TimeoutError("slow")), "v1")
        with self.assertLogs("agents.file_generation", "WARNING"):
            self.llm = mock.Mock(side_effect=[file_answer("app.js", "v1"), "garbage"])
            self.assertEqual(generate_file(self.llm, "P", "app.js", check=lambda c: maybe.get(c, [])), "v1")

    def test_no_change(self):
        self.assertIsNone(self.run_with("<<<NO CHANGE app.js>>>", allow_no_change=True))

    def no_change_retry(self, first, findings=()):
        return self.run_with(first, "<<<NO CHANGE app.js>>>", allow_no_change=True, check=lambda content: findings)

    def test_no_change_in_the_retry_keeps_a_usable_first_version(self):
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            self.assertEqual(self.no_change_retry(self.GOOD, [Finding("maybe")]), "good();")
        self.assertIn("accepted with 1 unconfirmed finding(s): maybe", logs.output[0])
        self.assertEqual(self.llm.call_count, 2)
        self.assertNotIn(self.NO_CHANGE_NOW, self.prompt(0))
        self.assertIn(self.NO_CHANGE_NOW, self.prompt(1))

    def test_no_change_in_the_retry_never_accepts_a_required_finding(self):
        findings = [Finding("maybe"), Finding("test id lost", required=True)]
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            self.assertIsNone(self.no_change_retry(self.GOOD, findings))
        self.assertIn("rejected version is dropped", logs.output[0])
        self.assertIn("test id lost", logs.output[0])
        self.assertEqual(self.llm.call_count, 2)
        self.assertIn(self.NO_CHANGE_NOW, self.prompt(1))

    def test_no_change_after_an_unreadable_answer_is_a_normal_answer(self):
        for first in ("garbage", self.GOOD[:-5], LLMTruncatedResponseError("limit")):
            with self.subTest(first=first), self.assertNoLogs("agents.file_generation", "WARNING"):
                self.assertIsNone(self.no_change_retry(first))
            self.assertEqual(self.llm.call_count, 2)
            self.assertNotIn("If you answer NO CHANGE now", self.prompt(1))  # there is no version to keep

    def test_no_change_in_the_retry_is_invalid_where_it_is_not_allowed(self):
        with self.assertRaises(FileGenerationError) as ctx:
            self.run_with(self.GOOD, "<<<NO CHANGE app.js>>>", check=lambda c: [Finding("test id lost", required=True)])
        self.assertIn("test id lost", str(ctx.exception))
        self.assertNotIn("NO CHANGE", self.prompt(1))

    def test_long_problem_list_is_shortened(self):
        self.checked({"v1": [Finding("x" * 9000)]}, "v1", "v2")
        self.assertLess(len(self.prompt(1)), 2500)

    def test_text_mode_is_used_for_every_call_when_core_llm_has_it(self):
        active, seen = [], []

        @contextlib.contextmanager
        def text_mode():
            active.append(1)
            try:
                yield
            finally:
                active.pop()

        answers = iter(["bad", self.GOOD])

        def llm(prompt):
            seen.append(len(active))
            return next(answers)

        with mock.patch.object(fg.shared_llm, "text_mode", text_mode):
            generate_file(llm, "PROMPT", "app.js")
        self.assertEqual((seen, active), ([1, 1], []))


class TestInterfaceAndTestIds(unittest.TestCase):
    def status(self, js="", html=""):
        return test_id_status([f("index.html", html), f("app.js", js)], ["add-btn"])["add-btn"]

    def test_html(self):
        found = file_interface("index.html", """<link rel="stylesheet" href="style.css">
            <!-- <p id="old" data-testid="old"> --><main id=app class="page wide"><b data-testid='x-y'></b></main>
            <script>document.getElementById("app").className = "ready";</script><script src="app.js"></script>""")
        self.assertEqual((found.ids, found.classes, found.test_ids), ({"app"}, {"page", "wide", "ready"}, {"x-y"}))
        self.assertEqual((found.scripts, found.stylesheets, found.id_lookups), (["app.js"], ["style.css"], {"app"}))

    def test_js_and_css(self):
        found = file_interface("app.js", "function save(a, b) {}\nel.id = 'row';\nel.classList.add('open', 'on');\n"
                                         "document.querySelector('#list');")
        self.assertEqual((found.ids, found.classes, found.id_lookups), ({"row"}, {"open", "on"}, {"list"}))
        self.assertEqual(found.functions, ["save(a, b)"])
        css = file_interface("style.css", "/* .no */ .card:hover, a.b { margin: .5rem } @media (x) { .wide { top: 0 } }")
        self.assertEqual(css.classes, {"card", "b", "wide"})

    def test_present(self):
        for js in ("b.setAttribute('data-testid', 'add-btn')", 'b.dataset.testid = "add-btn";',
                   "x = { 'data-testid': 'add-btn' }", "b['data-testid'] = `add-btn`",
                   "t = '<b data-testid=\"add-btn\">'", 't = "<b data-testid=\\"add-btn\\">"'):
            with self.subTest(js=js):
                self.assertEqual(self.status(js), "present")
        self.assertEqual(self.status(html="<b data-testid=add-btn>"), "present")

    def test_uncertain_is_not_an_error(self):
        for js in ("const b = make('button', 'add-btn');", "const IDS = { add: 'add-btn' };",
                   "b.setAttribute('data-testid', `${name}-btn`);", "b.dataset.testid = name + '-btn';"):
            with self.subTest(js=js):
                self.assertEqual(self.status(js), "uncertain")
                self.assertEqual(test_id_findings([f("app.js", js)], ["add-btn"]), [])

    def test_missing_is_a_required_finding(self):
        for js in ("", "document.getElementById('add-btn').focus();", "b.className = 'add-btn';",
                   "b.classList.add('add-btn');", "document.querySelector('.add-btn');"):
            with self.subTest(js=js):
                self.assertEqual(self.status(js, '<button id="add-btn" class="add-btn">'), "missing")
        (finding,) = test_id_findings([f("app.js")], ["add-btn"])
        self.assertTrue(finding.required)
        self.assertIn('data-testid="add-btn"', finding.message)


class TestLinksAndLookups(unittest.TestCase):
    def test_links(self):
        html = ('<link rel="stylesheet" href="../css/style.css?v=1"><link rel="icon" href="data:,">'
                '<script src="./page.js"></script><a href="other.html">x</a>')
        planned = ["pages/a.html", "css\\style.css", "pages/page.js"]
        self.assertEqual(link_findings("pages/a.html", html, planned), [])
        self.assertEqual(unused_file_findings([f("pages/a.html", html)], planned), [])
        for bad in ("https://cdn.example/x.js", "//cdn.example/x.js", "missing.js", "../../x.js"):
            with self.subTest(bad=bad):
                (finding,) = link_findings("pages/a.html", f'<script src="{bad}"></script>', planned)
                self.assertFalse(finding.required)

    def test_unused_files(self):
        planned = ["index.html", "style.css", "app.js", "data.json"]
        messages = [x.message for x in unused_file_findings([f("index.html", "<p>")], planned)]
        self.assertEqual(len(messages), 2)
        module = f("index.html", '<link rel="stylesheet" href="style.css"><script type="module" src="app.js"></script>')
        self.assertEqual(unused_file_findings([module], planned + ["util.js"]), [])  # may be imported

    def test_id_lookups(self):
        js = "document.getElementById('list'); document.getElementById('nope'); document.querySelector('#made');" \
             "document.querySelector('#a .b'); x.id = 'made';"
        (finding,) = id_lookup_findings("app.js", js, [f("index.html", '<ul id="list">')])
        self.assertIn("'nope'", finding.message)
        self.assertFalse(finding.required)


class TestOrderAndContext(unittest.TestCase):
    def test_order(self):
        plan = [f("style.css"), f("app.js"), f("about.html"), f("data.json"), f("index.html")]
        self.assertEqual(generation_order(plan), ["index.html", "about.html", "app.js", "data.json", "style.css"])

    def test_depends_on_orders_files_of_one_kind(self):
        plan = [dict(f("app.js"), depends_on=["./store.js", "index.html"]), f("store.js"),
                dict(f("index.html"), depends_on=["app.js", "unknown.js", 3]), f("style.css")]
        self.assertEqual(generation_order(plan), ["index.html", "store.js", "app.js", "style.css"])
        self.assertEqual(fg.dependencies(plan)["index.html"], ["app.js"])

    def test_cycle_and_bad_values_do_not_block(self):
        plan = [dict(f("a.js"), depends_on=["b.js", "a.js"]), dict(f("b.js"), depends_on=["a.js"]),
                dict(f("c.js"), depends_on="a.js")]
        self.assertEqual(generation_order(plan), ["c.js", "a.js", "b.js"])

    def test_context_by_kind(self):
        files = [f("index.html", '<main id="app" class="page"></main><script src="app.js"></script>'),
                 f("about.html", '<p id="about">text of about</p>'), f("app.js", "function go() { secret(); }")]
        js = build_context("app.js", files)
        self.assertIn("=== index.html ===", js)
        self.assertNotIn("=== app.js", js)
        css = build_context("style.css", files)
        self.assertIn("=== app.js (names only) ===\nfunctions: go()", css)
        self.assertNotIn("secret", css)
        self.assertEqual(build_context("index.html", []), "(none yet)")

    BASE_CSS = """/* .old { --gone: 1px } */ @import "x";
        :root { --main: #123456; --radius: 8px; color-scheme: dark; }
        @media (prefers-color-scheme: light) { :root { --main: #654321; } }
        body { font-family: Verdana, sans-serif; color: var(--main); }
        @keyframes pop { from { opacity: 0; } }
        .card { border-radius: var(--radius); padding: 13px; } .row { border-radius: var(--radius) }
        .pill { border-radius: 99px; box-shadow: 0 1px 2px #0003; }"""

    def test_later_stylesheet_sees_the_design_of_the_first(self):
        text = build_context("admin.css", [f("base.css", self.BASE_CSS)])
        for part in ("=== base.css (names and design) ===\nclasses: card, pill, row",
                     ":root { --main: #123456; --radius: 8px; color-scheme: dark; }",
                     "@media (prefers-color-scheme: light) { :root { --main: #654321; } }",
                     "body { font-family: Verdana, sans-serif; color: var(--main); }",
                     "most used border-radius: var(--radius) | 99px", "most used box-shadow: 0 1px 2px #0003",
                     "Continue this design", "loads your file without base.css"):
            self.assertIn(part, text)
        for part in ("--gone", "opacity", "padding: 13px", "@import"):  # no component rules, no comments
            self.assertNotIn(part, text)

    def test_stylesheet_gets_the_interface_of_a_script_not_its_code(self):
        js = """function row(task) {
  const li = document.createElement('li');
  li.className = 'task wide';
  li.classList.add("new");
  const button = document.createElement("button");
  button.setAttribute('class', 'btn ghost');
  button.setAttribute('aria-pressed', 'true'); button.setAttribute('data-testid', 'x');
  li.classList.toggle('done', task.done); panel.hidden = !open; bar.style.width = secret() + '%';
  box.innerHTML = `<span class="tag ${task.kind}">x</span>`;
}
function other() { const li = document.createElement('li'); document.querySelectorAll('.task .btn'); }"""
        for depends_on in ([], ["app.js"]):
            text = build_context("style.css", [f("app.js", js)], depends_on=depends_on)
            for part in ("elements it creates: li.task.wide.new, button.btn.ghost, li, span.tag",
                         "classes it switches: done, new", "attributes it sets: aria-pressed, hidden",
                         "selectors it uses: .task .btn", "inline styles it sets: width"):
                self.assertIn(part, text)
            self.assertNotIn("secret", text)
        self.assertIn("secret", build_context("b.js", [f("app.js", js)], depends_on=["app.js"]))
        self.assertNotIn("elements it creates", build_context("index.html", [f("app.js", js)]))

    def test_design_is_only_sent_to_stylesheets(self):
        for path in ("index.html", "app.js"):
            self.assertEqual(build_context(path, [f("base.css", self.BASE_CSS)]),
                             "=== base.css (names only) ===\nclasses: card, pill, row")
        self.assertEqual(build_context("a.css", [f("b.css", ".x { margin: 0 }")]), "=== b.css (names only) ===\nclasses: x")
        full = build_context("admin.css", [f("base.css", self.BASE_CSS)], depends_on=["base.css"])
        self.assertIn(f"=== base.css ===\n{self.BASE_CSS}\n", full)

    def test_design_of_a_large_stylesheet_stays_small(self):
        css = self.BASE_CSS + "".join(f".c{i} {{ margin: {i}px; padding: {i}px; }}\n" for i in range(900)) \
            + "".join(f"h1:nth-child({i}) {{ margin: {i}px }}\n" for i in range(900)) + "} } broken {"
        design = fg._design_summary("base.css", css)
        self.assertLess(len(design), 5000)
        self.assertIn("--main: #123456", design)

    def test_context_limit_keeps_the_most_important_files(self):
        files = [f("index.html", '<p id="one">' + "a" * 500), f("page.html", '<script src="page.js"></script>' + "b" * 500),
                 f("util.js", "function util() {}" + "c" * 500), f("store.js", "function store() {}" + "d" * 500)]
        text = build_context("page.js", files, depends_on=["store.js"], max_chars=1200)
        self.assertIn("=== page.html ===", text)
        self.assertIn("=== store.js ===", text)
        self.assertIn("=== index.html (names only) ===\nelement ids: one", text)
        self.assertIn("=== util.js (names only) ===\nfunctions: util()", text)


class TestOpenPointsOfTheOldFile(unittest.TestCase):
    """generate_file(check_no_change=...): a first NO CHANGE is questioned once."""
    NO_CHANGE = "<<<NO CHANGE app.css>>>"
    OPEN = [Finding("no rule for .card", minor=True)]

    def run_with(self, *answers, check=None, open_points=None):
        self.llm = mock.Mock(side_effect=list(answers))
        return generate_file(self.llm, "PROMPT", "app.css", allow_no_change=True, check=check,
                             check_no_change=lambda: self.OPEN if open_points is None else open_points)

    def kept(self, *answers, **kwargs):
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            self.assertIsNone(self.run_with(*answers, **kwargs))
        self.assertIn("existing file kept with 1 unconfirmed finding(s): no rule for .card", logs.output[-1])
        self.assertEqual(self.llm.call_count, 2)

    def test_second_no_change_keeps_the_old_file_with_a_warning(self):
        self.kept(self.NO_CHANGE, self.NO_CHANGE)
        retry = self.llm.call_args_list[1].args[0]
        self.assertIn("YOU ANSWERED NO CHANGE, BUT THESE POINTS ARE STILL OPEN:\n- no rule for .card", retry)
        self.assertIn("answer NO CHANGE again", retry)
        self.assertNotIn("your previous version is kept", retry)  # there is no version of this run to keep

    def test_old_file_survives_every_bad_retry(self):
        must = lambda content: [Finding("broken", required=True)]  # noqa: E731
        worse = lambda content: [Finding("removed styles")]  # noqa: E731
        for answer, check in ((TimeoutError("slow"), None), ("garbage", None), (LLMTruncatedResponseError("limit"), None),
                              (file_answer("app.css", "x"), must), (file_answer("app.css", "x"), worse)):
            with self.subTest(answer=answer, check=check):
                self.kept(self.NO_CHANGE, answer, check=check)

    def test_fixed_by_the_retry(self):
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            self.assertEqual(self.run_with(self.NO_CHANGE, file_answer("app.css", ".card{}")), ".card{}")

    def test_no_open_points_cost_nothing(self):
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            self.assertIsNone(self.run_with(self.NO_CHANGE, open_points=[]))
        self.assertEqual(self.llm.call_count, 1)

    def test_retry_budget_is_shared_with_an_unreadable_answer(self):
        self.kept("garbage", self.NO_CHANGE)

    def test_new_version_is_still_kept_by_no_change_in_the_retry(self):
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            result = self.run_with(file_answer("app.css", "new"), self.NO_CHANGE, check=lambda content: self.OPEN)
        self.assertEqual(result, "new")
        self.assertIn("accepted with 1 unconfirmed", logs.output[0])
        self.assertIn("your previous version is kept", self.llm.call_args_list[1].args[0])

    def test_minor_findings_never_win_over_lost_code(self):
        findings = {"v1": self.OPEN * 3, "v2": [Finding("removed styles")]}
        with self.assertLogs("agents.file_generation", "WARNING"):
            self.assertEqual(self.run_with(*(file_answer("app.css", v) for v in findings), check=findings.get), "v1")


class TestUnstyledElements(unittest.TestCase):
    ROW = "const row = document.createElement('div');\nrow.className = 'row';\nlist.append(row);\n"

    def found(self, js, css=""):
        return unstyled_elements([js], css)

    def test_elements_and_states(self):
        self.assertEqual(self.found(self.ROW), ["div.row"])
        self.assertEqual(self.found(self.ROW, ".row { padding: 1rem }"), [])
        self.assertEqual(self.found(self.ROW + "row.classList.toggle('open', isOpen);", ".row { gap: 1px }"), [".open"])
        self.assertEqual(self.found("list.innerHTML = `<button class=\"pick\">x</button>`;"), ["button.pick"])
        self.assertEqual(self.found("const b = document.createElement('button');\nb.className = `pick ${on ? 'chosen' : ''}`;"),
                         ["button.pick.chosen"])

    def test_classes_without_a_visible_job_are_no_candidates(self):
        cases = {
            "utility next to a styled class": ("row.className = 'card mt-2';", ".card { padding: 1px }"),
            "js- prefix": ("row.className = 'js-row'; row.classList.add('js-ready');", ""),
            "hook that the script looks up": ("row.className = 'row';\nroot.querySelectorAll('.row');", ""),
            "state that the script reads back": ("row.classList.add('loaded');\nif (row.classList.contains('loaded')) go();", ""),
            "built class name": ("row.className = `badge-${kind}`;", ""),
            "styled variant of a built name": ("row.className = 'badge-' + kind;", ".badge-high { color: red }"),
            "no class": ("row.textContent = 'x';", ""),
            "only removed": ("row.classList.remove('loading');", ""),
            "styled by its id": ("row.id = 'toast'; row.className = 'toast-box';", "#toast { padding: 1px }"),
        }
        for name, (js, css) in cases.items():
            with self.subTest(name):
                self.assertEqual(self.found("const row = document.createElement('div');\n" + js, css), [])

    def test_semantic_parts_of_a_group_are_no_candidates(self):
        js = self.ROW + ("const info = document.createElement('div');\ninfo.className = 'row-info';\nrow.append(info);\n"
                         "const date = document.createElement('span');\ndate.className = 'row-date';\ninfo.append(date);\n")
        self.assertEqual(self.found(js, ".row { padding: 1px }"), [])
        self.assertEqual(self.found(js), ["div.row"])  # the group is reported once
        markup = "box.innerHTML = `<div class=\"card\"><div class=\"card-body\"><p class=\"lead\">x</p></div></div>`;"
        self.assertEqual(self.found(markup), ["div.card"])

    def test_control_counts_even_if_it_is_looked_up_or_nested(self):
        js = self.ROW + ("const del = document.createElement('button');\ndel.className = 'del';\nrow.append(del);\n"
                         "list.querySelector('.del').focus();")
        self.assertEqual(self.found(js, ".row { padding: 1px }"), ["button.del"])

    def test_styled_by_its_tag(self):
        js = "const b = document.createElement('button');\nb.className = 'pick';"
        for css in ("button { padding: 1rem }", "input, button { background: red }", ".box > button { border: 1px solid }",
                    ":where(button, a) { padding: 1px }", "button:not(.plain) { border: 1px solid }",
                    "@supports (gap: 1px) { button { padding: 1px } }"):
            with self.subTest(css):
                self.assertEqual(self.found(js, css), [])

    def test_tag_rules_that_are_no_base_style(self):
        js = "const b = document.createElement('button');\nb.className = 'pick';"
        for css in ("button:focus-visible { outline: 3px solid; padding: 1px }", "button:hover { background: red }",
                    "button::before { padding: 1px }", "button { font: inherit; border: none; padding: 0 }",
                    "@media (max-width: 600px) { button { padding: 1rem } }", "button.other { padding: 1rem }",
                    "button .icon { padding: 1rem }", "* { padding: 1px }"):
            with self.subTest(css):
                self.assertEqual(self.found(js, css), ["button.pick"])

    def test_rule_must_fit_the_element(self):
        js = "const row = document.createElement('div');\nrow.className = `entry ${ok ? 'good' : 'bad'}`;"
        missing = ["div.entry.good.bad"]
        cases = {  # css -> the rule styles the element
            ".total.good { color: green }\n.total.bad { color: red }": False,  # same state names on another component
            ".entry.good { color: green }": True,
            ".good.entry { color: green }": True,
            ".good { color: green }": True,
            ".entry.open { color: green }": False,
            "div.entry { padding: 1px }": True,
            "li.entry { padding: 1px }": False,
            ".list .entry { padding: 1px }": True,
            ".list > .entry.bad { padding: 1px }": True,
            ".total.good > .entry { padding: 1px }": True,
            ".entry .title { padding: 1px }": False,  # these style what is inside or next to it
            ".entry > p { padding: 1px }": False,
            ".entry + .line { padding: 1px }": False,
            ".total.good, .entry { padding: 1px }": True,
            ".total.good, .line .bad.x { padding: 1px }": False,
            ".entry:not(.total) { padding: 1px }": True,
            ".total:not(.entry) { padding: 1px }": False,
            ".entry:nth-child(2n + 1) { padding: 1px }": True,
            ":is(.card, .entry):not(:is(.a, .b)) { padding: 1px }": True,
            ":where(.card, .total).good { padding: 1px }": False,
            ".entry:hover { padding: 1px }": True,
            ".total.good:hover { padding: 1px }": False,
            ".entry[data-kind='a, b c'] { padding: 1px }": True,
            "#other.entry { padding: 1px }": False,
            ".total { gap: 1px; &.good { color: green } }": False,
            ".entry { &.good { color: green } }": True,
            "@media (min-width: 1px) { .list { .entry { gap: 1px } } }": True,
        }
        for css, styled in cases.items():
            with self.subTest(css):
                self.assertEqual(self.found(js, css), [] if styled else missing)

    def test_rule_must_fit_a_built_class_name(self):
        js = "const row = document.createElement('div');\nrow.className = `badge level-${n}`;"
        self.assertEqual(self.found(js, ".badge.level-1 { color: red }"), [])
        self.assertEqual(self.found(js, ".chip.level-1 { color: red }"), ["div.badge"])

    def test_compared_values_are_no_classes(self):
        js = ("el.classList.toggle('hidden', view !== 'quiz');\nel.classList.toggle('active', 'home' === view);\n"
              "el.classList.add(kind === 'x' ? 'good' : 'bad');\nel.classList.replace('old', 'new');")
        self.assertEqual(file_interface("a.js", js).classes, {"hidden", "active", "good", "bad", "old", "new"})
        self.assertIn("classes it switches: active, bad, good, hidden, new, old", fg._style_interface(js))
        row = "const row = document.createElement('div');\nrow.className = mode === 'grid' ? 'tile' : 'line';"
        self.assertEqual(self.found(row), ["div.tile.line"])


if __name__ == "__main__":
    unittest.main()
