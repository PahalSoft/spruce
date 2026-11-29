"""Reopening apps at log in, and the extension's feature switches."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from spruce import monitor, reopen


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for target, value in ((reopen, {"STATE": self.dir / "state/open-apps.json",
                                        "CONFIG_HOME": self.dir / "config",
                                        "LOGIN_ITEM": self.dir / "config/autostart/reopen.desktop"}),
                              (monitor, {"CONFIG": self.dir / "config/spruce/shell.json"})):
            for name, v in value.items():
                p = mock.patch.object(target, name, v)
                p.start()
                self.addCleanup(p.stop)

    def save(self, apps, age=0):
        reopen.STATE.parent.mkdir(parents=True, exist_ok=True)
        reopen.STATE.write_text(json.dumps({"saved": time.time() - age, "apps": apps}))


class TestSavedList(Base):
    def test_recent_list_is_used(self):
        self.save(["firefox_firefox.desktop", "org.gnome.Nautilus.desktop"])
        self.assertEqual(reopen.saved_apps(), ["firefox_firefox.desktop", "org.gnome.Nautilus.desktop"])

    def test_old_missing_or_broken_lists_are_ignored(self):
        self.assertIsNone(reopen.saved_apps())
        self.save(["a.desktop"], age=reopen.MAX_AGE + 60)
        self.assertIsNone(reopen.saved_apps())
        reopen.STATE.write_text("{not json")
        self.assertIsNone(reopen.saved_apps())


class TestChoosing(Base):
    def test_skips_spruce_autostarted_uninstalled_and_repeats(self):
        saved = ["code.desktop", reopen.SPRUCE_ID, "slack_slack.desktop", "gone.desktop", "code.desktop",
                 "org.gnome.Nautilus.desktop"]
        got = reopen.to_reopen(saved, {"slack_slack.desktop"}, exists=lambda a: a != "gone.desktop")
        self.assertEqual(got, ["code.desktop", "org.gnome.Nautilus.desktop"])

    def test_autostart_respects_a_user_switching_a_system_item_off(self):
        user, system = self.dir / "user", self.dir / "system"
        user.mkdir()
        system.mkdir()
        (system / "slack.desktop").write_text("[Desktop Entry]\nName=Slack\n")
        (system / "tracker.desktop").write_text("[Desktop Entry]\nName=Tracker\n")
        (user / "tracker.desktop").write_text("[Desktop Entry]\nName=Tracker\nHidden=true\n")
        (user / "mine.desktop").write_text("[Desktop Entry]\nName=Mine\n")
        self.assertEqual(reopen.autostart_ids([user, system]), {"slack.desktop", "mine.desktop"})

    def test_reopen_starts_each_app_and_survives_a_failure(self):
        self.save(["a.desktop", "broken.desktop", "b.desktop"])
        started = []

        def launch(app_id):
            if app_id == "broken.desktop":
                raise RuntimeError("no")
            started.append(app_id)
        with mock.patch.object(reopen, "autostart_ids", return_value=set()):
            got = reopen.reopen(launch=launch, exists=lambda a: True, sleep=lambda s: None)
        self.assertEqual(started, ["a.desktop", "b.desktop"])
        self.assertEqual(got, ["a.desktop", "b.desktop"])

    def test_nothing_saved_reopens_nothing(self):
        self.assertEqual(reopen.reopen(launch=self.fail, exists=lambda a: True), [])


class TestSwitching(Base):
    def test_login_item(self):
        text = reopen.login_item_text()
        self.assertIn("--reopen-apps", text)
        self.assertIn("NoDisplay=true", text)
        self.assertIn(f"X-GNOME-Autostart-Delay={reopen.DELAY}", text)

    def test_enable_and_disable(self):
        with mock.patch.object(monitor, "set_feature", return_value=None) as setf:
            reopen.enable()
            self.assertTrue(reopen.LOGIN_ITEM.exists())
            setf.assert_called_with("reopen_apps", True)
            reopen.disable()
            self.assertFalse(reopen.LOGIN_ITEM.exists())
            setf.assert_called_with("reopen_apps", False)


class TestFeatures(Base):
    def test_without_a_settings_file_the_extension_is_the_monitor(self):
        self.assertEqual(monitor.features(), {"monitor": True, "reopen_apps": False})

    def test_extension_stays_while_either_feature_is_on(self):
        state = {"on": False}
        with mock.patch.object(monitor, "installed_and_enabled", lambda: state["on"]), \
                mock.patch.object(monitor, "install", side_effect=lambda: state.update(on=True) or "Turned on") as inst, \
                mock.patch.object(monitor, "uninstall", side_effect=lambda: state.update(on=False)) as uninst:
            self.assertEqual(monitor.set_feature("reopen_apps", True), "Turned on")
            self.assertEqual(monitor.features(), {"monitor": False, "reopen_apps": True})
            monitor.set_feature("monitor", True)
            self.assertEqual(inst.call_count, 1, "already installed: not again")
            monitor.set_feature("reopen_apps", False)
            uninst.assert_not_called()
            monitor.set_feature("monitor", False)
            uninst.assert_called_once()

    def test_extension_knows_both_features(self):
        js = (monitor.SOURCE / "extension.js").read_text()
        for word in ("reopen_apps", "get_running", "SETTLE_SECONDS", "open-apps.json", "shell.json"):
            self.assertIn(word, js)


if __name__ == "__main__":
    unittest.main()
