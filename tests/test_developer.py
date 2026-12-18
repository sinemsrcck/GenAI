"""Tests for the Developer Agent: one raw file per LLM call. No real LLM is called."""

import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents.build_plan import check_file, make_plan
from agents.developer import (
    DeveloperAgent,
    DeveloperAgentError,
    build_prompt,
    load_prompt_template,
)
from core.schemas import validate_output
from tests.file_llm import FileLLM, file_answer

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "developer"


@contextlib.contextmanager
def block_disk_writes():
    """Fail on Path.write_text/write_bytes and on any open() in a write mode; reading still works."""
    real_open = io.open

    def guarded_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in "wax+"):
            raise AssertionError(f"File opened for writing: {file!r} (mode {mode!r})")
        return real_open(file, mode, *args, **kwargs)

    def fail_write(*args, **kwargs):
        raise AssertionError("Disk write attempted")

    with mock.patch("io.open", guarded_open), mock.patch("builtins.open", guarded_open), \
            mock.patch("pathlib.Path.write_text", fail_write), \
            mock.patch("pathlib.Path.write_bytes", fail_write):
        yield


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


HTML = """<!DOCTYPE html>
<html lang="en"><head><link rel="stylesheet" href="style.css"></head><body class="page">
<form id="todo-form"><input id="todo-input" data-testid="todo-input" aria-label="Task">
<button data-testid="add-btn">Add "now"</button></form>
<ul id="todo-list" data-testid="todo-list"></ul><script src="app.js"></script></body></html>"""
CSS = ".page { margin: 0; }\n.row { display: flex; }\n.done::after { content: \"\\2713\"; }"
JS = """const list = document.getElementById('todo-list');
function addRow(text) {
  const row = document.createElement('li');
  row.className = 'row';
  row.setAttribute('data-testid', 'todo-item');
  for (const [tag, id] of [['input', 'todo-checkbox'], ['span', 'todo-text'], ['button', 'delete-btn']]) {
    const el = document.createElement(tag);
    el.setAttribute('data-testid', id);
    row.append(el);
  }
  list.append(row);
}"""
FILES = [{"path": "index.html", "content": HTML}, {"path": "style.css", "content": CSS}, {"path": "app.js", "content": JS}]


class DeveloperAgentTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")

    def run_agent(self, files=FILES, special=None, architecture=None):
        self.llm = FileLLM(files, special)
        return DeveloperAgent(self.llm).run(self.requirements, architecture or self.architecture)

    def assert_fails(self, message_part, **kwargs):
        with self.assertRaises(DeveloperAgentError) as ctx:
            self.run_agent(**kwargs)
        self.assertIn(message_part, str(ctx.exception))
        return ctx.exception


