import json
import unittest
from pathlib import Path
from unittest import mock

from agents.reviewer import (
    BLOCKING_SEVERITIES,
    ReviewerAgent,
    ReviewerAgentError,
    build_index,
    build_prompt,
    build_report,
    load_prompt_template,
    parse_response,
    review_order,
    static_checks,
)
from core.schemas import validate_output

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "developer"
TODO = ROOT / "examples" / "developer" / "todo"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def read_app(folder):
    return [{"path": p.name, "content": p.read_text(encoding="utf-8")}
            for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith(".")]


def issue(**overrides):
    base = {
        "id": "RV-1",
        "severity": "medium",
        "category": "readability",
        "file": "app.js",
        "location": "addTask()",
        "description": "Name is unclear.",
        "suggestion": "Rename it.",
    }
    base.update(overrides)
    return base


class ReviewerTestBase(unittest.TestCase):
    def setUp(self):
        self.requirements = load_fixture("requirements.json")
        self.architecture = load_fixture("architecture.json")
        self.before = read_app(TODO / "before")
        self.after = read_app(TODO / "after")

    def review(self, raw, files=None, **kwargs):
        llm = mock.Mock(return_value=raw if isinstance(raw, str) else json.dumps(raw))
        report = ReviewerAgent(llm, **kwargs).run(self.requirements, self.architecture,
                                                  self.after if files is None else files)
        return report, llm

    def assert_rejected(self, raw, message_part, files=None):
        with self.assertRaises(ReviewerAgentError) as ctx:
            self.review(raw, files)
        self.assertIn(message_part, str(ctx.exception))


class TestPrompt(ReviewerTestBase):
    def test_prompt_has_inputs_and_only_one_file(self):
        for target in self.after:
            prompt = build_prompt(self.requirements, self.architecture, self.after, target["path"])
            self.assertNotIn("{{", prompt)
            self.assertIn('"REQ-TODO-001"', prompt)
            self.assertIn('"delete-btn"', prompt)
            self.assertIn(f"review ONE file: {target['path']}", prompt)
            self.assertIn(f"=== FILE: {target['path']} ===", prompt)
            self.assertIn(target["content"], prompt)
            for other in self.after:
                if other is not target:
                    self.assertNotIn(f"=== FILE: {other['path']} ===", prompt)
                    self.assertIn(f"- {other['path']} (", prompt)  # listed in the index

    def test_index_names_what_other_files_depend_on(self):
        files = [{"path": "index.html", "content": '<ul id="todo-list" data-testid="todo-list" class="a b"></ul>'
                                                   '<script src="app.js"></script>'},
                 {"path": "style.css", "content": "/* c */ .a, #todo-list li { color: red }\n@media (x) { .b {} }"},
                 {"path": "app.js", "content": "function render() { document.getElementById('todo-list'); "
                                               "el.id = 'made'; document.querySelector('.a'); }"}]
        index = build_index(files)
        self.assertIn("ids: todo-list", index)
        self.assertIn("data-testids: todo-list", index)
        self.assertIn("classes: a, b", index)
        self.assertIn("links: app.js", index)
        self.assertIn("selectors: .a, #todo-list li, .b", index)
        self.assertIn("looks up: #todo-list, .a", index)
        self.assertIn("sets ids: made", index)
        self.assertIn("functions: render", index)
        self.assertNotIn("- app.js", build_index(files, exclude="app.js"))

    def test_placeholders_in_file_content_are_not_replaced(self):
        files = [{"path": "index.html", "content": "<p>{{REQUIREMENTS}}</p>"}]
        prompt = build_prompt(self.requirements, self.architecture, files, "index.html")
        self.assertIn("<p>{{REQUIREMENTS}}</p>", prompt)

    def test_template_lists_the_four_severities(self):
        template = load_prompt_template()
        for sev in ("low", "medium", "high", "critical"):
            self.assertIn(f'"{sev}"', template)

    def test_bad_inputs(self):
        with self.assertRaises(ReviewerAgentError):
            build_prompt([], self.architecture, self.after, "app.js")
        with self.assertRaises(ReviewerAgentError):
            build_prompt(self.requirements, None, self.after, "app.js")
        with self.assertRaises(ReviewerAgentError) as ctx:
            build_prompt(self.requirements, self.architecture, [{"path": "../x.js", "content": ""}], "../x.js")
        self.assertIn("files schema", str(ctx.exception))
        with self.assertRaises(ReviewerAgentError) as ctx:
            build_prompt(self.requirements, self.architecture, self.after, "server.py")
        self.assertIn("is not one of the files", str(ctx.exception))


