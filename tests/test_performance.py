import os
import tempfile
import unittest
from pathlib import Path

from spruce import helper
from spruce import performance


class TestRunningApps(unittest.TestCase):
    def test_app_name_groups_processes(self):
        self.assertEqual(performance.app_name("chrome", "chrome", "/opt/google/chrome/chrome"), "chrome")
        self.assertEqual(performance.app_name("cursor", "cursor.bin", "cursor"), "cursor")
        # interpreters fall through to something more useful than "python3"
        self.assertEqual(performance.app_name("myscript", "python3", "python3"), "myscript")

    def test_session_processes_are_protected(self):
        for name in ("gnome-shell", "gsd-power", "pipewire", "Xwayland", "gvfsd-metadata"):
            self.assertTrue(performance.is_session(name), name)
        self.assertFalse(performance.is_session("chrome"))
        shell = performance.AppUsage("gnome-shell", [1], session=True)
        self.assertFalse(performance.can_quit(shell))
        with self.assertRaises(PermissionError):
            performance.quit_app(shell)
        other_user = performance.AppUsage("mysqld", [1], own=False)
        self.assertFalse(performance.can_quit(other_user))

    def test_sample_finds_self_and_never_offers_it(self):
        apps = performance.sample_apps(0.2)
        mine = [a for a in apps if os.getpid() in a.pids]
        self.assertEqual(len(mine), 1)
        self.assertFalse(performance.can_quit(mine[0]))

    def test_memory_info(self):
        m = performance.memory_info()
        self.assertGreater(m.total, 0)
        self.assertLessEqual(m.used, m.total)


class TestBoot(unittest.TestCase):
    ANALYZE = ("Startup finished in 13.495s (firmware) + 12.637s (loader) + 660ms (kernel) + 2.491s (initrd) "
               "+ 13.806s (userspace) = 43.091s \ngraphical.target reached after 13.805s in userspace.\n")
    BLAME = ("21.951s snap-android\\x2dstudio-254.mount\n 5.976s NetworkManager-wait-online.service\n"
             "1min 2.5s slow.service\n  660ms dev-tpm0.device\n")

    def test_parse_analyze(self):
        total, parts = performance.parse_analyze(self.ANALYZE)
        self.assertAlmostEqual(total, 43.091)
        self.assertAlmostEqual(parts["kernel"], 0.66)
        self.assertEqual(set(parts), {"firmware", "loader", "kernel", "initrd", "userspace"})

    def test_parse_blame_services_only(self):
        out = performance.parse_blame(self.BLAME)
        self.assertEqual([n for n, _ in out], ["NetworkManager-wait-online.service", "slow.service"])
        self.assertAlmostEqual(out[1][1], 62.5)

    def test_optional_services_match_helper(self):
        self.assertEqual(set(performance.OPTIONAL_SERVICES), helper.OPTIONAL_SERVICES)

    def test_helper_refuses_other_services(self):
        for fn in (helper.disable_service, helper.enable_service):
            with self.assertRaises(RuntimeError):
                fn("gdm3.service")


class TestStartup(unittest.TestCase):
    ENTRY = "[Desktop Entry]\nType=Application\nName={name}\nExec=true\n{extra}"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.system = Path(self.tmp.name) / "xdg"
        self.user = Path(self.tmp.name) / "user"
        self.system.mkdir()
        (self.system / "dropbox.desktop").write_text(self.ENTRY.format(name="Dropbox", extra=""))
        (self.system / "at-spi-dbus-bus.desktop").write_text(self.ENTRY.format(name="AT-SPI", extra=""))
        (self.system / "kde-only.desktop").write_text(self.ENTRY.format(name="KDE", extra="OnlyShowIn=KDE;\n"))

    def tearDown(self):
        self.tmp.cleanup()

    def items(self):
        return {s.id: s for s in performance.list_startup(self.user, self.system)}

    def test_lists_and_filters(self):
        items = self.items()
        self.assertIn("dropbox", items)
        self.assertNotIn("kde-only", items)
        self.assertTrue(items["at-spi-dbus-bus"].system)
        self.assertFalse(items["dropbox"].system)

    def test_toggle_writes_user_override(self):
        app = self.items()["dropbox"]
        performance.set_startup_enabled(app, False, self.user)
        self.assertFalse(self.items()["dropbox"].enabled)
        self.assertTrue((self.system / "dropbox.desktop").read_text().count("X-GNOME") == 0,
                        "the system file must not change")
        performance.set_startup_enabled(self.items()["dropbox"], True, self.user)
        self.assertTrue(self.items()["dropbox"].enabled)

    def test_system_entries_cannot_be_toggled(self):
        with self.assertRaises(PermissionError):
            performance.set_startup_enabled(self.items()["at-spi-dbus-bus"], False, self.user)


if __name__ == "__main__":
    unittest.main()
