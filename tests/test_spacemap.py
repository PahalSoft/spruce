import tempfile
import unittest
from pathlib import Path

from spruce.spacemap import SMALL_FILE, folder_label, scan_tree, squarify, visible_children


class TestSquarify(unittest.TestCase):
    def test_areas_and_bounds(self):
        sizes = [500, 300, 120, 50, 20, 10]
        rects = squarify(sizes, 0, 0, 400, 300)
        self.assertEqual(len(rects), len(sizes))
        total = 400 * 300
        for s, (x, y, w, h) in zip(sizes, rects):
            self.assertAlmostEqual(w * h, s / sum(sizes) * total, places=3)
            self.assertGreaterEqual(x, -1e-6)
            self.assertGreaterEqual(y, -1e-6)
            self.assertLessEqual(x + w, 400 + 1e-6)
            self.assertLessEqual(y + h, 300 + 1e-6)

    def test_empty_and_zero(self):
        self.assertEqual(squarify([], 0, 0, 10, 10), [])
        self.assertEqual(squarify([0, 0], 0, 0, 10, 10), [(0, 0, 0.0, 0.0)] * 2)


class TestScanTree(unittest.TestCase):
    def test_sizes_and_grouping(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "big").mkdir()
            (root / "big" / "huge.bin").write_bytes(b"x" * (SMALL_FILE * 3))
            for i in range(5):
                (root / f"small{i}.txt").write_bytes(b"x" * 100)
            tree = scan_tree(str(root))
            self.assertEqual(tree.children[0].name, "big")
            self.assertEqual(tree.size, sum(c.size for c in tree.children))
            groups = [c for c in tree.children if c.group]
            self.assertEqual(len(groups), 1)
            self.assertIn("5 small files", groups[0].name)
            self.assertEqual(tree.children[0].children[0].name, "huge.bin")

    def test_visible_children_merges_tail(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.bin").write_bytes(b"x" * (SMALL_FILE * 50))
            for i in range(80):
                (root / f"f{i}.bin").write_bytes(b"x" * SMALL_FILE)
            tree = scan_tree(str(root))
            kids = visible_children(tree)
            self.assertLessEqual(len(kids), 61)
            self.assertEqual(sum(k.size for k in kids), tree.size)


class TestFolderLabel(unittest.TestCase):
    def test_labels(self):
        home = str(Path.home())
        self.assertEqual(folder_label(home), "Home folder")
        self.assertEqual(folder_label(home + "/Documents/spruce"), "~/Documents/spruce")
        self.assertEqual(folder_label("/var/log"), "/var/log")
        self.assertEqual(folder_label(home + "-other/x"), home + "-other/x", "only real subfolders get ~")


if __name__ == "__main__":
    unittest.main()
