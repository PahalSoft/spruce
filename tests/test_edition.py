"""The Flatpak edition only offers what works inside the sandbox."""
import importlib
import os
import unittest
from unittest import mock

from spruce import edition, engine


def sandboxed(on: bool):
    """Reload spruce.edition as if running inside (or outside) Flatpak."""
    with mock.patch.dict(os.environ, {"SPRUCE_SANDBOXED": "1" if on else "0"}), \
            mock.patch("pathlib.Path.exists", return_value=False):
        return importlib.reload(edition)


class TestEdition(unittest.TestCase):
    def tearDown(self):
        importlib.reload(edition)

    def test_full_edition_keeps_everything(self):
        sandboxed(False)
        self.assertFalse(edition.SANDBOXED)
        self.assertEqual(edition.DISK_PATH, "/")
        ids = {r.id for r in engine.load_rules()}
        self.assertTrue({"apt_cache", "journal", "browser_caches", "docker_images", "thumbnails"} <= ids)
        self.assertTrue(all(edition.page_allowed(k) for k in ("apps", "updates", "protection")))

    def test_sandbox_offers_only_home_folder_items(self):
        sandboxed(True)
        rules = engine.load_rules()
        self.assertTrue(rules)
        for r in rules:
            with self.subTest(rule=r.id):
                self.assertFalse(r.needs_admin)
                self.assertFalse(r.close_apps, "the sandbox can't see whether an app is running")
                self.assertNotEqual(r.kind, "docker_images")
        ids = {r.id for r in rules}
        self.assertIn("thumbnails", ids)
        self.assertIn("trash", ids)
        self.assertNotIn("browser_caches", ids)

    def test_wording_names_ubuntu_only_in_the_full_edition(self):
        sandboxed(False)
        self.assertIn("Ubuntu", edition.DRIVE_LABEL)
        sandboxed(True)
        self.assertNotIn("Ubuntu", edition.DRIVE_LABEL)
        self.assertNotIn("Ubuntu", edition.TAGLINE)

    def test_sandbox_pages_and_disk(self):
        sandboxed(True)
        self.assertEqual(edition.DISK_PATH, os.path.expanduser("~"))
        for key in ("scan", "cleanup", "space", "files", "cloud"):
            self.assertTrue(edition.page_allowed(key), key)
        for key in ("apps", "updates", "performance", "protection"):
            self.assertFalse(edition.page_allowed(key), key)


if __name__ == "__main__":
    unittest.main()