class TestSuccess(DeveloperAgentTestBase):
    def test_one_call_per_file_and_unchanged_output_contract(self):
        files = self.run_agent()
        self.assertEqual(files, FILES)  # planned order, raw content unchanged
        self.assertEqual(self.llm.requested, ["index.html", "app.js", "style.css"])
        self.assertEqual(validate_output("files", files), files)

    def test_does_not_write_to_disk_or_change_the_input(self):
        before = json.dumps([self.requirements, self.architecture])
        with block_disk_writes():
            self.run_agent()
        self.assertEqual(json.dumps([self.requirements, self.architecture]), before)

    def test_saved_example_app(self):
        folder = ROOT / "examples" / "developer" / "todo" / "after"
        files = [{"path": p, "content": (folder / p).read_text(encoding="utf-8")}
                 for p in ("index.html", "style.css", "app.js")]
        self.assertEqual(self.run_agent(files), files)
        self.assertEqual(len(self.llm.prompts), 3)  # no false alarm in the consistency checks

    def test_single_file_plan(self):
        content = HTML.replace('<link rel="stylesheet" href="style.css">', f"<style>{CSS}</style>") \
            .replace('<script src="app.js"></script>', f"<script>{JS}</script>")
        files = [{"path": "index.html", "content": content}]
        architecture = dict(self.architecture, files=[{"path": "index.html", "purpose": "Whole app."}])
        self.assertEqual(self.run_agent(files, architecture=architecture), files)
        (prompt,) = self.llm.prompts
        for part in ("put the CSS in a <style> element", "put the JavaScript in a <script> element",
                     "Data integrity:", "This is the last code file",
                     "Derive the look from this particular app", "always come first", "prefers-reduced-motion", "4.5:1"):
            self.assertIn(part, prompt)

    def test_several_pages_and_scripts_follow_depends_on(self):
        page = '<title>{0}</title><nav class="nav"><a href="{1}">x</a></nav><p id="{0}" data-testid="{0}-id"></p>' \
               '<link rel="stylesheet" href="css/style.css"><script src="js/store.js"></script><script src="js/{0}.js"></script>'
        files = [
            {"path": "css/style.css", "content": ".nav { gap: 1rem; }"},
            {"path": "js/index.js", "content": "document.getElementById('index').textContent = load();"},
            {"path": "js/store.js", "content": "function load() { return 1; }"},
            {"path": "js/books.js", "content": "document.getElementById('books').textContent = load();"},
            {"path": "books.html", "content": page.format("books", "index.html")},
            {"path": "index.html", "content": page.format("index", "books.html")},
        ]
        architecture = dict(self.architecture, test_ids={"a": "index-id", "b": "books-id"}, files=[
            dict({"path": f["path"], "purpose": "x"},
                 **({"depends_on": ["js/store.js"]} if f["path"] in ("js/index.js", "js/books.js") else {}))
            for f in files])
        self.assertEqual(self.run_agent(files, architecture=architecture), files)
        self.assertEqual(self.llm.requested,
                         ["index.html", "books.html", "js/store.js", "js/index.js", "js/books.js", "css/style.css"])
        self.assertIn("=== js/store.js ===\nfunction load()", self.llm.prompts[4])


class TestDiskWriteGuard(unittest.TestCase):
    """The guard used above must really catch each kind of write."""

    def setUp(self):
        self.target = Path(tempfile.gettempdir()) / "devcrew_guard_check.txt"

    def test_blocks_write_text(self):
        with block_disk_writes(), self.assertRaises(AssertionError):
            self.target.write_text("x")

    def test_blocks_write_bytes(self):
        with block_disk_writes(), self.assertRaises(AssertionError):
            self.target.write_bytes(b"x")

    def test_blocks_open_in_write_modes(self):
        for mode in ("w", "a", "x", "r+", "wb"):
            with self.subTest(mode=mode), block_disk_writes(), self.assertRaises(AssertionError):
                open(self.target, mode)
            with self.subTest(mode=mode, via="Path.open"), block_disk_writes(), self.assertRaises(AssertionError):
                self.target.open(mode)

    def test_allows_reading(self):
        with block_disk_writes():
            self.assertIn("{{REQUIREMENTS}}", load_prompt_template())
        self.assertFalse(self.target.exists())


