"""Tests for multi-page and feature-by-feature builds of the Developer Agent. No real LLM is called."""

import copy
import json
import unittest
from pathlib import Path

from agents.build_plan import make_plan
from agents.developer import DeveloperAgent, DeveloperAgentError
from core.llm import LLMRequestError, LLMTruncatedResponseError
from core.schemas import validate_output
from tests.file_llm import FileLLM, file_answer

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples" / "architect"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def no_change(path):
    return f"<<<NO CHANGE {path}>>>"


def app(**contents):
    """files list; keyword index_html -> index.html"""
    return [{"path": name.replace("_", "."), "content": content} for name, content in contents.items()]


def content_of(files, path):
    return next(f["content"] for f in files if f["path"] == path)


NAV = '<nav class="nav"><a data-testid="nav-catalog" href="index.html">c</a><a data-testid="nav-admin" href="admin.html">a</a></nav>'
HEAD = '<link rel="stylesheet" href="style.css">'


def page(body, *scripts):
    return HEAD + body + "".join(f'<script src="{s}"></script>' for s in scripts)


INDEX_1 = page('<select id="filter" data-testid="category-filter"></select><ul id="list"></ul>', "store.js", "catalog.js")
INDEX_2 = INDEX_1.replace(HEAD, HEAD + NAV)
ADMIN = page(NAV + '<form class="form"><input id="name" data-testid="name-input"><select data-testid="category-select"></select>'
             '<input data-testid="price-input"><button data-testid="save-btn">Save</button></form>', "store.js", "admin.js")
STORE = "function loadProducts() { return []; }\nfunction saveProducts(items) {}"
CATALOG = """const list = document.getElementById('list');
for (const product of loadProducts()) {
  const row = document.createElement('li');
  row.className = 'row';
  row.setAttribute('data-testid', 'product-item');
  for (const id of ['product-name', 'product-category', 'product-price']) row.append(cell(id));
}"""
CSS_1 = ":root { --main: #123456; }\n.row { color: var(--main); }"
CSS_2 = CSS_1 + "\n.nav { display: flex; }\n.form { display: grid; }"
TURN_1 = app(index_html=INDEX_1, style_css=CSS_1, store_js=STORE, catalog_js=CATALOG)
TURN_2 = app(index_html=INDEX_2, admin_html=ADMIN, style_css=CSS_2, store_js=STORE, catalog_js=CATALOG,
             admin_js="document.getElementById('name').value = ''; saveProducts([]);")


class CatalogBase(unittest.TestCase):
    """The Architect's two-page example, split into two features."""

    def setUp(self):
        self.requirements = load(EXAMPLES / "catalog_requirements.json")
        self.requirements["features"] = [
            {"id": "F-1", "title": "Browse products", "criteria": ["AC-1", "AC-2"]},
            {"id": "F-2", "title": "Add products", "criteria": ["AC-3", "AC-4", "AC-5"]},
        ]
        self.architecture = load(EXAMPLES / "catalog_architecture.json")
        validate_output("requirements", self.requirements)
        validate_output("architecture", self.architecture)

    def run_turn(self, contents, special=None, **kwargs):
        self.llm = FileLLM(contents, special)
        return DeveloperAgent(self.llm).run(self.requirements, self.architecture, **kwargs)

    def fails(self, part, *args, **kwargs):
        with self.assertRaises(DeveloperAgentError) as ctx:
            self.run_turn(*args, **kwargs)
        self.assertIn(part, str(ctx.exception))
        return ctx.exception

    def prompt(self, path):
        return self.llm.prompts[self.llm.requested.index(path)]


