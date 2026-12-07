"""Browser checks for the "Daylight" to-do example in examples/developer/todo/.

REAL BROWSER, NO LLM: the before/after apps (produced by the mock flow in
tests/test_developer_revision_flow.py) are served over loopback HTTP and opened in
headless Chromium with Playwright.
The tests check that the summary counters, progress ring and date follow the real task
state, that the intended bugs (before) and their fixes (after) behave as reported, and
that the layout works at 320px, 768px and 1440px. Skipped when Playwright is missing.
"""

import datetime
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

try:
    from playwright.sync_api import sync_playwright
    _HAS_PLAYWRIGHT = True
except ImportError:  # pragma: no cover - depends on the environment
    _HAS_PLAYWRIGHT = False

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "developer" / "todo"

MINT = "rgb(221, 243, 232)"   # #DDF3E8
CREAM = "rgb(245, 235, 221)"  # #F5EBDD

STATS_JS = """() => ({
    total: document.getElementById('stat-total').textContent,
    completed: document.getElementById('stat-completed').textContent,
    remaining: document.getElementById('stat-remaining').textContent,
    percent: document.getElementById('progress-value').textContent,
    aria: document.getElementById('progress-ring').getAttribute('aria-valuenow'),
    offset: getComputedStyle(document.getElementById('progress-fill')).strokeDashoffset,
    note: document.getElementById('progress-note').textContent,
})"""


def expected_stats(total, completed):
    percent = round(completed * 100 / total) if total else 0
    return {
        "total": str(total), "completed": str(completed), "remaining": str(total - completed),
        "percent": f"{percent}%", "aria": str(percent), "offset": f"{100 - percent}px",
        "note": f"{completed} of {total} tasks done",
    }


@unittest.skipUnless(_HAS_PLAYWRIGHT, "playwright is not installed")
class _BrowserBase(unittest.TestCase):
    version = None  # "before" or "after"

    @classmethod
    def setUpClass(cls):
        handler = partial(SimpleHTTPRequestHandler, directory=str(EXAMPLE))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.addClassCleanup(server.server_close)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(thread.join)
        cls.addClassCleanup(server.shutdown)
        cls.base_url = f"http://127.0.0.1:{server.server_port}"

        cls._playwright = sync_playwright().start()
        cls.addClassCleanup(cls._playwright.stop)
        cls.browser = cls._playwright.chromium.launch()
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        # A fresh context per test gives each test its own empty localStorage.
        self.context = self.browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
        self.addCleanup(self.context.close)
        self.page = self.context.new_page()
        self.page_errors = []
        self.page.on("pageerror", lambda exc: self.page_errors.append(str(exc)))
        self.page.goto(f"{self.base_url}/{self.version}/index.html")

    def tearDown(self):
        self.assertEqual(self.page_errors, [], "JavaScript errors on the page")

    def add(self, text):
        self.page.get_by_test_id("todo-input").fill(text)
        self.page.get_by_test_id("add-btn").click()

    def item(self, index):
        return self.page.locator("#todo-list li").nth(index)

    def stats(self):
        return self.page.evaluate(STATS_JS)

    def box(self, selector):
        return self.page.locator(selector).bounding_box()