class TestPrompt(DeveloperAgentTestBase):
    def setUp(self):
        super().setUp()
        self.run_agent()
        self.html, self.js, self.css = self.llm.prompts

    def test_every_prompt_has_the_task_data(self):
        for prompt in self.llm.prompts:
            self.assertTrue(prompt.startswith("You are the Developer Agent"))
            self.assertIn(self.requirements["description"], prompt)
            self.assertIn(self.architecture["design"]["storage_key"], prompt)
            for criterion in self.requirements["acceptance_criteria"]:
                self.assertIn(criterion["text"], prompt)
            self.assertIn("No JSON, no escaping", prompt)
            self.assertNotIn("{{", prompt)

    def test_later_files_see_the_earlier_ones(self):
        self.assertIn("(none yet)", self.html)
        self.assertIn(HTML, self.js)
        self.assertIn(HTML, self.css)
        self.assertNotIn(JS, self.css)
        self.assertIn("functions: addRow(text)", self.css)
        self.assertIn("Classes used so far: page, row.", self.css)

    def test_open_test_ids_are_listed_for_the_script(self):
        rule = self.js[self.js.index("Not set yet"):]
        for value in ("todo-item", "todo-text", "todo-checkbox", "delete-btn"):
            self.assertIn(f": {value}\n", rule)
        self.assertNotIn("task_input: todo-input", rule)

    def test_rules_are_sent_only_where_they_apply(self):
        for text, owner in (("Derive the look from this particular app", self.css), ("prefers-reduced-motion", self.css), ("Data integrity:", self.js),
                            ("never with innerHTML", self.js), ("<!DOCTYPE html>, the lang attribute", self.html)):
            for prompt in self.llm.prompts:
                with self.subTest(text=text):
                    self.assertEqual(text in prompt, prompt is owner)

    def test_general_rules_from_the_library_audit(self):
        for text in ("Reject an edit that contradicts existing records", "Never delete or orphan related records silently",
                     "show exactly the parts that belong to it", "one bad record break the page",
                     "Do not use alert(), confirm() or prompt()", "keep Tab inside it"):
            self.assertIn(text, self.js)
        for text in ("Apply every validation and business rule in REQUIREMENTS wherever that data enters the app",
                     "edit forms as well as add forms", "in the shared functions that save or change it",
                     "only when REQUIREMENTS or ARCHITECTURE say so; do not invent new requirements",
                     "Every acceptance criterion must still be met in full", "Trim text input before checking it"):
            self.assertIn(text, self.js)
        for prompt in (self.html, self.css):
            self.assertNotIn("Apply every validation and business rule", prompt)
        for text in ("no two blocks may touch by accident", "larger than its container on a 320px screen"):
            self.assertIn(text, self.css)
        self.assertIn("<select> for a choice from a list", self.html)
        rules = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "prompts").glob("developer*.txt")).lower()
        for word in ("library", "book", "borrow", "athenaeum"):  # general rules only
            self.assertNotIn(word, rules.replace("frameworks, libraries", ""))

    def test_fixed_data_rule_is_in_every_prompt(self):
        for prompt in self.llm.prompts:
            for text in ("Preserve explicitly specified fixed data in REQUIREMENTS",
                         "questions, answer options, names, numbers, formulas and required ordering",
                         "Do not reword, reorder, add or remove these items unless explicitly required",
                         "write any other content the app needs yourself"):
                self.assertIn(text, prompt)

    def test_state_and_persistence_rules_only_in_the_script_prompt(self):
        rules = ("Validate action preconditions against the current state before applying mutations",
                 "Prevent unintended duplicate submissions, repeated side effects and duplicate event handlers",
                 "while preserving intentionally repeatable actions",
                 "Ensure repeated rendering does not accumulate event listeners",
                 "Initialize sample data only when the storage key is absent",
                 "Preserve valid saved empty collections across reloads",
                 "without silently overwriting valid user data")
        for text in rules:
            self.assertIn(text, self.js)
            for prompt in (self.html, self.css):
                self.assertNotIn(text, prompt)
        # The earlier validation and persistence rules are still there.
        for text in ("Apply every validation and business rule in REQUIREMENTS", "load inside try/catch",
                     "one bad record break the page", "use the planned storage key once as a constant"):
            self.assertIn(text, self.js)

    def test_user_isolation_rule_only_in_the_script_prompt(self):
        for text in ("If the app has several users or accounts",
                     "records, history, statistics and unfinished actions to that user",
                     "show only those of the current user unless REQUIREMENTS say otherwise",
                     "On login, logout and user switch, clear the previous user's temporary state",
                     "never delete saved user records",
                     "Data that is meant to be shared stays shared",
                     "Apps without separate users need none of this"):
            self.assertIn(text, self.js)
            for prompt in (self.html, self.css):
                self.assertNotIn(text, prompt)

    def test_option_text_rule_only_where_elements_are_created(self):
        for text in ("When several controls share one data-testid and are told apart by their visible text",
                     "put the id on the element whose whole text is exactly that option's text",
                     "never the input, which has no text",
                     "Keep the native input, its label and its keyboard use",
                     "Show the option text exactly as REQUIREMENTS state it",
                     "such as the checkbox in a list row: its id stays on the input"):
            self.assertIn(text, self.html)
            self.assertIn(text, self.js)
            self.assertNotIn(text, self.css)
        # The earlier test id and label rules are still there.
        self.assertIn("Every form control needs a visible or visually hidden <label>", self.html)
        self.assertIn("put the text id on the element that contains only that text", self.html)
        self.assertIn("Put a text or number id on the element that contains only that text or number", self.js)

    def test_number_format_follows_the_criterion(self):
        for text in ("Show a number in the format that its acceptance criterion states",
                     "keep a stated percent sign, unit or ratio (80%, 2 of 5) inside that element",
                     "Add no label, unit or other text that the criterion does not state",
                     "are a label and stay outside",
                     "If no format is stated, show only the number, without a label or unit"):
            self.assertIn(text, self.html)
            self.assertIn(text, self.js)  # values that scripts create or update
            self.assertNotIn(text, self.css)
        self.assertNotIn("The same applies to a displayed number: only the number", self.html)  # contradicted "80%"

    def test_design_rules_kept(self):
        for text in (":focus-visible", "prefers-reduced-motion", "4.5:1", "at least 3:1", "Never show a state by color alone",
                     "320px", "No horizontal scrolling", "custom properties in :root", "Load no external resource"):
            self.assertIn(text, self.css)
        self.assertIn("not one template for every app", self.html)
        self.assertIn("from the app's real state", self.html)

    def test_design_is_chosen_for_the_app(self):
        for text in ("its subject, its purpose, who uses it", "instead of a generic template look",
                     "colors, theme, style, typography or layout always come first"):
            self.assertIn(text, self.css)
        self.assertIn("the colors are decided in the CSS", self.html)
        self.assertIn("Leave colors and other styling to the CSS", self.js)

    def test_prompts_prescribe_no_palette_or_font(self):
        for path in sorted((ROOT / "prompts").glob("developer*.txt")):
            rules = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotRegex(rules, r"#[0-9A-Fa-f]{3,8}\b|\b(?:rgba?|hsla?|oklch)\(")
                self.assertNotRegex(rules.lower(), r"\b(?:mint|burgundy|cream|pastel|blue|green|red|purple|orange|pink|brown|"
                                                   r"teal|beige|serif|georgia|palatino|segoe|roboto|daylight)\b")

    def test_user_design_wishes_reach_the_css(self):
        self.requirements["description"] = "A timer. Use a black background with orange buttons and a monospace font."
        self.run_agent()
        self.assertEqual(self.llm.requested[-1], "style.css")
        css = self.llm.prompts[-1]
        self.assertLess(css.index("orange buttons"), css.index("always come first"))

    def test_second_stylesheet_continues_the_design_of_the_first(self):
        html = HTML.replace("</head>", '<link rel="stylesheet" href="admin.css"></head>')
        base = ":root { --main: #123456; }\nbody { font-family: Verdana, sans-serif; }\n.page { margin: 7px; }"
        files = [{"path": "index.html", "content": html}, {"path": "style.css", "content": base},
                 {"path": "admin.css", "content": ".row { color: var(--main); }"}, {"path": "app.js", "content": JS}]
        architecture = dict(self.architecture, files=[{"path": f["path"], "purpose": "x"} for f in files])
        self.assertEqual(self.run_agent(files, architecture=architecture), files)
        self.assertEqual(self.llm.requested, ["index.html", "app.js", "style.css", "admin.css"])
        first, second = self.llm.prompts[2:]
        self.assertNotIn("Continue this design", first)
        for text in ("Continue this design", "--main: #123456", "font-family: Verdana, sans-serif"):
            self.assertIn(text, second)
        self.assertNotIn("margin: 7px", second)

    def test_custom_template_and_unknown_marker(self):
        build = lambda template: build_prompt(self.requirements, self.architecture, "app.js", template=template)  # noqa: E731
        self.assertEqual(build("T: {{FILE_PATH}} {{OTHER}}"), "T: app.js {{OTHER}}")

    def test_markers_in_data_are_kept_literally(self):
        requirements = dict(self.requirements, description="Show {{ARCHITECTURE}} as text.")
        prompt = build_prompt(requirements, self.architecture, "app.js", [{"path": "index.html", "content": "{{FILE_RULES}}"}])
        self.assertIn("Show {{ARCHITECTURE}} as text.", prompt)
        self.assertIn("=== index.html ===\n{{FILE_RULES}}\n", prompt)