class TestSeveralPages(CatalogBase):
    """The whole app in one run (no features)."""

    def test_complete_app_needs_one_call_per_file(self):
        files = self.run_turn(TURN_2)
        self.assertEqual([f["path"] for f in files], [f["path"] for f in self.architecture["files"]])
        self.assertEqual(self.llm.requested, ["index.html", "admin.html", "store.js", "catalog.js", "admin.js", "style.css"])

    def test_each_page_gets_its_own_scripts_in_order_and_its_test_ids(self):
        self.run_turn(TURN_2)
        index, admin = self.prompt("index.html"), self.prompt("admin.html")
        self.assertIn("in this order: store.js, catalog.js.", index)
        self.assertIn("in this order: store.js, admin.js.", admin)
        self.assertIn("This page (Admin):", admin)
        self.assertIn("created by its scripts: nav-catalog, nav-admin, name-input, category-select, price-input, save-btn.", admin)
        self.assertIn("Not set yet on index.html", self.prompt("catalog.js"))

    def test_navigation_missing_on_one_page(self):
        bad = file_answer("admin.html", ADMIN.replace(NAV, ""))
        self.run_turn(TURN_2, {"admin.html": [bad]})
        self.assertEqual(self.llm.requested.count("admin.html"), 2)
        self.assertIn('admin.html must also have an element with data-testid="nav-catalog"', self.llm.prompts[2])
        with self.assertLogs("agents.file_generation", "WARNING"):  # only likely at first ...
            error = self.fails("It is missing on the page admin.html", TURN_2, {"admin.html": [bad, bad]})
        self.assertEqual(error.failed_path, "admin.js")  # ... but an error once the page is complete

    def test_shared_script_may_create_the_navigation(self):
        files = copy.deepcopy(TURN_2)
        for f in files:
            f["content"] = f["content"].replace(NAV, "")
        store = next(f for f in files if f["path"] == "store.js")
        store["content"] += "\nfor (const id of ['nav-catalog', 'nav-admin']) document.body.append(link(id));"
        self.run_turn(files)
        self.assertEqual(len(self.llm.prompts), 6)

    def test_page_that_forgets_its_script(self):
        bad = file_answer("admin.html", ADMIN.replace('<script src="admin.js"></script>', ""))
        self.run_turn(TURN_2, {"admin.html": [bad]})
        self.assertIn("admin.html does not load 'admin.js'", self.llm.prompts[2])

    def test_plan_without_dependencies_or_pages(self):
        for entry in self.architecture["files"]:
            entry["depends_on"] = []
        self.run_turn(TURN_2)
        self.assertEqual(len(self.llm.prompts), 6)
        self.assertIn("the planned scripts this page needs", self.prompt("index.html"))
        self.architecture["pages"] = []
        self.run_turn(TURN_2)
        self.assertEqual(len(self.llm.prompts), 6)


