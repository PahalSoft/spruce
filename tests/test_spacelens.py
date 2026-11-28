"""Space Map logic: protected items, selection, removal and bubble layout."""
import math
import unittest
from pathlib import Path

from spruce import spacelens as L
from spruce.sizescan import Node

HOME = Path("/home/demo")


def tree():
    root = Node("demo", str(HOME), is_dir=True)

    def add(parent, name, size=0, is_dir=True, items=1):
        n = Node(name, f"{parent.path}/{name}", size, is_dir=is_dir, parent=parent, items=items)
        parent.children.append(n)
        return n
    proj = add(root, "Projects")
    app = add(proj, "app")
    add(app, "big.iso", 600, is_dir=False)
    add(app, "notes.txt", 50, is_dir=False)
    add(proj, "site.zip", 300, is_dir=False)
    docs = add(root, "Documents")
    add(docs, "taxes.pdf", 100, is_dir=False)
    add(root, ".config")
    add(root, ".ssh")
    # sizes and item counts, as the scanner computes them
    def total(n):
        if n.is_dir:
            for c in n.children:
                total(c)
            n.size = sum(c.size for c in n.children)
            n.items = 1 + sum(c.items for c in n.children)
            n.children.sort(key=lambda c: c.size, reverse=True)
    total(root)
    return root


def find(root, rel):
    n = root
    for part in rel.split("/"):
        n = next(c for c in n.children if c.name == part)
    return n


class TestProtected(unittest.TestCase):
    def setUp(self):
        self.root = tree()
        self.std = {str(HOME / "Documents")}

    def reason(self, rel):
        return L.protected_reason(find(self.root, rel), home=HOME, standard=self.std)

    def test_ordinary_items_can_be_selected(self):
        self.assertIsNone(self.reason("Projects"))
        self.assertIsNone(self.reason("Projects/app/big.iso"))
        self.assertIsNone(self.reason("Documents/taxes.pdf"))

    def test_standard_and_settings_folders_are_opened_not_removed(self):
        self.assertIn("standard folders", self.reason("Documents"))
        self.assertIn("settings", self.reason(".config"))

    def test_keys_and_home_and_outside_are_never_offered(self):
        self.assertIn("keys", self.reason(".ssh"))
        self.assertIsNotNone(L.protected_reason(self.root, home=HOME, standard=self.std))
        self.assertIsNotNone(L.protected_reason(Node("etc", "/etc", 5, is_dir=True), home=HOME, standard=self.std))

    def test_small_file_groups_and_trash(self):
        group = Node("3 small files", str(HOME / "Projects"), 9, group=True, items=3)
        self.assertIsNotNone(L.protected_reason(group, home=HOME, standard=self.std))
        trash = Node("old.txt", str(HOME / ".local/share/Trash/files/old.txt"), 9)
        self.assertIn("Trash", L.protected_reason(trash, home=HOME, standard=self.std))


class TestSelectionAndRemoval(unittest.TestCase):
    def test_items_inside_a_selected_folder_count_once(self):
        root = tree()
        proj, iso = find(root, "Projects"), find(root, "Projects/app/big.iso")
        self.assertEqual(L.effective_selection([iso, proj]), [proj])
        self.assertEqual(L.effective_selection([iso]), [iso])

    def test_removal_shrinks_every_folder_above(self):
        root = tree()
        before_items = root.items
        L.remove_from_tree([find(root, "Projects/app/big.iso")])
        self.assertEqual(find(root, "Projects/app").size, 50)
        self.assertEqual(find(root, "Projects").size, 350)
        self.assertEqual(root.size, 450)
        self.assertEqual(root.items, before_items - 1)
        self.assertEqual(find(root, "Projects").children[0].name, "site.zip")     # re-sorted

    def test_split_items(self):
        root = Node("r", "/r", is_dir=True)
        root.children = [Node(str(i), f"/r/{i}", 100 - i) for i in range(10)] + [Node("empty", "/r/e", 0)]
        top, rest = L.split_items(root, top=7)
        self.assertEqual(len(top), 7)
        self.assertEqual([n.name for n in rest], ["7", "8", "9"])


class TestBubbles(unittest.TestCase):
    def test_circles_never_overlap_and_biggest_is_biggest(self):
        sizes = [25, 13, 13, 8, 6, 4, 2.7, 2.2]
        circles = L.pack_circles(L.bubble_radii(sizes), aspect=1.6)
        self.assertEqual(len(circles), len(sizes))
        for i, (x1, y1, r1) in enumerate(circles):
            for x2, y2, r2 in circles[i + 1:]:
                self.assertGreaterEqual(math.hypot(x1 - x2, y1 - y2) + 1e-6, r1 + r2)
        self.assertEqual(max(range(len(circles)), key=lambda i: circles[i][2]), 0)

    def test_small_items_stay_readable(self):
        r = L.bubble_radii([10000, 1])
        self.assertAlmostEqual(r[1], r[0] * 0.22)

    def test_fit_stays_inside_the_area(self):
        circles = L.fit_circles(L.pack_circles(L.bubble_radii([9, 4, 4, 1])), 600, 400, margin=10)
        for x, y, r in circles:
            self.assertGreaterEqual(x - r, 10 - 1e-6)
            self.assertLessEqual(x + r, 590 + 1e-6)
            self.assertGreaterEqual(y - r, 10 - 1e-6)
            self.assertLessEqual(y + r, 390 + 1e-6)
        self.assertEqual(L.fit_circles([], 600, 400), [])


if __name__ == "__main__":
    unittest.main()
