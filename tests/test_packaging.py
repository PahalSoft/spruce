import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

import spruce
from spruce import engine

ROOT = Path(__file__).resolve().parent.parent


@unittest.skipUnless(shutil.which("dpkg-deb"), "dpkg-deb not installed")
class TestDeb(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        out = subprocess.run([str(ROOT / "packaging/build-deb.sh"), cls.tmp.name],
                             capture_output=True, text=True, check=True).stdout.strip()
        cls.deb = Path(out.splitlines()[-1])
        cls.tree = Path(cls.tmp.name) / "tree"
        subprocess.run(["dpkg-deb", "-x", str(cls.deb), str(cls.tree)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def field(self, name):
        return subprocess.run(["dpkg-deb", "-f", str(self.deb), name], capture_output=True, text=True).stdout.strip()

    def test_metadata(self):
        self.assertEqual(self.deb.name, f"spruce_{spruce.__version__}_all.deb")
        self.assertEqual(self.field("Version"), spruce.__version__)
        for dep in ("python3-gi", "python3-cryptography", "gir1.2-gtk-4.0", "gir1.2-adw-1", "pkexec"):
            self.assertIn(dep, self.field("Depends"))

    def test_everything_is_root_owned(self):
        listing = subprocess.run(["dpkg-deb", "-c", str(self.deb)], capture_output=True, text=True).stdout
        owners = {line.split()[1] for line in listing.splitlines()}
        self.assertEqual(owners, {"root/root"})

    def test_expected_files(self):
        for rel in ("usr/bin/spruce", "usr/libexec/spruce/spruce-helper", "usr/share/spruce/spruce/rules.toml",
                    "usr/share/polkit-1/actions/app.spruce.Spruce.policy",
                    "usr/share/applications/app.spruce.Spruce.desktop",
                    "usr/share/metainfo/app.spruce.Spruce.metainfo.xml",
                    "usr/share/icons/hicolor/scalable/apps/app.spruce.Spruce.svg",
                    "usr/share/doc/spruce/copyright"):
            self.assertTrue((self.tree / rel).is_file(), rel)
        every_py = {p.name for p in (ROOT / "spruce").glob("*.py")}
        packaged = {p.name for p in (self.tree / "usr/share/spruce/spruce").glob("*.py")}
        self.assertEqual(every_py, packaged)

    def test_core_package_has_no_pro_code(self):
        """Open core: Pro features, the extension and the timer ship only in spruce-pro."""
        listing = subprocess.run(["dpkg-deb", "-c", str(self.deb)], capture_output=True, text=True).stdout
        for banned in ("spruce_pro", "gnome-shell/extensions", "systemd/user", "photos.py", "cloud.py",
                       "duplicates.py", "performance.py", "schedule.py", "monitor.py"):
            self.assertNotIn(banned, listing)
        self.assertIn("licensing.py", listing)

    def test_helper_is_isolated_and_refuses_without_root(self):
        helper = self.tree / "usr/libexec/spruce/spruce-helper"
        self.assertTrue(helper.read_text().startswith("#!/usr/bin/python3 -I\n"))
        self.assertTrue(helper.stat().st_mode & stat.S_IXUSR)
        if os.geteuid() != 0:
            out = subprocess.run([str(helper), "apt_cache"], capture_output=True, text=True).stdout
            self.assertIn('"ok": false', out)

    def test_policy_points_at_the_installed_helper(self):
        policy = (self.tree / "usr/share/polkit-1/actions/app.spruce.Spruce.policy").read_text()
        m = re.search(r'exec\.path">([^<]+)<', policy)
        self.assertEqual(m.group(1), str(engine.INSTALLED_HELPER))

    @unittest.skipUnless(shutil.which("desktop-file-validate"), "desktop-file-utils not installed")
    def test_desktop_file_is_clean(self):
        p = subprocess.run(["desktop-file-validate", str(self.tree / "usr/share/applications/app.spruce.Spruce.desktop")],
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, ""))

    @unittest.skipUnless(shutil.which("appstreamcli"), "appstream not installed")
    def test_metainfo_validates_and_matches_version(self):
        path = self.tree / "usr/share/metainfo/app.spruce.Spruce.metainfo.xml"
        p = subprocess.run(["appstreamcli", "validate", "--no-net", str(path)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn(f'version="{spruce.__version__}"', path.read_text())


class TestInstalledMode(unittest.TestCase):
    def test_source_checkout_uses_checkout_helper(self):
        self.assertFalse(engine.is_installed())
        self.assertEqual(engine.helper_command()[-1], str(engine.HELPER))

    def test_installed_uses_packaged_helper(self):
        with tempfile.TemporaryDirectory() as d:
            fake = Path(d) / "spruce-helper"
            fake.write_text("#!/bin/sh\n")
            saved = engine.PKG_DIR, engine.INSTALLED_HELPER
            engine.PKG_DIR, engine.INSTALLED_HELPER = Path("/usr/share/spruce/spruce"), fake
            try:
                self.assertEqual(engine.helper_command(), ["pkexec", str(fake)])
            finally:
                engine.PKG_DIR, engine.INSTALLED_HELPER = saved


if __name__ == "__main__":
    unittest.main()