class TestFeatures(CatalogBase):
    def first(self):
        return self.run_turn(TURN_1, files=[], feature="F-1")

    def test_first_feature_writes_only_what_it_needs(self):
        files = self.first()
        self.assertEqual(self.llm.requested, ["index.html", "store.js", "catalog.js", "style.css"])
        self.assertEqual([f["path"] for f in files], ["index.html", "style.css", "store.js", "catalog.js"])
        self.assertEqual(validate_output("files", files), files)

    def test_first_feature_is_not_blamed_for_later_ones(self):
        linked = copy.deepcopy(TURN_1)
        linked[0]["content"] = INDEX_2  # links to admin.html, which is written with F-2
        self.run_turn(linked, feature="F-1")  # files=None is the same as []
        self.assertEqual(len(self.llm.prompts), 4)  # no retry

    def test_prompt_of_the_first_feature(self):
        self.first()
        for prompt in self.llm.prompts:
            self.assertIn("Build only this feature now: F-1 Browse products (criteria AC-1, AC-2).", prompt)
            self.assertIn("do not build or prepare them now: F-2 Add products", prompt)
            self.assertNotIn("On the admin page, saving a name", prompt)  # text of AC-3
            self.assertNotIn("NO CHANGE", prompt)
            self.assertNotIn("CURRENT VERSION OF", prompt)
        self.assertNotIn("admin.js", self.prompt("index.html").split("RULES FOR")[1])
        self.assertNotIn("name-input", self.prompt("index.html").split("RULES FOR")[1])

    def test_second_feature_extends_the_app(self):
        before = self.first()
        snapshot = copy.deepcopy([before, self.requirements, self.architecture])
        files = self.run_turn(TURN_2, {"store.js": [no_change("store.js")], "catalog.js": [no_change("catalog.js")]},
                              files=before, feature="F-2")
        self.assertEqual({f["path"]: f["content"] for f in files}, {f["path"]: f["content"] for f in TURN_2})
        self.assertEqual([f["path"] for f in files], [f["path"] for f in self.architecture["files"]])
        self.assertEqual(len(self.llm.prompts), 6)
        self.assertEqual([before, self.requirements, self.architecture], snapshot)

        index, store = self.prompt("index.html"), self.prompt("store.js")
        self.assertIn(f"CURRENT VERSION OF index.html:\n{INDEX_1}", index)
        self.assertIn("Already built, must keep working exactly as before: F-1 Browse products", index)
        self.assertNotIn("<<<NO CHANGE", index)  # it has to get the navigation
        self.assertIn("<<<NO CHANGE store.js>>>", store)
        self.assertIn("admin.html does not exist yet", self.prompt("admin.html"))
        self.assertIn("These data-testid values do not exist yet: nav-catalog, nav-admin.", index)

    def test_fixed_data_and_state_rules_reach_every_feature(self):
        before = self.first()
        first_prompts = list(self.llm.prompts)
        self.run_turn(TURN_2, {"store.js": [no_change("store.js")], "catalog.js": [no_change("catalog.js")]},
                      files=before, feature="F-2")
        for prompt in first_prompts + self.llm.prompts:
            self.assertIn("Preserve explicitly specified fixed data in REQUIREMENTS", prompt)
        for path in ("store.js", "catalog.js", "admin.js"):
            prompt = self.prompt(path)
            if path == "admin.js":
                self.assertIn("admin.js does not exist yet", prompt)
            else:
                self.assertIn("Change only what this feature needs and keep everything else", prompt)
            for text in ("Validate action preconditions against the current state",
                         "Initialize sample data only when the storage key is absent",
                         "Apply every validation and business rule in REQUIREMENTS"):
                self.assertIn(text, prompt)

    def test_existing_data_is_kept_unless_requirements_say_otherwise(self):
        rule = ("Also keep the content of existing data: its records, texts, values and their order.",
                "If it contradicts data that REQUIREMENTS state explicitly, REQUIREMENTS win.",
                "Still add, change or remove data where REQUIREMENTS ask for it.")
        before = self.first()
        for prompt in self.llm.prompts:  # nothing exists yet
            self.assertNotIn(rule[0], prompt)
        self.run_turn(TURN_2, {"store.js": [no_change("store.js")], "catalog.js": [no_change("catalog.js")]},
                      files=before, feature="F-2")
        for path in ("index.html", "store.js", "catalog.js", "style.css"):
            for text in rule:
                self.assertIn(text, self.prompt(path))
        self.assertNotIn(rule[0], self.prompt("admin.html"))  # a new file
        for path in ("store.js", "catalog.js", "admin.js"):
            self.assertIn("If the app has several users or accounts", self.prompt(path))

    def test_option_text_rule_reaches_every_feature(self):
        rule = "put the id on the element whose whole text is exactly that option's text"
        before = self.first()
        for path in ("index.html", "store.js", "catalog.js"):
            self.assertIn(rule, self.prompt(path))
        self.assertNotIn(rule, self.prompt("style.css"))
        self.run_turn(TURN_2, {"store.js": [no_change("store.js")], "catalog.js": [no_change("catalog.js")]},
                      files=before, feature="F-2")
        for path in ("index.html", "admin.html", "store.js", "catalog.js", "admin.js"):
            self.assertIn(rule, self.prompt(path))
        self.assertNotIn(rule, self.prompt("style.css"))

    def test_criteria_hidden_from_an_earlier_feature_arrive_unchanged_in_their_own(self):
        fixed = ('The form offers exactly these sizes, in this order: "Größe S", "M (½)", \'L\', 10.50, {{FILE_PATH}}; '
                 "total = net * 1.18 \\ rounded to 2 digits.\nDefault: M (½).")
        self.requirements["acceptance_criteria"][2]["text"] = fixed  # AC-3, part of F-2

        def sent(prompt):
            return json.JSONDecoder().raw_decode(prompt.split("REQUIREMENTS:\n", 1)[1])[0]

        before = self.first()
        for prompt in self.llm.prompts:
            self.assertEqual([c["id"] for c in sent(prompt)["acceptance_criteria"]], ["AC-1", "AC-2"])
            self.assertNotIn("Größe S", prompt)
        self.run_turn(TURN_2, {"store.js": [no_change("store.js")], "catalog.js": [no_change("catalog.js")]},
                      files=before, feature="F-2")
        self.assertEqual(len(self.llm.prompts), 6)
        for prompt in self.llm.prompts:
            self.assertEqual(sent(prompt)["acceptance_criteria"], self.requirements["acceptance_criteria"])
            self.assertEqual(sent(prompt)["description"], self.requirements["description"])

    def test_files_outside_the_feature_stay_identical(self):
        self.architecture["files"].append({"path": "about.html", "purpose": "About page", "depends_on": []})
        self.architecture["test_ids"]["about_text"] = "about-text"
        self.architecture["pages"].append({"path": "about.html", "title": "About", "test_ids": ["about-text"]})
        self.architecture["design"]["criteria_coverage"]["AC-6"] = ["about-text"]
        self.requirements["acceptance_criteria"].append({"id": "AC-6", "text": "About page"})
        self.requirements["features"].append({"id": "F-3", "title": "About", "criteria": ["AC-6"]})
        files = self.run_turn(TURN_2, {p: [no_change(p)] for p in ("store.js", "catalog.js")}, files=self.first(), feature="F-2")
        self.assertNotIn("about.html", [f["path"] for f in files])
        about = {"path": "about.html", "content": HEAD + '<p data-testid="about-text">x</p>'}
        last = self.run_turn([about], {"style.css": [no_change("style.css")]}, files=files, feature="F-3")
        self.assertEqual(self.llm.requested, ["about.html", "style.css"])
        self.assertEqual([f for f in last if f["path"] != "about.html"], files)
        self.assertIn("the planned stylesheets this page needs", self.llm.prompts[0])  # the plan assigns none

    def test_last_feature_must_complete_the_plan(self):
        self.architecture["test_ids"]["total"] = "total"  # covered by no criterion
        self.architecture["pages"][0]["test_ids"].append("total")
        before = self.first()  # not required yet
        contents = [dict(f, content=f["content"].replace("<ul", '<b data-testid="total"></b><ul')) for f in TURN_2]
        same = {p: [no_change(p)] for p in ("store.js", "catalog.js")}
        files = self.run_turn(contents, same, files=before, feature="F-2")
        self.assertIn('data-testid="total"', content_of(files, "index.html"))
        self.fails('data-testid="total"', TURN_2, files=before, feature="F-2")
        self.fails("admin.js: output", contents, {"admin.js": ["bad", "bad"]}, files=before, feature="F-2")

    def test_no_change_is_rejected_while_something_is_missing(self):
        before = self.first()
        self.run_turn(TURN_2, {"index.html": [no_change("index.html")]}, files=before, feature="F-2")
        self.assertEqual(self.llm.requested[:2], ["index.html", "index.html"])

    # Protection of earlier features

    def test_lost_test_id_is_restored_or_fails(self):
        before = self.first()
        bad = file_answer("index.html", INDEX_2.replace(' data-testid="category-filter"', ""))
        files = self.run_turn(TURN_2, {"index.html": [bad]}, files=before, feature="F-2")
        self.assertIn('removed the existing data-testid="category-filter" from the page index.html', self.llm.prompts[1])
        self.assertIn("category-filter", content_of(files, "index.html"))
        error = self.fails("category-filter", TURN_2, {"index.html": [bad, bad]}, files=before, feature="F-2")
        self.assertEqual(error.failed_path, "index.html")
        self.assertEqual(content_of(before, "index.html"), INDEX_1)

    def test_lost_function_id_style_or_content_gets_a_retry(self):
        before = self.first()
        cases = {
            "store.js": (STORE.replace("loadProducts", "readProducts"), "removed the function loadProducts()"),
            "index.html": (INDEX_2.replace('id="list"', 'id="rows"'), "removed the element id 'list'"),
            "style.css": (".nav { color: var(--main); }" + " " * 60, "removed the styles of classes that are still used: row"),
        }
        for path, (content, message) in cases.items():
            with self.subTest(path=path):
                self.run_turn(TURN_2, {path: [file_answer(path, content)]}, files=before, feature="F-2")
                self.assertEqual(self.llm.requested.count(path), 2)
                retry = self.llm.prompts[self.llm.requested.index(path) + 1]
                self.assertIn(message, retry)
        self.assertIn("removed custom properties that are still used: --main", retry)
        self.run_turn(TURN_2, {"catalog.js": [file_answer("catalog.js", CATALOG[:120] + "\n// 'product-item'")]},
                      files=before, feature="F-2")
        self.assertIn("much shorter", self.llm.prompts[self.llm.requested.index("catalog.js") + 1])

    def test_no_change_in_the_retry_keeps_the_new_code(self):
        new = CATALOG + "\nfunction added() { document.getElementById('maybe'); }"
        special = {"catalog.js": [file_answer("catalog.js", new), no_change("catalog.js")]}
        before = self.first()
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            files = self.run_turn(TURN_2, special, files=before, feature="F-2")
        self.assertEqual(content_of(files, "catalog.js"), new)
        self.assertEqual(self.llm.requested.count("catalog.js"), 2)
        self.assertIn("'maybe'", logs.output[0])

    def test_no_change_in_the_retry_falls_back_to_a_valid_existing_file(self):
        broken = CATALOG.replace("'product-item'", "'item'") + "\n// more"
        special = {"catalog.js": [file_answer("catalog.js", broken), no_change("catalog.js")]}
        before = self.first()
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            files = self.run_turn(TURN_2, special, files=before, feature="F-2")
        self.assertEqual(content_of(files, "catalog.js"), CATALOG)
        self.assertIn("rejected version is dropped", logs.output[0])
        self.assertIn('data-testid="product-item"', logs.output[0])

    def test_no_change_in_the_retry_fails_if_the_existing_file_is_not_enough(self):
        before = self.first()  # index.html has no navigation yet, which F-2 requires
        snapshot = copy.deepcopy(before)
        broken = INDEX_2.replace(' data-testid="category-filter"', "")
        special = {"index.html": [file_answer("index.html", broken), no_change("index.html")]}
        error = self.fails("index.html: output was still invalid", TURN_2, special, files=before, feature="F-2")
        self.assertEqual(error.failed_path, "index.html")
        self.assertEqual(self.llm.requested, ["index.html", "index.html"])
        self.assertEqual(before, snapshot)

    def test_known_unconfirmed_finding_costs_no_retry_in_every_turn(self):
        before = [dict(f, content=f["content"] + "\ndocument.getElementById('maybe');") if f["path"] == "catalog.js" else f
                  for f in self.first()]
        contents = [dict(f, content=content_of(before, f["path"]) + "\n// more") if f["path"] == "catalog.js" else f for f in TURN_2]
        self.run_turn(contents, files=before, feature="F-2")
        self.assertEqual(self.llm.requested.count("catalog.js"), 1)

    def test_error_keeps_the_previous_files(self):
        before = self.first()
        snapshot = copy.deepcopy(before)
        error = self.fails("HTTP 429", TURN_2, {"admin.js": [LLMRequestError("HTTP 429")]}, files=before, feature="F-2")
        self.assertEqual(before, snapshot)
        self.assertEqual(self.llm.requested.count("admin.js"), 1)
        self.assertEqual(error.failed_path, "admin.js")

    def test_token_limit_uses_the_one_retry_of_the_file(self):
        before, cut = self.first(), LLMTruncatedResponseError("limit")
        self.run_turn(TURN_2, {"admin.html": [cut]}, files=before, feature="F-2")
        self.assertEqual(self.llm.requested.count("admin.html"), 2)
        error = self.fails("cut off", TURN_2, {"admin.html": [cut, cut]}, files=before, feature="F-2")
        self.assertEqual(self.llm.requested.count("admin.html"), 2)
        self.assertEqual(error.failed_path, "admin.html")


