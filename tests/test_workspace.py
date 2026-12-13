
import io
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from core.export import create_zip
from core.workspace import save_files


class TestMultiPageWorkspace(unittest.TestCase):
    """Tests for multi-file and multi-page workspace support."""

    def test_save_multiple_pages_and_assets(self):
        """Save multiple HTML pages, CSS and JavaScript files."""

        files = [
            {
                "path": "index.html",
                "content": "<h1>Home</h1>",
            },
            {
                "path": "pages/about.html",
                "content": "<h1>About</h1>",
            },
            {
                "path": "pages/contact.html",
                "content": "<h1>Contact</h1>",
            },
            {
                "path": "assets/css/style.css",
                "content": "body { color: blue; }",
            },
            {
                "path": "assets/js/app.js",
                "content": "console.log('Hello');",
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            saved_paths = save_files(files, temp_dir)

            self.assertEqual(len(saved_paths), 5)

            for file in files:
                path = Path(temp_dir) / file["path"]

                self.assertTrue(path.is_file())
                self.assertEqual(
                    path.read_text(encoding="utf-8"),
                    file["content"],
                )

            self.assertEqual(len(set(saved_paths)), 5)

    def test_reject_duplicate_file_paths(self):
        """Reject duplicate paths with different separators."""

        files = [
            {
                "path": "pages/about.html",
                "content": "<h1>First</h1>",
            },
            {
                "path": "pages\\about.html",
                "content": "<h1>Second</h1>",
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            with self.assertRaises(ValueError):
                save_files(files, temp_dir)

            self.assertFalse(
                (Path(temp_dir) / "pages" / "about.html").exists()
            )

    def test_multi_page_workspace_zip_export(self):
        """Preserve multi-page folder structure in ZIP export."""

        files = [
            {
                "path": "index.html",
                "content": "<h1>Home</h1>",
            },
            {
                "path": "pages/about.html",
                "content": "<h1>About</h1>",
            },
            {
                "path": "pages/contact.html",
                "content": "<h1>Contact</h1>",
            },
            {
                "path": "assets/css/style.css",
                "content": "body { color: blue; }",
            },
            {
                "path": "assets/js/app.js",
                "content": "console.log('Hello');",
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            save_files(files, temp_dir)

            zip_data = create_zip(temp_dir)

            self.assertIsInstance(zip_data, bytes)

            with ZipFile(io.BytesIO(zip_data)) as archive:
                expected_paths = {
                    file["path"] for file in files
                }

                self.assertEqual(
                    set(archive.namelist()),
                    expected_paths,
                )

                for file in files:
                    self.assertEqual(
                        archive.read(file["path"]).decode("utf-8"),
                        file["content"],
                    )


if __name__ == "__main__":
    unittest.main()