class TestRetry(DeveloperAgentTestBase):
    """Only the bad file is requested again, at most once."""

    def test_cut_off_file(self):
        self.assertEqual(self.run_agent(special={"app.js": [file_answer("app.js", JS)[:-30]]}), FILES)
        self.assertEqual(self.llm.requested, ["index.html", "app.js", "app.js", "style.css"])
        self.assertIn("clearly shorter", self.llm.prompts[2])

    def test_every_file_has_its_own_retry(self):
        self.assertEqual(self.run_agent(special={f["path"]: ["bad"] for f in FILES}), FILES)
        self.assertEqual(len(self.llm.prompts), 6)

    def test_second_invalid_answer_stops_the_run(self):
        error = self.assert_fails("app.js: output was still invalid after one retry",
                                  special={"app.js": ["bad", '{"files": []}']})
        self.assertIn("JSON mode", str(error))
        self.assertEqual(self.llm.requested, ["index.html", "app.js", "app.js"])
        self.assertEqual(error.failed_path, "app.js")
        self.assertEqual(error.completed_files, [FILES[0]])

    def test_llm_failure_is_not_retried(self):
        error = self.assert_fails("LLM call failed: quota", special={"app.js": [ConnectionError("quota")]})
        self.assertIsInstance(error.__cause__, ConnectionError)
        self.assertEqual(self.llm.requested, ["index.html", "app.js"])

    def test_llm_failure_during_the_retry_keeps_both_errors(self):
        error = self.assert_fails("LLM call failed: slow (during the retry", special={"index.html": ["bad", TimeoutError("slow")]})
        self.assertIn("first attempt: The answer must start with", str(error))
        self.assertIsInstance(error.__cause__, TimeoutError)
        self.assertEqual(error.completed_files, [])


