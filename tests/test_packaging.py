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
        for dep in ("python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1", "pkexec"):
            self.assertIn(dep, self.field("Depends"))

    def test_everything_is_root_owned(self):
        listing = subprocess.run(["dpkg-deb", "-c", str(self.deb)], capture_output=True, text=True).stdout
        owners = {line.split()[1] for line in listing.splitlines()}
        self.assertEqual(owners, {"root/root"})

    def test_expected_files(self):
        for rel in ("usr/bin/spruce", "usr/libexec/spruce/spruce-helper", "usr/share/spruce/spruce/rules.toml",
                    "usr/share/polkit-1/actions/com.pahalsoft.Spruce.policy",
                    "usr/share/applications/com.pahalsoft.Spruce.desktop",
                    "usr/share/metainfo/com.pahalsoft.Spruce.metainfo.xml",
                    "usr/share/icons/hicolor/scalable/apps/com.pahalsoft.Spruce.svg",
                    "usr/share/doc/spruce/copyright"):
            self.assertTrue((self.tree / rel).is_file(), rel)
        every_py = {p.name for p in (ROOT / "spruce").glob("*.py")}
        packaged = {p.name for p in (self.tree / "usr/share/spruce/spruce").glob("*.py")}
        self.assertEqual(every_py, packaged)

    def test_everything_is_in_one_free_package(self):
        """No add-on any more: the extension and the weekly-check units ship in spruce itself."""
        from spruce import monitor
        for rel in (f"usr/share/gnome-shell/extensions/{monitor.UUID}/extension.js",
                    "usr/lib/systemd/user/spruce-scan.timer", "usr/lib/systemd/user/spruce-scan.service"):
            self.assertTrue((self.tree / rel).is_file(), rel)
        listing = subprocess.run(["dpkg-deb", "-c", str(self.deb)], capture_output=True, text=True).stdout
        for gone in ("licensing.py", "ui_pro.py", "spruce_pro", "LICENSE-PRO"):
            self.assertNotIn(gone, listing)
        self.assertIn("spruce-pro", self.field("Replaces"))
        self.assertNotIn("cryptography", self.field("Depends"))

    def test_units_use_installed_command(self):
        svc = (self.tree / "usr/lib/systemd/user/spruce-scan.service").read_text()
        self.assertIn("ExecStart=/usr/bin/spruce --background-scan", svc)
        self.assertNotIn("PYTHONPATH", svc)

    def test_helper_is_isolated_and_refuses_without_root(self):
        helper = self.tree / "usr/libexec/spruce/spruce-helper"
        self.assertTrue(helper.read_text().startswith("#!/usr/bin/python3 -I\n"))
        self.assertTrue(helper.stat().st_mode & stat.S_IXUSR)
        if os.geteuid() != 0:
            out = subprocess.run([str(helper), "apt_cache"], capture_output=True, text=True).stdout
            self.assertIn('"ok": false', out)

    def test_policy_points_at_the_installed_helper(self):
        policy = (self.tree / "usr/share/polkit-1/actions/com.pahalsoft.Spruce.policy").read_text()
        m = re.search(r'exec\.path">([^<]+)<', policy)
        self.assertEqual(m.group(1), str(engine.INSTALLED_HELPER))

    @unittest.skipUnless(shutil.which("desktop-file-validate"), "desktop-file-utils not installed")
    def test_desktop_file_is_clean(self):
        p = subprocess.run(["desktop-file-validate", str(self.tree / "usr/share/applications/com.pahalsoft.Spruce.desktop")],
                           capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout.strip()), (0, ""))

    @unittest.skipUnless(shutil.which("appstreamcli"), "appstream not installed")
    def test_metainfo_validates_and_matches_version(self):
        path = self.tree / "usr/share/metainfo/com.pahalsoft.Spruce.metainfo.xml"
        p = subprocess.run(["appstreamcli", "validate", "--no-net", str(path)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout)
        self.assertIn(f'version="{spruce.__version__}"', path.read_text())


class TestSourceMode(unittest.TestCase):
    def test_source_service_and_extension_come_from_the_checkout(self):
        from spruce import monitor, schedule
        self.assertIn(f"PYTHONPATH={schedule.PROJECT_ROOT}", schedule.service_text())
        self.assertEqual(schedule.PROJECT_ROOT, ROOT)
        self.assertFalse(schedule.packaged_units())
        self.assertFalse(monitor.packaged())
        self.assertTrue((monitor.SOURCE / "extension.js").is_file())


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
