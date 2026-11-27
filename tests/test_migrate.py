"""Moving from the old app ID (app.spruce.Spruce) to com.pahalsoft.Spruce."""
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from spruce import monitor


class FakeGsettings:
    def __init__(self, value):
        self.value = value
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[1] == "get":
            return subprocess.CompletedProcess(cmd, 0, stdout=self.value + "\n", stderr="")
        self.value = cmd[4]
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


class TestMigrateOldAppId(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.object(monitor, "DATA", Path(self.tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_pinned_dock_icon_moves_to_new_id(self):
        fake = FakeGsettings("['org.gnome.Nautilus.desktop', 'app.spruce.Spruce.desktop', 'firefox.desktop']")
        self.assertTrue(monitor.migrate_old_app_id(run=fake))
        self.assertEqual(fake.value,
                         "['org.gnome.Nautilus.desktop', 'com.pahalsoft.Spruce.desktop', 'firefox.desktop']")

    def test_no_duplicate_when_both_ids_are_pinned(self):
        fake = FakeGsettings("['app.spruce.Spruce.desktop', 'com.pahalsoft.Spruce.desktop']")
        monitor.migrate_old_app_id(run=fake)
        self.assertEqual(fake.value, "['com.pahalsoft.Spruce.desktop']")

    def test_nothing_to_do_changes_nothing(self):
        fake = FakeGsettings("['firefox.desktop']")
        self.assertFalse(monitor.migrate_old_app_id(run=fake))
        self.assertEqual([c[1] for c in fake.calls], ["get"])

    def test_empty_list_from_gsettings(self):
        fake = FakeGsettings("@as []")
        self.assertFalse(monitor.migrate_old_app_id(run=fake))

    def test_old_source_launcher_is_removed_but_not_other_files(self):
        apps = Path(self.tmp.name) / "applications"
        apps.mkdir()
        (apps / "app.spruce.Spruce.desktop").write_text("Exec=/usr/bin/python3 -m spruce\n")
        self.assertTrue(monitor.migrate_old_app_id(run=FakeGsettings("[]")))
        self.assertFalse((apps / "app.spruce.Spruce.desktop").exists())
        (apps / "app.spruce.Spruce.desktop").write_text("Exec=something-else\n")    # not ours
        monitor.migrate_old_app_id(run=FakeGsettings("[]"))
        self.assertTrue((apps / "app.spruce.Spruce.desktop").exists())

    def test_missing_gsettings_is_fine(self):
        def broken(cmd, **kw):
            raise FileNotFoundError("gsettings")
        self.assertFalse(monitor.migrate_old_app_id(run=broken))


if __name__ == "__main__":
    unittest.main()