class TestStylesheetDecision(CatalogBase):
    """The stylesheet is not only offered when new classes appear."""

    def setUp(self):
        super().setUp()
        self.requirements["features"] = [{"id": "F-1", "title": "All", "criteria": ["AC-1", "AC-2", "AC-3", "AC-5"]},
                                         {"id": "F-2", "title": "Polish", "criteria": ["AC-4"]}]
        self.before = self.run_turn(TURN_2, files=[], feature="F-1")
        self.same = {p: [no_change(p)] for p in ("index.html", "admin.html", "store.js", "catalog.js", "admin.js")}

    def test_asked_after_a_change_without_new_classes(self):
        self.same["admin.js"] = [file_answer("admin.js", content_of(TURN_2, "admin.js") + "\nsave.disabled = true;")]
        css = CSS_2 + "\nbutton:disabled { opacity: .5; }"
        contents = [f for f in TURN_2 if f["path"] != "style.css"] + app(style_css=css)
        files = self.run_turn(contents, self.same, files=self.before, feature="F-2")
        self.assertEqual(self.llm.requested, ["admin.html", "store.js", "admin.js", "style.css"])
        self.assertEqual(content_of(files, "style.css"), css)
        prompt = self.prompt("style.css")
        for part in ("adapt existing components where the criteria of this feature change their appearance", "Keep the existing design",
                     "Used classes without a rule so far: none", "attributes it sets: disabled", CSS_2, "NO CHANGE style.css"):
            self.assertIn(part, prompt)

    def test_asked_for_a_visual_criterion_even_if_no_other_file_changes(self):
        self.architecture["design"]["criteria_coverage"]["AC-4"] = []
        self.same["style.css"] = [no_change("style.css")]
        files = self.run_turn([], self.same, files=self.before, feature="F-2")
        self.assertEqual(self.llm.requested[-1], "style.css")
        self.assertEqual(files, self.before)

    def test_skipped_when_nothing_it_serves_changed(self):
        self.assertEqual(self.run_turn([], self.same, files=self.before, feature="F-2"), self.before)
        self.assertNotIn("style.css", self.llm.requested)

    def test_second_stylesheet_still_continues_the_design(self):
        self.architecture["files"].append({"path": "admin.css", "purpose": "Admin styles", "depends_on": ["admin.html"]})
        linked = ADMIN.replace(HEAD, HEAD + '<link rel="stylesheet" href="admin.css">')
        self.run_turn(app(admin_html=linked, admin_css=".form { gap: 1rem }"),
                      {p: a for p, a in self.same.items() if p != "admin.html"} | {"style.css": [no_change("style.css")]},
                      files=self.before, feature="F-2")
        self.assertNotIn("<<<NO CHANGE", self.prompt("admin.html"))  # it has to load the new stylesheet
        self.assertIn("Continue this design", self.prompt("admin.css"))
        self.assertIn("--main: #123456", self.prompt("admin.css"))


