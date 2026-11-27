import os
import time
import tempfile
import unittest
from pathlib import Path

from spruce import files
from spruce import duplicates


class TempHome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self._homes = files.HOME
        files.HOME = self.home

    def tearDown(self):
        files.HOME = self._homes
        self.tmp.cleanup()

    def write(self, rel, data=b"x" * 2000, age_days=0):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        if age_days:
            t = time.time() - age_days * 86400
            os.utime(p, (t, t))
        return p


class TestDuplicates(TempHome):
    def test_duplicates_by_content(self):
        a = self.write("Documents/report.pdf", b"A" * 300_000)
        b = self.write("Downloads/report.pdf", b"A" * 300_000)
        self.write("Documents/other.pdf", b"B" * 300_000)            # same size, different content
        groups = duplicates.find_duplicates(self.home, min_size=1000)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0].files[0].path, str(a), "the Downloads copy should not be the keeper")
        self.assertEqual({f.path for f in groups[0].files}, {str(a), str(b)})
        self.assertEqual(groups[0].wasted, 300_000)

    def test_hard_links_are_not_duplicates(self):
        a = self.write("Documents/x.bin", b"Z" * 5000)
        os.link(a, self.home / "Documents/y.bin")
        self.assertEqual(duplicates.find_duplicates(self.home, min_size=1000), [])

    def test_keep_one_check(self):
        g = duplicates.DuplicateGroup(10, [files.FileInfo("/a", 10, 0, 0), files.FileInfo("/b", 10, 0, 0)])
        self.assertEqual(duplicates.check_keeps_one([g], {"/a"}), [])
        self.assertEqual(duplicates.check_keeps_one([g], {"/a", "/b"}), [g])


if __name__ == "__main__":
    unittest.main()