class TestPerFileReview(ReviewerTestBase):
    def test_one_call_per_file_in_html_css_js_order(self):
        report, llm = self.review({"approved": True, "issues": []})
        self.assertEqual(report, {"approved": True, "issues": []})
        reviewed = [call.args[0].split("review ONE file: ", 1)[1].split(".", 1)[0] for call in llm.call_args_list]
        self.assertEqual(reviewed, ["index", "style", "app"])

    def test_review_order(self):
        paths = ["b.js", "z.txt", "a.js", "about.html", "style.css", "index.html", "theme.css"]
        arch = {"files": [{"path": "index.html"}, {"path": "about.html"}, {"path": "theme.css"},
                          {"path": "style.css"}, {"path": "a.js"}, {"path": "b.js"}]}
        self.assertEqual(review_order(paths, arch),
                         ["index.html", "about.html", "theme.css", "style.css", "a.js", "b.js", "z.txt"])
        # Without an architecture: by type, then the given order.
        self.assertEqual(review_order(paths), ["about.html", "index.html", "style.css", "theme.css",
                                               "b.js", "a.js", "z.txt"])

    def test_no_files(self):
        with self.assertRaises(ReviewerAgentError) as ctx:
            self.review({"issues": []}, [])
        self.assertIn("no files", str(ctx.exception))

    def test_error_names_the_file(self):
        llm = mock.Mock(side_effect=['{"issues": []}', "not json"])
        with self.assertRaises(ReviewerAgentError) as ctx:
            ReviewerAgent(llm).run(self.requirements, self.architecture, self.after)
        self.assertIn("Review of style.css", str(ctx.exception))
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_same_issue_from_two_files_is_kept_once(self):
        cross = issue(file="app.js", paths=["app.js", "index.html"], severity="high")
        general = issue(file="index.html", paths=[], description="The app has no   heading.", location=None)
        general_again = dict(general, file="app.js", description="The app has no heading.")
        llm = mock.Mock(side_effect=[json.dumps({"issues": [cross, general]}),
                                     json.dumps({"issues": []}),
                                     json.dumps({"issues": [cross, general_again]})])
        report = ReviewerAgent(llm).run(self.requirements, self.architecture, self.after)
        self.assertEqual([(i["file"], i["paths"]) for i in report["issues"]],
                         [("app.js", ["app.js", "index.html"]), ("index.html", [])])


class TestPaths(ReviewerTestBase):
    def test_missing_paths_defaults_to_the_file(self):
        report, _ = self.review({"issues": [issue()]})
        self.assertEqual(report["issues"][0]["paths"], ["app.js"])

    def test_cross_file_paths_start_with_the_file(self):
        report, _ = self.review({"issues": [issue(paths=["./index.html", "app.js", "index.html"])]})
        self.assertEqual(report["issues"][0]["paths"], ["app.js", "index.html"])

    def test_empty_paths_is_a_general_issue(self):
        report, _ = self.review({"issues": [issue(paths=[])]})
        self.assertEqual(report["issues"][0]["paths"], [])
        self.assertEqual(report["issues"][0]["file"], "app.js")

    def test_unknown_path_rejected(self):
        self.assert_rejected({"issues": [issue(paths=["app.js", "server.py"])]},
                             "issues[0].paths 'server.py' is not one of the reviewed files")

    def test_paths_not_list_rejected(self):
        self.assert_rejected({"issues": [issue(paths="app.js")]}, "issues[0].paths must be a list")

    def test_report_without_paths_still_matches_schema(self):
        old = load_fixture("review_report.json")
        self.assertEqual(validate_output("review_report", old), old)