class TestUnclearCoverage(CatalogBase):
    def test_without_coverage_all_code_files_are_offered(self):
        del self.architecture["design"]["criteria_coverage"]
        files = self.run_turn(TURN_2, files=[], feature="F-1")
        self.assertEqual(len(files), 6)
        plan = make_plan(self.requirements, self.architecture, files, "F-1")
        self.assertEqual(plan.required, [])  # nothing can be demanded yet ...
        plan = make_plan(self.requirements, self.architecture, files, "F-2")
        self.assertEqual(plan.required, list(self.architecture["test_ids"].values()))  # ... but at the end

    def test_shared_ids_next_to_page_ids_do_not_pull_in_other_pages(self):
        self.architecture["design"]["criteria_coverage"]["AC-1"].append("nav-admin")
        plan = make_plan(self.requirements, self.architecture, None, "F-1")
        self.assertNotIn("admin.html", plan.targets)
        self.requirements["features"] = [{"id": "F-1", "title": "Navigation", "criteria": ["AC-5"]},
                                         {"id": "F-2", "title": "Rest", "criteria": ["AC-1", "AC-2", "AC-3", "AC-4"]}]
        plan = make_plan(self.requirements, self.architecture, None, "F-1")
        self.assertEqual(plan.targets[:2], ["index.html", "admin.html"])  # only shared ids: about all these pages