class _SharedChecks:
    """Checks that hold for both versions: design, indicators and layout."""

    def test_initial_state(self):
        self.assertEqual(self.stats(), expected_stats(0, 0))
        self.assertEqual(self.page.locator("#todo-list li").count(), 0)
        self.assertEqual(self.page.locator(".brand-name").text_content(), "daylight.")
        self.assertEqual(self.page.locator("h1").text_content(), "Make today count.")
        self.assertIn("Small steps, big things.", self.page.locator(".motivation-card").text_content())
        self.assertIn("DevCrew AI", self.page.locator("footer").text_content())

    def test_date_shows_today(self):
        now = datetime.datetime.now()
        self.assertEqual(self.page.locator("#today-date").text_content(),
                         f"{now:%A}, {now:%B} {now.day}, {now.year}")

    def test_counters_and_progress_follow_tasks(self):
        for text in ("Plan the week", "Water the plants", "Read 20 pages"):
            self.add(text)
        self.assertEqual(self.stats(), expected_stats(3, 0))

        self.item(0).get_by_role("checkbox").check()
        self.assertEqual(self.stats(), expected_stats(3, 1))
        self.item(1).get_by_role("checkbox").check()
        self.assertEqual(self.stats(), expected_stats(3, 2))
        self.item(1).get_by_role("checkbox").uncheck()
        self.assertEqual(self.stats(), expected_stats(3, 1))

        self.item(0).get_by_role("button", name="Delete").click()  # deletes the completed task
        self.assertEqual(self.stats(), expected_stats(2, 0))
        self.item(0).get_by_role("checkbox").check()
        self.item(1).get_by_role("checkbox").check()
        self.assertEqual(self.stats(), expected_stats(2, 2))

    def test_completed_and_open_task_styles(self):
        self.add("Done task")
        self.add("Open task")
        self.item(0).get_by_role("checkbox").check()
        done, open_ = self.item(0), self.item(1)
        self.assertEqual(done.get_attribute("class"), "done")
        self.assertEqual(done.evaluate("el => getComputedStyle(el).backgroundColor"), MINT)
        self.assertIn("line-through",
                      done.locator("span").evaluate("el => getComputedStyle(el).textDecorationLine"))
        self.assertEqual(open_.evaluate("el => getComputedStyle(el).backgroundColor"), CREAM)
        self.assertEqual(self.page.evaluate("getComputedStyle(document.body).backgroundColor"), MINT)

    def test_keyboard_focus_is_visible(self):
        self.page.get_by_test_id("todo-input").focus()
        self.page.keyboard.press("Tab")
        outline = self.page.get_by_test_id("add-btn").evaluate("el => getComputedStyle(el).outlineStyle")
        self.assertEqual(outline, "solid")

    def saved_ids(self):
        return self.page.evaluate("JSON.parse(localStorage.getItem('todo.tasks') || '[]').map((t) => t.id)")

    def task_texts(self):
        return self.page.locator("#todo-list li span").all_text_contents()

    def test_same_millisecond_tasks_are_independent(self):
        self.page.evaluate("Date.now = () => 1767225600000")  # every task gets the same timestamp
        for text in ("First", "Second", "Third"):
            self.add(text)
        self.assertEqual(self.saved_ids(), ["1767225600000", "1767225600000-1", "1767225600000-2"])

        self.item(0).get_by_role("button", name="Delete").click()
        self.assertEqual(self.task_texts(), ["Second", "Third"])
        self.assertEqual(self.saved_ids(), ["1767225600000-1", "1767225600000-2"])
        self.assertEqual(self.stats(), expected_stats(2, 0))

        self.item(0).get_by_role("checkbox").check()  # toggling one task leaves the other alone
        self.assertFalse(self.item(1).get_by_role("checkbox").is_checked())
        self.add("Fourth")  # a freed id is not reused while another task still has it
        self.assertEqual(len(set(self.saved_ids())), 3)

    def check_layout(self, width):
        self.page.set_viewport_size({"width": width, "height": 900})
        self.add("A very long task name that should wrap nicely instead of pushing the layout sideways " * 2)
        self.add("Short task")
        overflow = self.page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        self.assertLessEqual(overflow, 0, f"horizontal scroll at {width}px")
        return {name: self.box(sel) for name, sel in (
            ("total", ".stat-total"), ("done", ".stat-done"), ("left", ".stat-left"),
            ("tasks", ".tasks-card"), ("progress", ".progress-card"), ("motivation", ".motivation-card"))}

    def test_layout_desktop_1440(self):
        b = self.check_layout(1440)
        self.assertEqual(b["total"]["y"], b["done"]["y"])           # stats in one row
        self.assertEqual(b["done"]["y"], b["left"]["y"])
        self.assertGreater(b["total"]["width"], b["done"]["width"])  # asymmetric bento row
        self.assertGreater(b["progress"]["x"], b["tasks"]["x"] + b["tasks"]["width"] - 1)  # side column
        self.assertGreater(b["tasks"]["width"], b["progress"]["width"])
        self.assertGreater(b["motivation"]["y"], b["progress"]["y"])
        self.assertLessEqual(self.box(".page")["width"], 1240)

    def test_layout_tablet_768(self):
        b = self.check_layout(768)
        self.assertEqual(b["total"]["y"], b["left"]["y"])            # stats still in one row
        self.assertGreaterEqual(b["progress"]["y"], b["tasks"]["y"] + b["tasks"]["height"])  # stacked
        self.assertEqual(b["progress"]["y"], b["motivation"]["y"])   # side cards side by side

    def test_layout_mobile_320(self):
        b = self.check_layout(320)
        self.assertGreater(b["done"]["y"], b["total"]["y"])          # stats stacked
        self.assertGreater(b["left"]["y"], b["done"]["y"])
        self.assertGreaterEqual(b["progress"]["y"], b["tasks"]["y"] + b["tasks"]["height"])
        self.assertGreaterEqual(b["motivation"]["y"], b["progress"]["y"] + b["progress"]["height"])