class TestSchema(ReviewerTestBase):
    def test_fixture_response_matches_schema(self):
        report, llm = self.review((FIXTURES / "review_report.json").read_text(encoding="utf-8"), self.before)
        self.assertEqual(validate_output("review_report", report), report)
        self.assertEqual(llm.call_count, len(self.before))
        self.assertFalse(report["approved"])
        self.assertEqual([i["id"] for i in report["issues"]],
                         [f"RV-{n}" for n in range(1, len(report["issues"]) + 1)])

    def test_clean_app_is_approved(self):
        report, _ = self.review({"approved": True, "issues": []})
        self.assertEqual(report, {"approved": True, "issues": []})

    def test_severity_is_normalized(self):
        raw = {"issues": [issue(severity="Major"), issue(severity=" LOW ", description="Other."),
                          issue(severity="minor", description="Third.")]}
        report, _ = self.review(raw)
        self.assertEqual([i["severity"] for i in report["issues"]], ["high", "low", "low"])

    def test_unknown_severity_rejected(self):
        self.assert_rejected({"issues": [issue(severity="urgent")]}, "must be one of: low, medium, high, critical")

    def test_issues_sorted_by_severity_and_renumbered(self):
        raw = {"issues": [issue(id="A", severity="low", description="a"),
                          issue(id="B", severity="critical", description="b"),
                          issue(id="C", severity="medium", description="c"),
                          issue(id="D", severity="critical", description="d")]}
        report, _ = self.review(raw)
        self.assertEqual([(i["id"], i["description"]) for i in report["issues"]],
                         [("RV-1", "b"), ("RV-2", "d"), ("RV-3", "c"), ("RV-4", "a")])

    def test_missing_id_and_location_are_filled(self):
        raw = {"issues": [{k: v for k, v in issue().items() if k not in ("id", "location")}]}
        report, _ = self.review(raw)
        self.assertEqual(report["issues"][0]["id"], "RV-1")
        self.assertIsNone(report["issues"][0]["location"])

    def test_dot_slash_path_accepted(self):
        report, _ = self.review({"issues": [issue(file="./app.js")]})
        self.assertEqual(report["issues"][0]["file"], "app.js")

    def test_duplicate_issues_removed(self):
        report, _ = self.review({"issues": [issue(), issue(id="RV-2")]})
        self.assertEqual(len(report["issues"]), 1)


class TestApproval(ReviewerTestBase):
    def test_blocking_severities(self):
        self.assertEqual(BLOCKING_SEVERITIES, {"high", "critical"})

    def test_model_approval_is_overridden_by_high_issue(self):
        report, _ = self.review({"approved": True, "issues": [issue(severity="high")]})
        self.assertFalse(report["approved"])

    def test_low_and_medium_issues_do_not_block(self):
        raw = {"approved": False, "issues": [issue(severity="low"), issue(severity="medium", description="x")]}
        report, _ = self.review(raw)
        self.assertTrue(report["approved"])

    def test_build_report_direct(self):
        report = build_report([], [])
        self.assertEqual(report, {"approved": True, "issues": []})


class TestInvalidResponse(ReviewerTestBase):
    def test_not_json(self):
        self.assert_rejected("Looks good to me!", "not valid JSON")

    def test_code_fences(self):
        self.assert_rejected('```json\n{"issues": []}\n```', "not valid JSON")

    def test_not_object(self):
        self.assert_rejected("[]", "JSON object")

    def test_missing_issues(self):
        self.assert_rejected({"approved": True}, "missing the 'issues' key")

    def test_issues_not_list(self):
        self.assert_rejected({"issues": {}}, "'issues' must be a list")

    def test_approved_not_bool(self):
        self.assert_rejected({"approved": "yes", "issues": []}, "'approved' must be true or false")

    def test_duplicate_keys(self):
        self.assert_rejected('{"issues": [], "issues": []}', "duplicate key: 'issues'")

    def test_missing_field(self):
        bad = issue()
        del bad["suggestion"]
        self.assert_rejected({"issues": [bad]}, "issues[0] is missing the 'suggestion' field")

    def test_empty_description(self):
        self.assert_rejected({"issues": [issue(description="  ")]}, "issues[0].description must be a non-empty string")

    def test_unknown_file(self):
        self.assert_rejected({"issues": [issue(file="server.py")]}, "is not one of the reviewed files")

    def test_issue_not_object(self):
        self.assert_rejected({"issues": ["bad"]}, "issues[0] must be an object")

    def test_bad_location_type(self):
        self.assert_rejected({"issues": [issue(location=3)]}, "location must be a string or null")

    def test_non_string_response(self):
        with self.assertRaises(ReviewerAgentError):
            parse_response(None, self.after)

    def test_llm_exception_wrapped(self):
        llm = mock.Mock(side_effect=TimeoutError("timed out"))
        with self.assertRaises(ReviewerAgentError) as ctx:
            ReviewerAgent(llm).run(self.requirements, self.architecture, self.after)
        self.assertIn("LLM call failed while reviewing index.html: timed out", str(ctx.exception))