class TestInvalidFeatureInput(CatalogBase):
    def rejected(self, part, **kwargs):
        self.fails(part, TURN_2, **kwargs)
        self.assertEqual(self.llm.prompts, [])

    def test_features(self):
        for feature in ("F-9", "", 1, ["F-1"], {"id": "F-1"}):
            with self.subTest(feature=feature):
                self.rejected("feature", files=TURN_1, feature=feature)
        self.rejected("not the first one", feature="F-2")
        self.rejected("not the first one", files=[], feature="F-2")
        self.rejected("without a feature", files=TURN_1)

    def test_requirements(self):
        good = self.requirements["features"]
        for features, part in (([], "features is empty"), (None, "features is empty"), (["F-1"], "features[0].id"),
                               ([dict(good[0], criteria=[])], "features[0].criteria"),
                               ([dict(good[0], criteria=["AC-99"])], "unknown acceptance criteria"),
                               ([good[0], good[0]], "twice")):
            with self.subTest(features=features):
                self.requirements["features"] = features
                self.rejected(part, feature="F-1")

    def test_files(self):
        ok = {"path": "index.html", "content": "<p>"}
        for files, part in (("x", "must be a list"), (["x"], "files[0].path"), ([{"path": "index.html"}], "files[0].content"),
                            ([dict(ok, content=" ")], "files[0].content"), ([ok, ok], "twice"),
                            ([dict(ok, path="old.html")], "architecture must stay the same"),
                            ([dict(ok, path="../x.html")], "path traversal"), ([dict(ok, content="\ud800")], "UTF-8")):
            with self.subTest(files=files):
                self.rejected(part, files=files, feature="F-2")

    def test_new_parameters_are_keyword_only(self):
        with self.assertRaises(TypeError):
            DeveloperAgent(FileLLM(TURN_2)).run(self.requirements, self.architecture, [], "F-1")


