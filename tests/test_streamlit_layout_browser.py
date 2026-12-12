"""Browser checks for the responsive layout of the Streamlit interface.

REAL BROWSER, NO LLM: the start screen of app.py is served locally and opened in
headless Chromium. Skipped when Playwright is missing.
"""

import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path
from urllib.request import urlopen

try:
    from playwright.sync_api import sync_playwright
    _HAS_PLAYWRIGHT = True
except ImportError:  # pragma: no cover - depends on the environment
    _HAS_PLAYWRIGHT = False

ROOT = Path(__file__).resolve().parent.parent

LAYOUT_JS = """() => {
    const box = (selector) => document.querySelector(selector).getBoundingClientRect();
    const project = box('.st-key-project_card');
    const pipeline = box('.st-key-pipeline_card');
    const main = document.querySelector('[data-testid="stMain"]');
    return {
        stacked: project.bottom <= pipeline.top,
        sideBySide: project.right <= pipeline.left,
        brokenNames: [...document.querySelectorAll('.dl-agent-name')]
            .filter((el) => el.getBoundingClientRect().height > 1.5 * parseFloat(getComputedStyle(el).lineHeight))
            .map((el) => el.textContent),
        outsideCard: [...document.querySelectorAll('.st-key-pipeline_card .dl-agent')]
            .filter((el) => el.getBoundingClientRect().right > pipeline.right).length,
        overflow: main.scrollWidth - main.clientWidth,
    };
}"""


@unittest.skipUnless(_HAS_PLAYWRIGHT, "playwright is not installed")
class TestStreamlitLayout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.url = f"http://127.0.0.1:{port}"
        server = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", "app.py",
             "--server.headless=true", "--server.address=127.0.0.1", f"--server.port={port}",
             "--server.fileWatcherType=none", "--browser.gatherUsageStats=false"],
            cwd=ROOT, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.addClassCleanup(server.wait)
        cls.addClassCleanup(server.terminate)
        deadline = time.monotonic() + 60
        while True:
            try:
                with urlopen(f"{cls.url}/_stcore/health", timeout=2):
                    break
            except OSError:
                if server.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("The Streamlit server did not start.") from None
                time.sleep(0.5)

        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        browser = playwright.chromium.launch()
        cls.addClassCleanup(browser.close)
        cls.page = browser.new_page(viewport={"width": 1440, "height": 900})
        cls.page.goto(cls.url)
        cls.page.locator(".dl-footer").wait_for(timeout=60000)
        # "Running" is the widest status label, so it leaves the least room for names.
        cls.page.evaluate("document.querySelectorAll('.dl-pill').forEach((el) => { el.textContent = 'Running'; })")

    def layout(self, width):
        self.page.set_viewport_size({"width": width, "height": 900})
        self.page.wait_for_timeout(300)  # let Streamlit apply the new width
        return self.page.evaluate(LAYOUT_JS)

    def test_columns_stack_up_to_960(self):
        for width in (640, 641, 700, 768, 900, 960):
            with self.subTest(width=width):
                layout = self.layout(width)
                self.assertTrue(layout["stacked"])
                self.assertEqual(layout["brokenNames"], [])
                self.assertEqual(layout["outsideCard"], 0)
                self.assertLessEqual(layout["overflow"], 0)

    def test_columns_side_by_side_above_960(self):
        for width in (961, 1024, 1100, 1150, 1151, 1440):
            with self.subTest(width=width):
                layout = self.layout(width)
                self.assertTrue(layout["sideBySide"])
                self.assertEqual(layout["brokenNames"], [])
                self.assertEqual(layout["outsideCard"], 0)
                self.assertLessEqual(layout["overflow"], 0)

    def test_phone_layout(self):
        for width in (320, 360, 380, 381, 390):
            with self.subTest(width=width):
                layout = self.layout(width)
                self.assertTrue(layout["stacked"])
                self.assertEqual(layout["brokenNames"], [])
                self.assertEqual(layout["outsideCard"], 0)
                self.assertLessEqual(layout["overflow"], 0)


if __name__ == "__main__":
    unittest.main()
