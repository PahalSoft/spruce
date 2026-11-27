import os
import tempfile
import time
import unittest
from pathlib import Path

from spruce import apps, files, helper, updates


class TempHome(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self._homes = files.HOME, apps.HOME
        files.HOME = apps.HOME = self.home

    def tearDown(self):
        files.HOME, apps.HOME = self._homes
        self.tmp.cleanup()

    def write(self, rel, data=b"x" * 2000, age_days=0):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        if age_days:
            t = time.time() - age_days * 86400
            os.utime(p, (t, t))
        return p


class TestFiles(TempHome):

    def test_skips_hidden_and_build_output(self):
        self.write(".config/app/big.bin", b"C" * 5000)
        self.write("proj/package.json", b"{}")
        self.write("proj/build/out.bin", b"C" * 5000)
        self.write("proj/node_modules/m.bin", b"C" * 5000)
        self.write("Music/build/song.bin", b"C" * 5000)               # 'build' without a project file is kept
        paths = {p for p, _ in files.walk_files(self.home)}
        self.assertEqual(paths, {str(self.home / "proj/package.json"), str(self.home / "Music/build/song.bin")})

    def test_filter_large_by_age(self):
        old = files.FileInfo("/a", 200, time.time() - 400 * 86400, time.time() - 400 * 86400)
        new = files.FileInfo("/b", 200, time.time(), time.time())
        self.assertEqual(files.filter_large([old, new], 100, 365), [old])
        self.assertEqual(len(files.filter_large([old, new], 100, 0)), 2)
        self.assertEqual(files.filter_large([old, new], 300, 0), [])

    def test_trash_refuses_outside_home(self):
        outside = Path(self.tmp.name) / "outside.txt"
        outside.write_text("keep me")
        moved, errors = files.move_to_trash([str(outside)])
        self.assertEqual(moved, 0)
        self.assertTrue(errors)
        self.assertTrue(outside.exists())


class TestApps(TempHome):
    def app(self, **kw):
        base = dict(source="apt", package="google-chrome-stable", name="Google Chrome",
                    desktop_ids=["google-chrome"], wm_classes=["Google-chrome"])
        base.update(kw)
        return apps.App(**base)

    def test_keys(self):
        keys = apps.app_keys(self.app())
        self.assertIn("googlechrome", keys)
        self.assertNotIn("google", keys)

    def test_leftovers_match_exact_and_prefix_not_system(self):
        self.write(".config/google-chrome/Default/Prefs")
        self.write(".cache/google-chrome/data")
        self.write(".config/Google/other")                     # another Google app: not Chrome's
        self.write(".config/dconf/user")                        # desktop settings: never
        found = {str(p.relative_to(self.home)) for p, _ in apps.find_leftovers(self.app())}
        self.assertEqual(found, {".config/google-chrome", ".cache/google-chrome"})
        brave = self.app(package="brave-browser", name="Brave Web Browser", desktop_ids=["brave-browser"],
                         wm_classes=[])
        self.write(".config/BraveSoftware/x")
        self.assertIn(".config/BraveSoftware",
                      {str(p.relative_to(self.home)) for p, _ in apps.find_leftovers(brave)})

    def test_cache_like(self):
        self.assertTrue(apps.is_cache_like(self.home / ".cache/x"))
        self.assertFalse(apps.is_cache_like(self.home / ".config/x"))

    def test_protected_is_blocked(self):
        plan = apps.plan_uninstall(self.app(package="nautilus", protected=True))
        self.assertTrue(plan.blocked)
        self.assertTrue(apps.is_protected_apt("linux-image-7.0.0-44-generic"))
        self.assertFalse(apps.is_protected_apt("google-chrome-stable"))

    def test_orphans_need_age_and_no_owner(self):
        self.write(".config/oldtool/data.bin", b"x" * 2_000_000, age_days=90)
        os.utime(self.home / ".config/oldtool", (time.time() - 90 * 86400,) * 2)
        self.write(".config/newtool/data.bin", b"x" * 2_000_000)
        found = {o.path.name for o in apps.find_orphans([], min_age_days=30)}
        self.assertIn("oldtool", found)
        self.assertNotIn("newtool", found)

    def test_lists_in_sync_with_helper(self):
        self.assertEqual(apps.PROTECTED_APT, helper.PROTECTED_APT)
        self.assertEqual(apps.PROTECTED_PREFIXES, helper.PROTECTED_PREFIXES)
        self.assertEqual(apps.PROTECTED_SNAPS, helper.PROTECTED_SNAPS)
        self.assertEqual(apps.VALID_NAME.pattern, helper.VALID_NAME.pattern)

    def test_helper_rejects_bad_names(self):
        for bad in ("-rf", "a b", "x;rm", "../etc", ""):
            self.assertFalse(helper.VALID_NAME.match(bad), bad)
        self.assertTrue(helper.VALID_NAME.match("google-chrome-stable"))
        self.assertTrue(helper.VALID_NAME.match("org.localsend.localsend_app"))

    def test_helper_action_names(self):
        self.assertEqual(apps.helper_action(self.app()), "remove_apt:google-chrome-stable")
        self.assertIn("remove_apt", helper.ARG_ACTIONS)
        self.assertIsNone(apps.helper_action(self.app(source="flatpak", flatpak_user=True)))


class TestUpdates(unittest.TestCase):
    def test_parse_apt(self):
        text = ("Listing...\n"
                "cursor/unknown 3.32.4-1795502857 amd64 [upgradable from: 3.31.15-1795203124]\n"
                "libc6/noble-updates 2.39-0ubuntu8.5 amd64 [upgradable from: 2.39-0ubuntu8.4]\n")
        u = updates.parse_apt(text)
        self.assertEqual([(x.name, x.current, x.new) for x in u],
                         [("cursor", "3.31.15-1795203124", "3.32.4-1795502857"),
                          ("libc6", "2.39-0ubuntu8.4", "2.39-0ubuntu8.5")])

    def test_parse_snap(self):
        refresh = "Name     Version  Rev   Size   Publisher  Notes\nfirefox  162.0-1  9300  300MB  mozilla**  -\n"
        installed = "Name Version Rev Tracking Publisher Notes\nfirefox 161.0-1 9269 latest/stable mozilla** -\n"
        u = updates.parse_snap(refresh, installed)
        self.assertEqual((u[0].name, u[0].current, u[0].new), ("firefox", "161.0-1", "162.0-1"))

    def test_parse_fwupd(self):
        text = '{"Devices": [{"Name": "SSD", "Version": "1.0", "Releases": [{"Version": "1.2"}]}]}'
        u = updates.parse_fwupd(text)
        self.assertEqual((u[0].name, u[0].current, u[0].new), ("SSD", "1.0", "1.2"))
        self.assertEqual(updates.parse_fwupd("not json"), [])

    def test_install_actions_exist_in_helper(self):
        for action in updates.INSTALL_ACTION.values():
            self.assertIn(action, helper.ACTIONS)
        self.assertIn("apt_refresh", helper.ACTIONS)


if __name__ == "__main__":
    unittest.main()