class TestMissingStyles(CatalogBase):
    """Elements and states that scripts create, but no stylesheet styles."""
    SCRIPT = CATALOG + """
const card = document.createElement('article');
card.className = 'card';
card.classList.toggle('chosen', view === 'all');
document.body.append(card);"""
    STYLED = CSS_2 + "\n.card { padding: 1rem; }\n.chosen { outline: 2px solid; }"

    def setUp(self):
        super().setUp()
        self.requirements["features"] = [{"id": "F-1", "title": "All", "criteria": ["AC-1", "AC-2", "AC-3", "AC-5"]},
                                         {"id": "F-2", "title": "Polish", "criteria": ["AC-4"]}]
        self.same = {p: [no_change(p)] for p in ("index.html", "admin.html", "store.js", "catalog.js", "admin.js")}
        self.before = [dict(f, content=self.SCRIPT) if f["path"] == "catalog.js" else f for f in self.run_turn(
            TURN_2, files=[], feature="F-1")]  # e.g. a revision added the element; its stylesheet was not asked

    def polish(self, *css, before=None):
        return self.run_turn([], {**self.same, "style.css": list(css)}, files=before or self.before, feature="F-2")

    def test_offered_although_no_other_file_changed(self):
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            files = self.polish(file_answer("style.css", self.STYLED))
        self.assertEqual(content_of(files, "style.css"), self.STYLED)
        self.assertEqual(self.llm.requested.count("style.css"), 1)
        self.assertIn("no stylesheet styles them yet: article.card.", self.prompt("style.css").replace(", .chosen", ""))

    def test_no_change_is_questioned_once_and_then_accepted(self):
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            files = self.polish(no_change("style.css"), no_change("style.css"))
        self.assertEqual(files, self.before)
        self.assertEqual(self.llm.requested.count("style.css"), 2)
        self.assertIn("No stylesheet styles article.card", self.llm.prompts[-1])
        self.assertIn("existing file kept with 2 unconfirmed finding(s)", logs.output[0])

    def test_questioned_no_change_can_still_add_the_rules(self):
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            files = self.polish(no_change("style.css"), file_answer("style.css", self.STYLED))
        self.assertEqual(content_of(files, "style.css"), self.STYLED)

    def test_gap_of_the_previous_version_is_not_filtered(self):
        still = file_answer("style.css", CSS_2 + "\n.other { gap: 1px; }")
        files = self.polish(still, file_answer("style.css", self.STYLED))
        self.assertEqual(content_of(files, "style.css"), self.STYLED)
        with self.assertLogs("agents.file_generation", "WARNING"):
            self.polish(still, still)  # never an error
        self.assertEqual(self.llm.requested.count("style.css"), 2)

    def test_version_that_loses_styles_is_not_preferred(self):
        only_new = file_answer("style.css", ":root { --main: #123456; }\n.card { padding: 1rem; }\n.chosen { gap: 1px; }")
        with self.assertLogs("agents.file_generation", "WARNING"):
            files = self.polish(no_change("style.css"), only_new)
        self.assertEqual(files, self.before)

    def test_first_stylesheet_of_an_app_is_checked_too(self):
        self.requirements.pop("features")
        contents = [dict(f, content=self.SCRIPT) if f["path"] == "catalog.js" else f for f in TURN_2]
        self.run_turn(contents[:2] + contents[3:], {"style.css": [file_answer("style.css", CSS_2), file_answer("style.css", self.STYLED)]})
        self.assertEqual(self.llm.requested.count("style.css"), 2)

    def test_styled_app_costs_no_extra_call(self):
        before = [dict(f, content=self.STYLED) if f["path"] == "style.css" else f for f in self.before]
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            self.assertEqual(self.polish(before=before), before)
        self.assertNotIn("style.css", self.llm.requested)

    def test_rule_of_another_component_with_the_same_state_is_not_enough(self):
        script = CATALOG + ("\nconst entry = document.createElement('div');\nentry.className = `entry ${ok ? 'good' : 'bad'}`;"
                            "\ndocument.body.append(entry);")
        sheet = CSS_2 + "\n.total.good { color: green; }\n.total.bad { color: red; }"
        before = [dict(f, content={"catalog.js": script, "style.css": sheet}.get(f["path"], f["content"])) for f in self.before]
        with self.assertLogs("agents.file_generation", "WARNING") as logs:
            files = self.polish(no_change("style.css"), no_change("style.css"), before=before)
        self.assertEqual(files, before)  # still no error and no third call
        self.assertEqual(self.llm.requested.count("style.css"), 2)
        self.assertIn("No stylesheet styles div.entry.good.bad", self.llm.prompts[-1])
        self.assertIn("existing file kept with 1 unconfirmed finding(s)", logs.output[0])
        fixed = sheet + "\n.entry { padding: 1rem; }"
        with self.assertNoLogs("agents.file_generation", "WARNING"):
            files = self.polish(file_answer("style.css", fixed), before=before)
        self.assertEqual(content_of(files, "style.css"), fixed)
        self.assertEqual(self.llm.requested.count("style.css"), 1)

    def two_sheets(self, base, extra):
        """The same app with a second stylesheet on index.html, which is written after style.css."""
        self.architecture["files"].append({"path": "cards.css", "purpose": "Cards", "depends_on": ["index.html", "style.css"]})
        link = HEAD + '<link rel="stylesheet" href="cards.css">'
        return [dict(f, content={"index.html": f["content"].replace(HEAD, link), "style.css": base}.get(f["path"], f["content"]))
                for f in self.before] + [{"path": "cards.css", "content": extra}]

    def test_rule_in_another_stylesheet_is_enough(self):
        rules = ".card { padding: 1rem; }\n.chosen { gap: 1px; }"
        for base, extra in ((CSS_2 + rules, ".x { gap: 1px; }"), (CSS_2, rules)):
            with self.subTest(extra=extra):
                before = self.two_sheets(base, extra)
                self.assertEqual(self.polish(before=before), before)
                self.assertFalse([p for p in self.llm.requested if p.endswith(".css")])
                self.architecture["files"].pop()

    def test_only_one_stylesheet_is_asked(self):
        before = self.two_sheets(CSS_2, ".x { gap: 1px; }")
        self.same["cards.css"] = [no_change("cards.css")] * 2
        with self.assertLogs("agents.file_generation", "WARNING"):
            self.assertEqual(self.polish(before=before), before)
        self.assertEqual([p for p in self.llm.requested if p.endswith(".css")], ["cards.css", "cards.css"])

    def test_stylesheet_of_another_page_is_not_asked(self):
        self.architecture["files"].append({"path": "admin.css", "purpose": "Admin", "depends_on": ["admin.html"]})
        link = HEAD + '<link rel="stylesheet" href="admin.css">'
        before = [dict(f, content=f["content"].replace(HEAD, link)) if f["path"] == "admin.html" else f for f in self.before] \
            + [{"path": "admin.css", "content": ".form { gap: 1rem; }"}]
        self.polish(file_answer("style.css", self.STYLED), before=before)
        self.assertEqual([p for p in self.llm.requested if p.endswith(".css")], ["style.css"])


if __name__ == "__main__":
    unittest.main()
