import os
import stat
import tempfile
import unittest
from pathlib import Path

from spruce import helper, protection


class TestProtection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self._saved = protection.HOME, protection.QUARANTINE
        protection.HOME = self.home
        protection.QUARANTINE = self.home / ".local/share/spruce/quarantine"

    def tearDown(self):
        protection.HOME, protection.QUARANTINE = self._saved
        os.chmod(self.home, 0o700)
        for p in self.home.rglob("*"):
            try:
                os.chmod(p, 0o700)
            except OSError:
                pass
        self.tmp.cleanup()

    def test_parse_scan_lines(self):
        r = protection.ScanResult()
        for line in ["/home/a/doc.pdf: OK\n", "/home/a/bad: Win.Test.EICAR_HDB-1 FOUND\n",
                     "/home/a/x: Access denied. ERROR\n", "/home/a/b: OK\n"]:
            protection.parse_scan_line(line, r)
        self.assertEqual(r.scanned, 3)
        self.assertEqual(r.errors, 1)
        self.assertEqual((r.infected[0].path, r.infected[0].threat), ("/home/a/bad", "Win.Test.EICAR_HDB-1"))

    def test_scan_command_excludes(self):
        cmd = protection.scan_command(["/x"])
        self.assertIn("--exclude-dir=/node_modules$", cmd)
        self.assertEqual(cmd[-1], "/x")
        self.assertTrue(any("quarantine" in c for c in cmd), "never rescan the quarantine")

    def test_quarantine_restore_delete(self):
        f = self.home / "Downloads/evil.exe"
        f.parent.mkdir()
        f.write_bytes(b"MZ evil")
        protection.quarantine(str(f), "Win.Trojan.Test")
        self.assertFalse(f.exists())
        items = protection.quarantined()
        self.assertEqual(len(items), 1)
        locked = protection.QUARANTINE / items[0]["file"]
        self.assertEqual(stat.S_IMODE(locked.stat().st_mode), 0)
        self.assertEqual(stat.S_IMODE(protection.QUARANTINE.stat().st_mode), 0o700)
        protection.restore(items[0])
        self.assertEqual(f.read_bytes(), b"MZ evil")
        self.assertEqual(protection.quarantined(), [])
        protection.quarantine(str(f), "Win.Trojan.Test")
        protection.delete_quarantined(protection.quarantined()[0])
        self.assertEqual(protection.quarantined(), [])
        self.assertFalse(f.exists())

    def test_quarantine_refuses_outside_home(self):
        outside = Path(self.tmp.name) / "outside.bin"
        outside.write_bytes(b"x")
        with self.assertRaises(PermissionError):
            protection.quarantine(str(outside), "X")
        self.assertTrue(outside.exists())

    def test_gvariant_uint(self):
        self.assertEqual(protection.parse_gvariant_uint("uint32 300"), 300)
        self.assertEqual(protection.parse_gvariant_uint("600"), 600)
        self.assertEqual(protection.parse_gvariant_uint(""), 0)

    def test_checks_run_and_sort_warnings_first(self):
        checks = protection.run_checks()
        self.assertGreaterEqual(len(checks), 8)
        order = {"warn": 0, "info": 1, "ok": 2}
        self.assertEqual([order[c.status] for c in checks], sorted(order[c.status] for c in checks))
        for c in checks:
            if c.fix_action and not c.fix_action.startswith(("page:", "gsettings:")):
                self.assertIn(c.fix_action, helper.ACTIONS, c.fix_action)

    def test_new_helper_actions_exist(self):
        for a in ("enable_firewall", "enable_auto_updates", "install_clamav", "update_virus_db", "run_trim"):
            self.assertIn(a, helper.ACTIONS)
        for a in ("disable_service", "enable_service"):
            self.assertIn(a, helper.ARG_ACTIONS)


if __name__ == "__main__":
    unittest.main()
