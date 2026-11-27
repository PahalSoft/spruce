import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib  # noqa: E402

from spruce import files  # noqa: E402
from spruce import cloud, monitor, photos, schedule  # noqa: E402


def make_image(path: Path, w: int, h: int, pattern: int, fmt: str = "jpeg"):
    """A blocky test picture; `pattern` changes which blocks are dark."""
    data = bytearray()
    for y in range(h):
        for x in range(w):
            bx, by = x * 8 // w, y * 8 // h
            v = 230 if ((bx * 3 + by * 5 + pattern) % 7) < 3 else 25
            v = max(0, min(255, v + (x * 40 // w)))          # gentle gradient so it's not flat
            data += bytes((v, v // 2 + 60, 255 - v))
    pb = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(data)), GdkPixbuf.Colorspace.RGB, False, 8,
                                         w, h, w * 3)
    path.parent.mkdir(parents=True, exist_ok=True)
    pb.savev(str(path), fmt, [], [])


class TestPhotos(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._cache = photos.CACHE
        photos.CACHE = self.root / "cache.json"
        self._min = photos.MIN_SIZE
        photos.MIN_SIZE = 0

    def tearDown(self):
        photos.CACHE = self._cache
        photos.MIN_SIZE = self._min
        self.tmp.cleanup()

    def test_resized_copy_is_similar_and_different_photo_is_not(self):
        make_image(self.root / "Pictures/original.jpg", 800, 600, pattern=1)
        make_image(self.root / "Downloads/small-copy.png", 320, 240, pattern=1, fmt="png")
        make_image(self.root / "Pictures/other.jpg", 800, 600, pattern=4)
        groups, count = photos.find_similar([self.root / "Pictures", self.root / "Downloads"], threshold=8)
        self.assertEqual(count, 3)
        self.assertEqual(len(groups), 1)
        names = [p.name for p in groups[0].photos]
        self.assertEqual(names, ["original.jpg", "small-copy.png"], "the bigger original is the one to keep")

    def test_cache_is_used(self):
        make_image(self.root / "Pictures/a.jpg", 200, 150, pattern=2)
        first = photos.hash_photos(photos.find_photos([self.root / "Pictures"]))
        real = photos.dhash
        photos.dhash = lambda path: self.fail("should come from the cache")
        try:
            again = photos.hash_photos(photos.find_photos([self.root / "Pictures"]))
        finally:
            photos.dhash = real
        self.assertEqual(first[0].hash, again[0].hash)

    def test_unreadable_files_are_skipped(self):
        bad = self.root / "Pictures/broken.jpg"
        bad.parent.mkdir(parents=True)
        bad.write_bytes(b"not an image")
        self.assertEqual(photos.hash_photos(photos.find_photos([self.root / "Pictures"])), [])

    def test_no_chaining(self):
        a = photos.Photo("/a", 900, 0, 800, 600, 0b0)
        b = photos.Photo("/b", 800, 0, 800, 600, 0b11111)              # 5 bits from a
        c = photos.Photo("/c", 700, 0, 800, 600, 0b1111111111)         # 10 bits from a, 5 from b
        a.hash |= 1 << 40
        b.hash |= 1 << 40
        c.hash |= 1 << 40
        groups = photos.group_similar([a, b, c], threshold=8)
        self.assertEqual([[p.path for p in g.photos] for g in groups], [["/a", "/b"]])

    def test_different_shapes_never_match(self):
        land = photos.Photo("/land", 900, 0, 800, 600, 1 << 40)
        port = photos.Photo("/port", 800, 0, 600, 800, 1 << 40)
        self.assertEqual(photos.group_similar([land, port]), [])

    def test_distance_and_flat_images(self):
        self.assertEqual(photos.distance(0b1011, 0b0001), 2)
        flat = [photos.Photo(f"/{i}", 1, 0, 10, 10, 0) for i in range(3)]
        self.assertEqual(photos.group_similar(flat), [], "flat images must not all match each other")


class TestSchedule(unittest.TestCase):
    def test_unit_files(self):
        svc = schedule.service_text()
        self.assertIn("-m spruce --background-scan", svc)
        self.assertIn(f"PYTHONPATH={schedule.PROJECT_ROOT}", svc)
        timer = schedule.timer_text()
        self.assertIn("Persistent=true", timer)
        self.assertIn("OnCalendar=", timer)

    def test_summary_only_when_worth_it(self):
        self.assertEqual(schedule.summarize(100_000_000, 50_000_000, 0, [], 0.5), ("", []))
        title, lines = schedule.summarize(5_000_000_000, 2_000_000_000, 12, ["Firewall"], 0.92)
        self.assertTrue(title)
        text = " ".join(lines)
        for part in ("92% full", "5.0 GB", "Firewall", "12 updates"):
            self.assertIn(part, text)

    def test_background_flag_is_handled(self):
        src = (schedule.PROJECT_ROOT / "spruce/__main__.py").read_text()
        self.assertIn("--background-scan", src)


class TestMonitor(unittest.TestCase):
    def test_extension_metadata(self):
        meta = json.loads((monitor.SOURCE / "metadata.json").read_text())
        self.assertEqual(meta["uuid"], monitor.UUID)
        shell = subprocess.run(["gnome-shell", "--version"], capture_output=True, text=True).stdout
        if shell:
            major = shell.split()[-1].split(".")[0]
            self.assertIn(major, meta["shell-version"])
        js = (monitor.SOURCE / "extension.js").read_text()
        self.assertIn("export default class", js)
        self.assertIn("disable()", js)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_extension_js_parses(self):
        with tempfile.TemporaryDirectory() as d:
            copy = Path(d) / "extension.mjs"
            copy.write_text((monitor.SOURCE / "extension.js").read_text())
            p = subprocess.run(["node", "--check", str(copy)], capture_output=True, text=True)
            self.assertEqual(p.returncode, 0, p.stderr)

    def test_launcher_has_smart_scan_action(self):
        text = monitor.launcher_text()
        self.assertIn("Actions=smart-scan;", text)
        self.assertIn("--smart-scan", text)
        self.assertIn(f"Path={monitor.PROJECT_ROOT}", text)


class TestCloud(unittest.TestCase):
    def test_lists_a_location_and_finds_local_copies(self):
        with tempfile.TemporaryDirectory() as d:
            remote = Path(d) / "remote"
            home = Path(d) / "home"
            (remote / "Photos").mkdir(parents=True)
            (remote / "Photos/trip.mp4").write_bytes(b"v" * 2_000_000)
            (remote / "notes.txt").write_bytes(b"small")
            (home / "Videos").mkdir(parents=True)
            (home / "Videos/trip.mp4").write_bytes(b"v" * 2_000_000)       # same name + size: a local copy
            (home / "Videos/other.mp4").write_bytes(b"v" * 2_000_001)
            listed = cloud.list_gio("Test Drive", Gio.File.new_for_path(str(remote)))
            self.assertEqual(sorted(f.path for f in listed), ["/Photos/trip.mp4", "/notes.txt"])
            self.assertTrue(all(f.uri for f in listed))
            copies = cloud.find_local_copies(listed, [home])
            self.assertEqual([os.path.basename(c.local) for c in copies], ["trip.mp4"])
            self.assertEqual(copies[0].cloud.path, "/Photos/trip.mp4")

    def test_small_files_are_not_matched(self):
        f = cloud.CloudFile("X", "/a.txt", 10, 0)
        self.assertEqual(cloud.find_local_copies([f], [Path("/nonexistent")]), [])


if __name__ == "__main__":
    unittest.main()
