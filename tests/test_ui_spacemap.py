"""Space Map location menu: needs a display (no window is shown)."""
import os
import unittest
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

HAS_DISPLAY = bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")) and Gtk.init_check()


class FakeDialog:
    """Stands in for Gtk.FileDialog's result: a chosen folder, or a cancel."""

    def __init__(self, path=None):
        self.path = path

    def select_folder_finish(self, _result):
        if self.path is None:
            raise GLib.Error("Dismissed by user")
        return Gio.File.new_for_path(self.path)


@unittest.skipUnless(HAS_DISPLAY, "needs a display")
class TestLocationMenu(unittest.TestCase):
    def setUp(self):
        Adw.init()
        from spruce.spacemap import SpaceMapPage
        self.page = SpaceMapPage(Adw.ToastOverlay())
        self.opened = 0

        def fake_pick():
            self.opened += 1
        self.page._pick_folder = fake_pick
        self.scanned = []
        self.page.scan_path = lambda path, name="": self.scanned.append(path)

    def items(self):
        m = self.page.model
        return [m.get_string(i) for i in range(m.get_n_items())]

    def choose_item(self):
        self.page.location.set_selected(self.page.model.get_n_items() - 1)

    def test_choosing_a_folder_opens_the_picker_once(self):
        folder = str(Path.home() / "Documents")
        self.choose_item()
        self.assertEqual(self.opened, 1)
        self.page._picked(FakeDialog(folder), None)
        self.assertEqual(self.opened, 1, "the picker must not open again after a folder is chosen")
        self.assertEqual(self.items()[self.page.location.get_selected()], "~/Documents")
        self.assertEqual(self.scanned, [folder])

    def test_second_and_third_folders(self):
        for name in ("Documents", "Downloads", "Documents"):
            self.choose_item()
            self.page._picked(FakeDialog(str(Path.home() / name)), None)
        self.assertEqual(self.opened, 3)
        self.assertEqual(self.items(), ["Home folder", "Whole Ubuntu drive", "~/Documents", "~/Downloads",
                                        "Choose a folder…"])
        self.assertEqual(self.page.location.get_selected(), 2)

    def test_cancel_restores_previous_choice(self):
        self.page._select(1)
        self.choose_item()
        self.page._picked(FakeDialog(None), None)
        self.assertEqual(self.opened, 1)
        self.assertEqual(self.page.location.get_selected(), 1)
        self.assertEqual(self.scanned, [])

    def test_real_picker_is_not_stacked(self):
        from spruce.spacemap import SpaceMapPage
        self.page._pick_folder = SpaceMapPage._pick_folder.__get__(self.page)
        self.page._picker_open = True             # a picker is already showing
        self.page._pick_folder()                  # must return without opening another
        self.assertTrue(self.page._picker_open)


if __name__ == "__main__":
    unittest.main()
