"""Space Map page: navigation, selection and removal. Needs a display (no window is shown)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

HAS_DISPLAY = bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")) and Gtk.init_check()


def wait_until(check, timeout=10):
    ctx = GLib.MainContext.default()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        while ctx.pending():
            ctx.iteration(False)
        if check():
            return True
        time.sleep(0.02)
    return False


@unittest.skipUnless(HAS_DISPLAY, "needs a display")
class TestSpaceLensPage(unittest.TestCase):
    def setUp(self):
        Adw.init()
        from spruce import spacemap
        from spruce.sizescan import SMALL_FILE, scan_tree
        self.spacemap = spacemap
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        for name, mb in (("big", 30), ("medium", 20), ("small", 10)):
            d = root / name
            d.mkdir()
            (d / "data.bin").write_bytes(b"x" * SMALL_FILE * mb)
        (root / "loose.bin").write_bytes(b"x" * SMALL_FILE * 5)
        self.page = spacemap.SpaceMapPage(Adw.ToastOverlay())
        # the scanned folder isn't in your home, so let everything in it count as removable
        self.patch = mock.patch.object(spacemap.spacelens, "protected_reason", lambda n: None)
        self.patch.start()
        self.page.set_tree(scan_tree(str(root)))

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def child(self, name, node=None):
        return next(c for c in (node or self.page.root).children if c.name == name)

    def test_back_forward_and_up(self):
        p = self.page
        big = self.child("big")
        p.show_node(big)
        self.assertIs(p.current, big)
        self.assertTrue(p.back_btn.get_sensitive())
        p.go_back()
        self.assertIs(p.current, p.root)
        self.assertTrue(p.fwd_btn.get_sensitive())
        p.go_forward()
        self.assertIs(p.current, big)
        p.up_btn.emit("clicked")
        self.assertIs(p.current, p.root)
        self.assertFalse(p.fwd_btn.get_sensitive(), "going somewhere new clears Forward")

    def test_selection_totals_and_select_menu(self):
        p = self.page
        self.assertEqual(p.sel_label.get_label(), "No items selected")
        self.assertFalse(p.review_btn.get_sensitive())
        p.set_selected(self.child("big"), True)
        self.assertIn("1 item selected", p.sel_label.get_label())
        self.assertEqual(p.select_btn.get_label(), "Select: Some")
        p.select_all(True)
        self.assertEqual(p.select_btn.get_label(), "Select: All")
        self.assertIn("4 items selected", p.sel_label.get_label())
        # something inside an already selected folder doesn't count twice
        p.set_selected(self.child("data.bin", self.child("big")), True)
        self.assertIn("4 items selected", p.sel_label.get_label())
        p.select_all(False)
        self.assertIn("1 item selected", p.sel_label.get_label())     # data.bin, chosen in another folder
        self.assertTrue(p.review_btn.get_sensitive())

    def test_bubbles_and_other_items(self):
        p = self.page
        with mock.patch.object(self.spacemap.spacelens, "TOP_ITEMS", 2), \
                mock.patch("spruce.spacelens.split_items",
                           lambda n, top=2: ([c for c in n.children if c.size][:2],
                                             [c for c in n.children if c.size][2:])):
            p.refresh()
            names = [n.name for n, _c in p.bubbles.items]
            self.assertEqual(names[:2], ["big", "medium"])
            self.assertEqual(names[-1], self.spacemap.OTHER)
            p.bubbles.emit("show-rest")
            self.assertTrue(p.show_rest)

    def test_removing_moves_to_trash_and_updates_the_map(self):
        p = self.page
        big, small = self.child("big"), self.child("small")
        before = p.root.size

        def fake_trash(paths):            # stands in for the real Trash: just remove them
            import shutil
            for path in paths:
                shutil.rmtree(path)
            return len(paths), []
        p.show_node(big)
        p.set_selected(big, True)
        p.set_selected(small, True)
        with mock.patch.object(self.spacemap.files, "move_to_trash", fake_trash):
            p._remove(self.spacemap.spacelens.effective_selection(p.selected))
            self.assertTrue(wait_until(lambda: p.root.size < before))
        self.assertEqual(p.root.size, before - big.size - small.size)
        self.assertNotIn("big", [c.name for c in p.root.children])
        self.assertIs(p.current, p.root, "the open folder was removed, so the page steps out of it")
        self.assertEqual(p.sel_label.get_label(), "No items selected")

    def test_protected_rows_have_no_checkbox(self):
        self.patch.stop()
        try:
            self.page.refresh()          # nothing here is in your home, so every row is protected
            row = self.page.list.get_row_at_index(0)
            widgets, stack = [], [row]
            while stack:
                w = stack.pop()
                widgets.append(w)
                c = w.get_first_child()
                while c:
                    stack.append(c)
                    c = c.get_next_sibling()
            self.assertFalse(any(isinstance(w, Gtk.CheckButton) for w in widgets))
            self.assertTrue(any(isinstance(w, Gtk.MenuButton) for w in widgets))
        finally:
            self.patch.start()


if __name__ == "__main__":
    unittest.main()