class TestStaticChecks(ReviewerTestBase):
    def test_after_app_is_clean(self):
        self.assertEqual(static_checks(self.after, self.architecture), [])

    def test_before_app_findings(self):
        found = {(i["category"], i["severity"], i["file"]) for i in static_checks(self.before, self.architecture)}
        self.assertEqual(found, {("requirements", "high", "app.js"), ("security", "high", "app.js")})

    def test_static_issues_added_when_model_misses_them(self):
        report, _ = self.review({"approved": True, "issues": []}, self.before)
        self.assertFalse(report["approved"])
        descriptions = " ".join(i["description"] for i in report["issues"])
        self.assertIn('data-testid="delete-btn"', descriptions)
        self.assertIn("innerHTML", descriptions)
        self.assertEqual(validate_output("review_report", report), report)

    def test_static_issue_not_duplicated(self):
        raw = load_fixture("review_report.json")  # already reports the innerHTML XSS
        report, _ = self.review(raw, self.before)
        xss = [i for i in report["issues"] if "innerhtml" in i["description"].lower()]
        self.assertEqual(len(xss), 1)
        self.assertEqual(len(report["issues"]), 4)  # 3 from the model + missing delete-btn

    def test_static_checks_can_be_disabled(self):
        report, _ = self.review({"issues": []}, self.before, run_static_checks=False)
        self.assertEqual(report, {"approved": True, "issues": []})

    def test_constant_innerhtml_is_fine(self):
        files = [{"path": "app.js", "content": "list.innerHTML = '';\nbox.innerHTML = \"<b>Hi</b>\";"}]
        self.assertEqual(static_checks(files, {}), [])

    def test_html_sinks_and_eval(self):
        files = [{"path": "app.js", "content": (
            "function show(x) {\n"
            "  el.innerHTML += `<li>${x}</li>`;\n"
            "  el.insertAdjacentHTML('beforeend', x);\n"
            "  return eval(x);\n"
            "}\n")}]
        found = [(i["severity"], i["location"]) for i in static_checks(files, {})]
        self.assertEqual(found, [("high", "show(), line 2"), ("high", "show(), line 3"), ("critical", "show(), line 4")])

    def test_external_script(self):
        files = [{"path": "index.html", "content": '<script src="https://cdn.example.com/x.js"></script>'}]
        found = static_checks(files, {})
        self.assertEqual([(i["severity"], i["category"]) for i in found], [("medium", "requirements")])

    def test_missing_test_id_in_html_points_to_html(self):
        files = [{"path": "index.html", "content": '<input id="todo-input">'},
                 {"path": "app.js", "content": "document.createElement('li');"}]
        found = static_checks(files, {"test_ids": {"task_input": "todo-input"}})
        self.assertEqual([i["file"] for i in found], ["index.html"])

    def test_static_issues_have_paths(self):
        for found in static_checks(self.before, self.architecture):
            self.assertEqual(found["paths"], [found["file"]])

    def test_js_looks_up_an_id_the_html_does_not_have(self):
        files = [{"path": "index.html", "content": '<ul id="todo-list"></ul><script src="js/app.js"></script>'},
                 {"path": "js/app.js", "content": "function init() {\n  document.getElementById('task-list');\n"
                                                  "  document.querySelector('#todo-list');\n"
                                                  "  document.querySelector('#todo-list li');\n"
                                                  "  const b = document.createElement('div'); b.id = 'made';\n"
                                                  "  document.getElementById('made');\n}"}]
        found = static_checks(files, {})
        self.assertEqual([(i["severity"], i["file"], i["paths"], i["location"]) for i in found],
                         [("high", "js/app.js", ["js/app.js", "index.html"], "#task-list")])

    def test_page_links_a_missing_local_file(self):
        files = [{"path": "index.html", "content": '<link rel="stylesheet" href="./style.css">'
                                                   '<link rel="icon" href="favicon.ico">'
                                                   '<a href="about.html">About</a><a href="#top">Top</a>'
                                                   '<a href="mailto:a@b.c">Mail</a>'
                                                   '<script src="app.js"></script>'},
                 {"path": "pages/about.html", "content": '<a href="../index.html">Home</a>'
                                                         '<script src="../missing.js"></script>'},
                 {"path": "app.js", "content": ""}]
        found = static_checks(files, {})
        self.assertEqual([(i["file"], i["location"]) for i in found],
                         [("index.html", "./style.css"), ("index.html", "about.html"),
                          ("pages/about.html", "../missing.js")])
        self.assertTrue(all(i["paths"] == [i["file"]] and i["severity"] == "high" for i in found))

    def test_dataset_test_id_counts(self):
        files = [{"path": "app.js", "content": "b.dataset.testid = 'delete-btn';"}]
        self.assertEqual(static_checks(files, {"test_ids": {"delete_button": "delete-btn"}}), [])


if __name__ == "__main__":
    unittest.main()