class TestConsistency(DeveloperAgentTestBase):
    NO_DELETE = file_answer("app.js", JS.replace("['button', 'delete-btn']", "['button', 'todo-text']"))

    def test_missing_test_id_is_fixed_by_the_retry(self):
        self.assertEqual(self.run_agent(special={"app.js": [self.NO_DELETE]}), FILES)
        self.assertIn('- No element gets data-testid="delete-btn"', self.llm.prompts[2])

    def test_missing_test_id_after_the_retry_is_an_error(self):
        error = self.assert_fails('data-testid="delete-btn"', special={"app.js": [self.NO_DELETE] * 2})
        self.assertEqual(error.failed_path, "app.js")

    def test_test_ids_passed_to_a_helper_are_accepted(self):
        # JS above sets three ids through a variable: the scan is unsure, so there is no retry.
        self.run_agent()
        self.assertEqual(len(self.llm.prompts), 3)

    def test_unknown_id_lookup_gets_one_retry_but_is_not_fatal(self):
        bad = file_answer("app.js", JS + "\ndocument.getElementById('nope');")
        self.assertEqual(self.run_agent(special={"app.js": [bad]}), FILES)
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            files = self.run_agent(special={"app.js": [bad, bad]})
        self.assertIn("nope", files[2]["content"])
        self.assertIn("nope", logs.output[0])

    def test_page_links(self):
        check = lambda html: [f.message for f in check_file(
            make_plan(self.requirements, self.architecture), "index.html", html, {})]  # noqa: E731
        self.assertEqual(check(HTML), [])
        self.assertIn("'https://cdn.example/x.js'", check(HTML + '<script src="https://cdn.example/x.js"></script>')[0])
        self.assertIn("No page loads 'style.css'", check(HTML.replace("<link", "<meta"))[0])


