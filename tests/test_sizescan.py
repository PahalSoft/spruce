import os
import tempfile
import unittest
from pathlib import Path

from spruce import sizescan
from spruce.sizescan import SMALL_FILE, scan_tree


def snapshot(node):
    """Everything that matters about a tree, comparable with ==."""
    return (node.name, node.path, node.size, node.is_dir, node.group,
            [snapshot(c) for c in node.children])


def check_parents(node):
    for c in node.children:
        assert c.parent is node, c.path
        check_parents(c)


class TestParallelScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        # Enough folders at the top for the scan to split into worker processes.
        for i in range(12):
            d = root / f"dir{i:02}"
            for j in range(4):
                sub = d / f"sub{j}" / "deeper"
                sub.mkdir(parents=True)
                (sub / "big.bin").write_bytes(b"x" * (SMALL_FILE * (i + 1)))
                (sub / "small.txt").write_text("hi")
            (d / "note.txt").write_text("small")
        (root / "top.bin").write_bytes(b"x" * (SMALL_FILE * 2))
        cls.root = str(root)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_parallel_matches_single_process(self):
        one = scan_tree(self.root, workers=1)
        many = scan_tree(self.root, workers=4)
        self.assertEqual(snapshot(one), snapshot(many))
        check_parents(many)

    def test_sizes_add_up(self):
        tree = scan_tree(self.root, workers=4)
        big = sum(SMALL_FILE * (i + 1) * 4 for i in range(12)) + SMALL_FILE * 2
        self.assertGreaterEqual(tree.size, big)
        self.assertEqual(tree.size, sum(c.size for c in tree.children))
        self.assertEqual(tree.children[0].name, "dir11")          # biggest first

    def test_progress_and_cancel(self):
        seen = []
        tree = scan_tree(self.root, progress=lambda n, p: seen.append(n), workers=4)
        self.assertIsNotNone(tree)
        calls = iter(range(10**6))
        self.assertIsNone(scan_tree(self.root, cancelled=lambda: next(calls) > 3, workers=4))

    def test_small_folder_skips_processes(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.bin").write_bytes(b"x" * SMALL_FILE)
            started = []
            real = sizescan.multiprocessing.get_context
            sizescan.multiprocessing.get_context = lambda *a: started.append(a) or real(*a)
            try:
                tree = scan_tree(d)
            finally:
                sizescan.multiprocessing.get_context = real
            self.assertEqual(started, [])
            self.assertEqual(tree.children[0].name, "a.bin")

    def test_unreadable_folder_is_skipped(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        with tempfile.TemporaryDirectory() as d:
            locked = Path(d) / "locked"
            locked.mkdir()
            (locked / "x.bin").write_bytes(b"x" * SMALL_FILE)
            os.chmod(locked, 0)
            try:
                tree = scan_tree(d)
            finally:
                os.chmod(locked, 0o700)
            self.assertEqual([c.name for c in tree.children], ["locked"])


if __name__ == "__main__":
    unittest.main()