class TestBeforeExample(_SharedChecks, _BrowserBase):
    """Developer output: the reported bugs are still there, and the indicators show the real state."""

    version = "before"

    def test_empty_input_is_added_and_counted(self):  # TC-2
        self.add("   ")
        self.assertEqual(self.page.locator("#todo-list li").count(), 1)
        self.assertEqual(self.stats(), expected_stats(1, 0))

    def test_delete_button_has_no_test_id(self):  # TC-4
        self.add("Task")
        self.assertEqual(self.page.get_by_test_id("delete-btn").count(), 0)

    def test_tasks_not_loaded_after_reload(self):  # TC-5
        self.add("Task")
        self.page.reload()
        self.assertEqual(self.page.locator("#todo-list li").count(), 0)
        self.assertEqual(self.stats(), expected_stats(0, 0))  # matches the (empty) list shown

    def test_task_text_rendered_as_html(self):  # RV-1
        self.add("<b>bold</b>")
        self.assertEqual(self.item(0).locator("span b").count(), 1)

    def test_input_has_no_label(self):  # RV-2
        self.assertEqual(self.page.locator("label[for='todo-input']").count(), 0)


class TestAfterExample(_SharedChecks, _BrowserBase):
    """Revision output: the reported bugs are fixed and the indicators show the real state."""

    version = "after"

    def test_empty_input_is_ignored(self):  # TC-2
        self.add("   ")
        self.assertEqual(self.page.locator("#todo-list li").count(), 0)
        self.assertEqual(self.stats(), expected_stats(0, 0))

    def test_delete_button_has_test_id(self):  # TC-4
        self.add("Task")
        self.page.get_by_test_id("delete-btn").click()
        self.assertEqual(self.page.get_by_test_id("todo-item").count(), 0)
        self.assertEqual(self.stats(), expected_stats(0, 0))

    def test_tasks_and_counters_restored_after_reload(self):  # TC-5
        self.add("First")
        self.add("Second")
        self.item(1).get_by_role("checkbox").check()
        self.page.reload()
        self.assertEqual(self.page.locator("#todo-list li").count(), 2)
        self.assertEqual(self.stats(), expected_stats(2, 1))
        self.assertTrue(self.item(1).get_by_role("checkbox").is_checked())

    def test_task_text_rendered_as_text(self):  # RV-1
        self.add("<b>bold</b>")
        self.assertEqual(self.item(0).locator("span b").count(), 0)
        self.assertEqual(self.item(0).locator("span").text_content(), "<b>bold</b>")

    def test_input_has_label(self):  # RV-2
        self.assertEqual(self.page.get_by_label("New task").get_attribute("data-testid"), "todo-input")

    def test_legacy_saved_tasks_with_duplicate_ids(self):
        # Data saved by the earlier Date.now()-only version: two tasks with the same id.
        self.page.evaluate("""localStorage.setItem('todo.tasks', JSON.stringify([
            {id: '1700000000000', text: 'Legacy A', completed: true},
            {id: '1700000000000', text: 'Legacy B', completed: false},
        ]))""")
        self.page.reload()
        self.assertEqual(self.task_texts(), ["Legacy A", "Legacy B"])
        self.assertEqual(self.stats(), expected_stats(2, 1))

        self.item(0).get_by_role("button", name="Delete").click()
        self.assertEqual(self.task_texts(), ["Legacy B"])
        self.assertEqual(self.saved_ids(), ["1700000000000"])
        self.page.evaluate("Date.now = () => 1700000000000")
        self.add("New")
        self.assertEqual(self.saved_ids(), ["1700000000000", "1700000000000-1"])


if __name__ == "__main__":
    unittest.main()