class TestInvalidInput(DeveloperAgentTestBase):
    UNSAFE_PATHS = {
        "\\app.js": "absolute path",
        "\\\\?\\C:\\app.js": "absolute path",
        "app.js:stream": "alternate data stream",
        "assets/logo.svg:$DATA": "alternate data stream",
        "app\x00.js": "NUL character",
        "CON": "reserved Windows device name",
        "con.txt": "reserved Windows device name",
        "assets/aux.js": "reserved Windows device name",
        "LPT1.html": "reserved Windows device name",
        "com9": "reserved Windows device name",
        "nul .js": "reserved Windows device name",
        "app.js ": "ending with a space or dot",
        "app.js.": "ending with a space or dot",
        "assets./app.js": "ending with a space or dot",
        "assets /app.js": "ending with a space or dot",
        "...": "ending with a space or dot",
    }

    def test_unsafe_architecture_paths_rejected(self):
        for path, message in dict(self.UNSAFE_PATHS, **{"../app.js": "path traversal", "..\\app.js": "path traversal",
                                                      "a/../../app.js": "path traversal", "/app.js": "absolute path",
                                                      "C:app.js": "absolute path", "app\udc80.js": "not valid UTF-8",
                                                      " ": "non-empty string"}).items():
            with self.subTest(path=path):
                error = self.assert_fails(message, architecture=dict(
                    self.architecture, files=[{"path": "index.html"}, {"path": path}]))
                self.assertIn("architecture.files[1].path", str(error))
                self.assertEqual(self.llm.prompts, [])

    def test_valid_relative_paths_still_accepted(self):
        paths = ["css/style.css", "js\\app.js", "assets/img.v2/console.js", "com10.js", "auxiliary.css", ".nojekyll", "./main.js"]
        files = [{"path": p, "content": "x"} for p in paths]
        architecture = dict(self.architecture, files=[{"path": p} for p in paths], test_ids={})
        self.assertEqual(self.run_agent(files, architecture=architecture), files)

    def test_unusable_plans(self):
        for changes, message in (({"files": []}, "non-empty list"), ({"files": ["index.html"]}, "files[0].path"),
                                 ({"files": [{"path": "a.js"}, {"path": "./a.js"}]}, "twice"),
                                 ({"test_ids": ["x"]}, "test_ids must be"), ({"test_ids": {"a": 1}}, "test_ids must be")):
            with self.subTest(changes=changes):
                self.assert_fails(message, architecture=dict(self.architecture, **changes))
                self.assertEqual(self.llm.prompts, [])

    def test_path_outside_the_plan(self):
        with self.assertRaises(DeveloperAgentError) as ctx:
            build_prompt(self.requirements, self.architecture, "server.py")
        self.assertIn("File not in architecture plan", str(ctx.exception))

    def test_wrong_file_in_the_answer(self):
        other = file_answer("../evil.js", "x")
        self.assert_fails("Wrong file: expected 'app.js', got '../evil.js'", special={"app.js": [other, other]})


class TestErrorWrapping(DeveloperAgentTestBase):
    def build(self, requirements, architecture):
        with self.assertRaises(DeveloperAgentError) as ctx:
            build_prompt(requirements, architecture, "app.js")
        return ctx.exception

    def test_input_that_is_not_json(self):
        error = self.build(dict(self.requirements, created=datetime.date(2026, 12, 1)), self.architecture)
        self.assertIn("requirements cannot be serialized to JSON", str(error))
        self.assertIsInstance(error.__cause__, TypeError)
        architecture = dict(self.architecture)
        architecture["design"] = {"self": architecture}
        self.assertIsInstance(self.build(self.requirements, architecture).__cause__, ValueError)
        self.assertIn("requirements must be a JSON object", str(self.build([], self.architecture)))

    def test_template_read_errors(self):
        with self.assertRaises(DeveloperAgentError) as ctx:
            load_prompt_template(FIXTURES / "does_not_exist.txt")
        self.assertIsInstance(ctx.exception.__cause__, FileNotFoundError)
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.txt"
            bad.write_bytes(b"\xff\xfe\xfa")
            with self.assertRaises(DeveloperAgentError) as ctx:
                load_prompt_template(bad)
        self.assertIsInstance(ctx.exception.__cause__, UnicodeDecodeError)


if __name__ == "__main__":
    unittest.main()
