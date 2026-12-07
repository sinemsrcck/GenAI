import contextlib
import datetime
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agents.developer import (
    DeveloperAgent,
    DeveloperAgentError,
    build_prompt,
    build_retry_prompt,
    load_prompt_template,
    parse_response,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "developer"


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


VALID_FILES = [
    {"path": "index.html", "content": '<!DOCTYPE html><html><head><link rel="stylesheet" href="style.css"></head>'
                                      '<body><script src="app.js"></script></body></html>'},
    {"path": "style.css", "content": ".done { text-decoration: line-through; }"},
    {"path": "app.js", "content": "document.addEventListener('DOMContentLoaded', () => {});"},
]


def response(files):
    return json.dumps({"files": files})


class DeveloperAgentTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")

    def run_agent(self, raw):
        llm = mock.Mock(return_value=raw)
        return DeveloperAgent(llm).run(self.requirements, self.architecture)

    def assert_rejected(self, raw, message_part):
        with self.assertRaises(DeveloperAgentError) as ctx:
            self.run_agent(raw)
        self.assertIn(message_part, str(ctx.exception))


class TestSuccess(DeveloperAgentTestBase):
    def test_returns_parsed_files(self):
        llm = mock.Mock(return_value=response(VALID_FILES))
        files = DeveloperAgent(llm).run(self.requirements, self.architecture)
        self.assertEqual(files, VALID_FILES)
        llm.assert_called_once()
        self.assertIsInstance(llm.call_args.args[0], str)

    def test_file_order_does_not_matter(self):
        files = self.run_agent(response(list(reversed(VALID_FILES))))
        self.assertEqual({f["path"] for f in files}, {"index.html", "style.css", "app.js"})

    def test_does_not_write_to_disk(self):
        # The default prompt template is read from disk inside the guard, so reading is allowed.
        with block_disk_writes():
            files = self.run_agent(response(VALID_FILES))
        self.assertEqual(files, VALID_FILES)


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
        self.prompt = build_prompt(self.requirements, self.architecture)

    def test_contains_requirements(self):
        self.assertIn(self.requirements["id"], self.prompt)
        self.assertIn(self.requirements["description"], self.prompt)
        for criterion in self.requirements["acceptance_criteria"]:
            self.assertIn(criterion["id"], self.prompt)
            self.assertIn(criterion["text"], self.prompt)

    def test_contains_architecture(self):
        for entry in self.architecture["files"]:
            self.assertIn(entry["path"], self.prompt)
        self.assertIn(self.architecture["design"]["storage_key"], self.prompt)

    def test_contains_test_ids(self):
        for name, value in self.architecture["test_ids"].items():
            self.assertIn(f"- {name}: {value}", self.prompt)

    def test_no_placeholders_left(self):
        self.assertNotIn("{{", self.prompt)

    def test_file_linking_rule_supports_single_file_plans(self):
        self.assertIn("If ARCHITECTURE.files contains separate CSS or JavaScript files", self.prompt)
        self.assertIn("put the CSS in a <style> element and the JavaScript in a <script> element", self.prompt)
        self.assertIn("Never link to or create a file that is not in ARCHITECTURE.files.", self.prompt)
        self.assertIn("Create exactly the files listed in ARCHITECTURE.files", self.prompt)
        self.assertNotIn("index.html must load the CSS file", self.prompt)

    def test_single_file_architecture(self):
        architecture = dict(self.architecture, files=[{"path": "index.html", "purpose": "Whole app."}])
        single = [{"path": "index.html", "content": "<!DOCTYPE html><html><head><style>body{margin:0}</style>"
                                                    "</head><body><script>let tasks = [];</script></body></html>"}]
        llm = mock.Mock(return_value=response(single))
        self.assertEqual(DeveloperAgent(llm).run(self.requirements, architecture), single)
        prompt = llm.call_args.args[0]
        self.assertIn('"path": "index.html"', prompt)
        self.assertNotIn('"path": "style.css"', prompt)
        # Files outside the single-file plan are still rejected.
        llm.return_value = response(single + [{"path": "style.css", "content": "body{}"}])
        with self.assertRaises(DeveloperAgentError) as ctx:
            DeveloperAgent(llm).run(self.requirements, architecture)
        self.assertIn("File not in architecture plan: 'style.css'", str(ctx.exception))

    def test_design_guidelines_in_prompt(self):
        for color in ("#DDF3E8", "#800020", "#F5EBDD", "#C4E8D5", "#FAF1E5", "#F0E4D4", "#52705F"):
            self.assertIn(color, self.prompt)
        self.assertIn("Design preferences stated in REQUIREMENTS", self.prompt)
        self.assertIn("take priority over the defaults", self.prompt)
        self.assertIn("Design never overrides rules 1-9", self.prompt)
        self.assertIn("do not force one template on every app", self.prompt)
        self.assertIn("must be computed from the app's real state", self.prompt)

    def test_json_escaping_example_in_prompt(self):
        self.assertIn("write every double quote as \\\"", self.prompt)
        self.assertIn("also inside JavaScript strings, template literals and HTML attributes", self.prompt)
        source = 'label.textContent = `Mark task "${task.text}" as done`;'
        self.assertIn("\n  " + source + "\n", self.prompt)
        # The escaped form shown in the prompt is exactly what JSON requires for that line.
        self.assertIn("\n  " + json.dumps(source)[1:-1] + "\n", self.prompt)
        self.assertNotIn("{{", self.prompt)  # ${...} in the example is not taken for a placeholder

    def test_prompt_sent_to_llm(self):
        llm = mock.Mock(return_value=response(VALID_FILES))
        DeveloperAgent(llm).run(self.requirements, self.architecture)
        llm.assert_called_once_with(self.prompt)

    def test_custom_template(self):
        prompt = build_prompt(self.requirements, self.architecture, template="T: {{TEST_IDS}}")
        self.assertTrue(prompt.startswith("T: - task_input: todo-input"))

    def test_invalid_architecture_rejected(self):
        with self.assertRaises(DeveloperAgentError):
            build_prompt(self.requirements, {"files": []})
        with self.assertRaises(DeveloperAgentError):
            build_prompt(self.requirements, dict(self.architecture, test_ids=["x"]))


class TestInvalidJson(DeveloperAgentTestBase):
    def test_not_json(self):
        self.assert_rejected("Here is your app!", "not valid JSON")

    def test_markdown_fenced_json(self):
        self.assert_rejected("```json\n" + response(VALID_FILES) + "\n```", "not valid JSON")

    def test_empty_string(self):
        self.assert_rejected("", "not valid JSON")

    def test_non_string_response(self):
        self.assert_rejected(None, "must be a string")


class TestFieldValidation(DeveloperAgentTestBase):
    def test_top_level_not_object(self):
        self.assert_rejected(json.dumps(VALID_FILES), "JSON object")

    def test_missing_files_key(self):
        self.assert_rejected(json.dumps({"output": VALID_FILES}), "missing the 'files' key")

    def test_files_not_list(self):
        self.assert_rejected(json.dumps({"files": {"index.html": "x"}}), "'files' must be a list")

    def test_entry_not_object(self):
        self.assert_rejected(response(["index.html"]), "files[0] must be an object")

    def test_missing_path(self):
        files = [{"content": "x"}] + VALID_FILES[1:]
        self.assert_rejected(response(files), "missing the 'path' field")

    def test_missing_content(self):
        files = [{"path": "index.html"}] + VALID_FILES[1:]
        self.assert_rejected(response(files), "missing the 'content' field")

    def test_path_wrong_type(self):
        files = [{"path": 1, "content": "x"}] + VALID_FILES[1:]
        self.assert_rejected(response(files), "files[0].path must be a string")

    def test_content_wrong_type(self):
        files = [{"path": "index.html", "content": ["<html>"]}] + VALID_FILES[1:]
        self.assert_rejected(response(files), "files[0].content must be a string")

    def test_empty_path(self):
        files = [{"path": "  ", "content": "x"}] + VALID_FILES[1:]
        self.assert_rejected(response(files), "path is empty")


class TestFileSet(DeveloperAgentTestBase):
    def test_missing_file(self):
        self.assert_rejected(response(VALID_FILES[:2]), "Missing files from architecture plan: app.js")

    def test_empty_files_list(self):
        self.assert_rejected(response([]), "Missing files")

    def test_duplicate_file(self):
        self.assert_rejected(response(VALID_FILES + [VALID_FILES[0]]), "Duplicate file")

    def test_unexpected_file(self):
        extra = {"path": "server.py", "content": "print('hi')"}
        self.assert_rejected(response(VALID_FILES + [extra]), "not in architecture plan")


class TestUnsafePaths(DeveloperAgentTestBase):
    def check(self, path, message_part):
        files = VALID_FILES + [{"path": path, "content": "x"}]
        self.assert_rejected(response(files), message_part)

    def test_posix_absolute(self):
        self.check("/etc/passwd", "absolute path")

    def test_windows_absolute(self):
        self.check("C:\\Windows\\system.ini", "absolute path")

    def test_windows_drive_relative(self):
        self.check("C:app.js", "absolute path")

    def test_unc_path(self):
        self.check("\\\\server\\share\\app.js", "absolute path")

    def test_traversal_posix(self):
        self.check("../outside.js", "path traversal")

    def test_traversal_nested(self):
        self.check("assets/../../outside.js", "path traversal")

    def test_traversal_windows(self):
        self.check("..\\outside.js", "path traversal")


class TestEmptyContent(DeveloperAgentTestBase):
    def test_empty_content(self):
        files = [{"path": "index.html", "content": ""}] + VALID_FILES[1:]
        self.assert_rejected(response(files), "File content is empty: 'index.html'")

    def test_whitespace_content(self):
        files = VALID_FILES[:2] + [{"path": "app.js", "content": "  \n\t"}]
        self.assert_rejected(response(files), "File content is empty: 'app.js'")


class TestLLMFailure(DeveloperAgentTestBase):
    def test_llm_exception_wrapped(self):
        llm = mock.Mock(side_effect=TimeoutError("request timed out"))
        with self.assertRaises(DeveloperAgentError) as ctx:
            DeveloperAgent(llm).run(self.requirements, self.architecture)
        self.assertIn("LLM call failed: request timed out", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TimeoutError)


class TestParseResponseDirect(DeveloperAgentTestBase):
    def test_parse_response_valid(self):
        self.assertEqual(parse_response(response(VALID_FILES), self.architecture), VALID_FILES)


# --- Regression tests for the technical audit findings ---

class TestPathSafetyHardening(DeveloperAgentTestBase):
    """Finding 1: Windows/POSIX path safety for LLM output and architecture paths."""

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

    def test_unsafe_llm_paths_rejected(self):
        for path, message in self.UNSAFE_PATHS.items():
            with self.subTest(path=path):
                self.assert_rejected(response(VALID_FILES + [{"path": path, "content": "x"}]), message)

    def test_unsafe_architecture_paths_rejected(self):
        for path, message in dict(self.UNSAFE_PATHS, **{"../app.js": "path traversal",
                                                      "/app.js": "absolute path"}).items():
            with self.subTest(path=path):
                architecture = dict(self.architecture, files=[{"path": "index.html"}, {"path": path}])
                llm = mock.Mock(return_value=response(VALID_FILES))
                with self.assertRaises(DeveloperAgentError) as ctx:
                    DeveloperAgent(llm).run(self.requirements, architecture)
                self.assertIn("architecture.files[1].path", str(ctx.exception))
                self.assertIn(message, str(ctx.exception))
                self.assertNotIn("Missing files", str(ctx.exception))
                llm.assert_not_called()

    def test_valid_relative_paths_still_accepted(self):
        paths = ["index.html", "css/style.css", "js\\app.js", "assets/img.v2/console.js",
                 "com10.js", "auxiliary.css", ".nojekyll", "./main.js"]
        architecture = dict(self.architecture, files=[{"path": p} for p in paths])
        files = [{"path": p, "content": "x"} for p in paths]
        llm = mock.Mock(return_value=response(files))
        self.assertEqual(DeveloperAgent(llm).run(self.requirements, architecture), files)


class TestErrorWrapping(DeveloperAgentTestBase):
    """Finding 2: serialization, recursion and template read errors become DeveloperAgentError."""

    def test_non_serializable_requirements(self):
        requirements = dict(self.requirements, created=datetime.date(2026, 12, 1))
        with self.assertRaises(DeveloperAgentError) as ctx:
            build_prompt(requirements, self.architecture)
        self.assertIn("requirements cannot be serialized to JSON", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, TypeError)

    def test_circular_architecture(self):
        architecture = dict(self.architecture)
        architecture["design"] = {"self": architecture}
        with self.assertRaises(DeveloperAgentError) as ctx:
            build_prompt(self.requirements, architecture)
        self.assertIn("architecture cannot be serialized to JSON", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, ValueError)

    def test_deeply_nested_response(self):
        with self.assertRaises(DeveloperAgentError) as ctx:
            self.run_agent("[" * 100000 + "]" * 100000)
        self.assertIn("nested too deeply", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, RecursionError)

    def test_missing_template_file(self):
        with self.assertRaises(DeveloperAgentError) as ctx:
            load_prompt_template(FIXTURES / "does_not_exist.txt")
        self.assertIn("Cannot read prompt template", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, FileNotFoundError)

    def test_template_not_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.txt"
            bad.write_bytes(b"\xff\xfe\xfa")
            with self.assertRaises(DeveloperAgentError) as ctx:
                load_prompt_template(bad)
        self.assertIsInstance(ctx.exception.__cause__, UnicodeDecodeError)


class TestPlaceholderInjection(DeveloperAgentTestBase):
    """Finding 3: markers are replaced in one pass; marker-like text in data is kept."""

    def test_marker_in_requirements_kept_literal(self):
        requirements = dict(self.requirements, description="Show {{TEST_IDS}} and {{ARCHITECTURE}} as text.")
        prompt = build_prompt(requirements, self.architecture)
        self.assertIn("Show {{TEST_IDS}} and {{ARCHITECTURE}} as text.", prompt)
        self.assertEqual(prompt.count("- task_input: todo-input"), 1)

    def test_marker_in_architecture_kept_literal(self):
        architecture = dict(self.architecture, design={"notes": "{{REQUIREMENTS}}"})
        prompt = build_prompt(self.requirements, architecture)
        self.assertIn('"notes": "{{REQUIREMENTS}}"', prompt)
        self.assertEqual(prompt.count(self.requirements["description"]), 1)

    def test_unknown_marker_in_template_untouched(self):
        self.assertEqual(build_prompt(self.requirements, self.architecture, template="{{OTHER}}"), "{{OTHER}}")


class TestDuplicateJsonKeys(DeveloperAgentTestBase):
    """Finding 4: duplicate keys are rejected at every nesting level."""

    def test_duplicate_top_level_key(self):
        raw = response(VALID_FILES)[:-1] + ', "files": []}'
        self.assert_rejected(raw, "duplicate key: 'files'")

    def test_duplicate_key_in_file_entry(self):
        raw = response(VALID_FILES).replace('"path": "app.js"', '"path": "app.js", "path": "style.css"')
        self.assert_rejected(raw, "duplicate key: 'path'")

    def test_duplicate_key_deeply_nested(self):
        raw = '{"files": [], "meta": {"a": {"b": 1, "b": 2}}}'
        self.assert_rejected(raw, "duplicate key: 'b'")


class TestInvalidJsonNumbers(DeveloperAgentTestBase):
    """NaN/Infinity constants, out-of-range floats and over-long integers become DeveloperAgentError."""

    def with_extra(self, literal):
        return response(VALID_FILES)[:-1] + f', "meta": {{"value": {literal}}}}}'

    def test_valid_extra_numbers_still_accepted(self):
        self.assertEqual(self.run_agent(self.with_extra("[1, -2.5, 3e10]")), VALID_FILES)

    def test_constants_rejected(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(literal=literal):
                self.assert_rejected(self.with_extra(literal), f"invalid constant: {literal}")

    def test_float_overflow_rejected(self):
        for literal in ("1e999", "-1e999"):
            with self.subTest(literal=literal):
                self.assert_rejected(self.with_extra(literal), "number out of range")

    def test_overlong_integer_wrapped(self):
        with self.assertRaises(DeveloperAgentError) as ctx:
            self.run_agent(self.with_extra("1" * 5000))
        self.assertIn("could not be decoded", str(ctx.exception))
        self.assertIsInstance(ctx.exception.__cause__, ValueError)

    def test_duplicate_key_check_still_runs(self):
        self.assert_rejected(self.with_extra("1")[:-1] + ', "meta": 2}', "duplicate key: 'meta'")


class TestUtf8Validation(DeveloperAgentTestBase):
    """Finding 5: content and paths that cannot be encoded as UTF-8 are rejected."""

    def test_lone_surrogate_content(self):
        files = VALID_FILES[:2] + [{"path": "app.js", "content": "let s = '\ud800';"}]
        self.assert_rejected(response(files), "File content of 'app.js' is not valid UTF-8")

    def test_lone_surrogate_path(self):
        files = VALID_FILES + [{"path": "app\udc80.js", "content": "x"}]
        self.assert_rejected(response(files), "files[3].path is not valid UTF-8")

    def test_non_ascii_content_accepted(self):
        files = VALID_FILES[:2] + [{"path": "app.js", "content": "alert('Görev eklendi ✓');"}]
        self.assertEqual(self.run_agent(response(files))[2]["content"], "alert('Görev eklendi ✓');")


class TestOutputRetry(DeveloperAgentTestBase):
    """Invalid LLM output is retried exactly once with the validation error; LLM call failures are not."""

    def run_with(self, *outputs):
        llm = mock.Mock(side_effect=list(outputs))
        return llm, (lambda: DeveloperAgent(llm).run(self.requirements, self.architecture))

    def prompts(self, llm):
        return [c.args[0] for c in llm.call_args_list]

    def test_valid_first_output_makes_one_call(self):
        llm, run = self.run_with(response(VALID_FILES))
        self.assertEqual(run(), VALID_FILES)
        self.assertEqual(llm.call_count, 1)

    def test_broken_json_then_valid(self):
        llm, run = self.run_with('{"files": [', response(VALID_FILES))
        self.assertEqual(run(), VALID_FILES)
        self.assertEqual(llm.call_count, 2)
        first, second = self.prompts(llm)
        self.assertTrue(second.startswith(first))  # same task, with the error appended
        self.assertIn("YOUR PREVIOUS RESPONSE WAS REJECTED:\nLLM response is not valid JSON", second)
        self.assertIn("one entry for every file in ARCHITECTURE.files", second)

    def test_missing_file_then_valid(self):
        llm, run = self.run_with(response(VALID_FILES[:2]), response(VALID_FILES))
        self.assertEqual(run(), VALID_FILES)
        self.assertEqual(llm.call_count, 2)
        self.assertIn("Missing files from architecture plan: app.js", self.prompts(llm)[1])

    def test_both_outputs_invalid(self):
        llm, run = self.run_with("not json", response(VALID_FILES[:1]))
        with self.assertRaises(DeveloperAgentError) as ctx:
            run()
        self.assertEqual(llm.call_count, 2)
        message = str(ctx.exception)
        self.assertIn("still invalid after one retry", message)
        self.assertIn("Missing files from architecture plan: style.css, app.js", message)
        self.assertIn("first attempt: LLM response is not valid JSON", message)

    def test_retry_is_not_repeated(self):
        llm, run = self.run_with("bad", "bad", response(VALID_FILES))
        with self.assertRaises(DeveloperAgentError):
            run()
        self.assertEqual(llm.call_count, 2)

    def test_llm_call_failure_is_not_retried(self):
        llm, run = self.run_with(ConnectionError("quota exceeded"), response(VALID_FILES))
        with self.assertRaises(DeveloperAgentError) as ctx:
            run()
        self.assertEqual(llm.call_count, 1)
        self.assertEqual(str(ctx.exception), "LLM call failed: quota exceeded")
        self.assertIsInstance(ctx.exception.__cause__, ConnectionError)

    def test_llm_call_failure_during_retry(self):
        llm, run = self.run_with("bad", TimeoutError("provider timeout"))
        with self.assertRaises(DeveloperAgentError) as ctx:
            run()
        self.assertEqual(llm.call_count, 2)
        message = str(ctx.exception)
        self.assertTrue(message.startswith("LLM call failed: provider timeout (during the retry; first attempt: "))
        self.assertIn("first attempt: LLM response is not valid JSON", message)
        self.assertIsInstance(ctx.exception.__cause__, TimeoutError)

    def test_provider_error_during_retry_keeps_validation_error(self):
        # Live run case: first output had an unescaped quote, the retry call got HTTP 503.
        broken = '{"files": [{"path": "app.js", "content": "x = `Mark task "${t}" as done`;"}]}'
        llm, run = self.run_with(broken, RuntimeError("LLM endpoint returned HTTP 503. Attempts: 3."))
        with self.assertRaises(DeveloperAgentError) as ctx:
            run()
        self.assertEqual(llm.call_count, 2)  # no third call
        message = str(ctx.exception)
        self.assertIn("LLM call failed: LLM endpoint returned HTTP 503. Attempts: 3.", message)
        self.assertIn("first attempt: LLM response is not valid JSON: Expecting ',' delimiter", message)
        self.assertNotIn("still invalid after one retry", message)
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)

    def test_unescaped_quote_is_rejected_not_repaired(self):
        broken = response(VALID_FILES).replace("() => {}", '() => { label.textContent = `Mark "${t}"`; }', 1)
        broken = broken.replace('\\"${t}\\"', '"${t}"')
        llm, run = self.run_with(broken, response(VALID_FILES))
        self.assertEqual(run(), VALID_FILES)  # the second (valid) output is used, the first is not fixed up
        self.assertEqual(llm.call_count, 2)
        self.assertIn("LLM response is not valid JSON", self.prompts(llm)[1])

    def test_invalid_input_makes_no_call(self):
        llm, _ = self.run_with(response(VALID_FILES))
        with self.assertRaises(DeveloperAgentError):
            DeveloperAgent(llm).run(self.requirements, dict(self.architecture, files=[{"path": "../x.js"}]))
        llm.assert_not_called()

    def test_security_checks_apply_to_both_attempts(self):
        unsafe = response(VALID_FILES + [{"path": "..\\evil.js", "content": "x"}])
        llm, run = self.run_with(unsafe, unsafe)
        with self.assertRaises(DeveloperAgentError) as ctx:
            run()
        self.assertEqual(llm.call_count, 2)
        self.assertIn("path traversal", str(ctx.exception))

        for bad in (unsafe, response(VALID_FILES[:2] + [{"path": "app.js", "content": " "}]),
                    response(VALID_FILES + [{"path": "server.py", "content": "x"}])):
            with self.subTest(bad=bad[:60]):
                llm, run = self.run_with(response(VALID_FILES), bad)
                self.assertEqual(run(), VALID_FILES)  # a valid first answer is never replaced
                self.assertEqual(llm.call_count, 1)

    def test_retry_prompt_error_is_shortened(self):
        error = DeveloperAgentError("File not in architecture plan: " + "x" * 5000)
        prompt = build_retry_prompt("PROMPT", error)
        self.assertTrue(prompt.startswith("PROMPT\n\nYOUR PREVIOUS RESPONSE WAS REJECTED:\n"))
        self.assertLess(len(prompt), 1500)
        self.assertIn("x...", prompt)


if __name__ == "__main__":
    unittest.main()
