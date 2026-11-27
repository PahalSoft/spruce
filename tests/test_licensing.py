import base64
import datetime as dt
import json
import os
import stat
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from spruce import licensing, pro

DAY = 86400


def details(**over):
    d = {"v": 1, "product": "spruce-pro", "edition": "pro", "id": "test-1", "licensee": "Ada Lovelace",
         "email": "ada@example.com", "issued": "2026-11-01", "updates_until": "2027-11-01"}
    d.update(over)
    return d


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._dir = licensing.CONFIG_DIR
        licensing.CONFIG_DIR = Path(self.tmp.name) / "spruce"
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key()
        # the app's own status() uses the embedded key; point it at the test key
        self._pk = mock.patch.object(licensing, "public_key", lambda b64=None: self.pub)
        self._pk.start()

    def tearDown(self):
        self._pk.stop()
        licensing.CONFIG_DIR = self._dir
        self.tmp.cleanup()

    def licence(self, **over):
        return licensing.encode(details(**over), self.key)


class TestFormat(Base):
    def test_round_trip(self):
        lic = licensing.parse(self.licence())
        self.assertEqual((lic.licensee, lic.email, lic.edition), ("Ada Lovelace", "ada@example.com", "pro"))
        self.assertEqual(lic.updates_until, dt.date(2027, 11, 1))

    def test_survives_email_mangling(self):
        text = self.licence().replace("\n", "\r\n   ")
        self.assertEqual(licensing.parse("Your licence:\r\n" + text + "\r\nThanks!").licensee, "Ada Lovelace")

    def test_edited_licence_is_rejected(self):
        text = self.licence()
        token = "".join(text.strip().splitlines()[1:-1])
        body, sig = token.split(".")
        d = json.loads(licensing._b64d(body))
        d["licensee"] = "Mallory"
        forged = licensing._b64e(json.dumps(d, separators=(",", ":"), sort_keys=True).encode()) + "." + sig
        with self.assertRaisesRegex(licensing.LicenceError, "wasn’t issued by PahalSoft"):
            licensing.parse(forged)

    def test_other_signer_is_rejected(self):
        other = licensing.encode(details(), Ed25519PrivateKey.generate())
        with self.assertRaises(licensing.LicenceError):
            licensing.parse(other)

    def test_wrong_product_and_version(self):
        with self.assertRaisesRegex(licensing.LicenceError, "different product"):
            licensing.parse(self.licence(product="other-app"))
        with self.assertRaisesRegex(licensing.LicenceError, "newer version"):
            licensing.parse(self.licence(v=2))

    def test_junk(self):
        for junk in ("", "hello", "a.b.c", licensing.BEGIN + "\n!!!.###\n" + licensing.END):
            with self.assertRaises(licensing.LicenceError):
                licensing.parse(junk)

    def test_lifetime_updates(self):
        lic = licensing.parse(self.licence(updates_until=None))
        self.assertIsNone(lic.updates_until)
        self.assertTrue(lic.covers(dt.date(2099, 1, 1)))

    def test_embedded_public_key_is_real(self):
        self._pk.stop()
        try:
            self.assertEqual(len(base64.b64decode(licensing.PUBLIC_KEY_B64)), 32)
            licensing.public_key()          # loads without error
        finally:
            self._pk.start()


class TestStatus(Base):
    def test_free_by_default(self):
        st = licensing.status()
        self.assertEqual(st.state, "free")
        self.assertFalse(st.active)

    def test_trial_runs_then_ends_once(self):
        now = time.time()
        st = licensing.start_trial(now)
        self.assertEqual((st.state, st.trial_days_left), ("trial", 14))
        self.assertTrue(st.active)
        self.assertEqual(licensing.status(now + 13.5 * DAY).trial_days_left, 1)
        self.assertEqual(licensing.status(now + 14 * DAY).state, "trial_over")
        self.assertFalse(licensing.can_start_trial())
        with self.assertRaises(licensing.LicenceError):
            licensing.start_trial(now + 20 * DAY)

    def test_licence_install_and_remove(self):
        lic = licensing.install(self.licence())
        self.assertEqual(lic.licensee, "Ada Lovelace")
        path = licensing.CONFIG_DIR / "licence.key"
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        st = licensing.status()
        self.assertEqual(st.state, "licensed")
        self.assertIn("Ada Lovelace", st.message)
        licensing.remove()
        self.assertEqual(licensing.status().state, "free")

    def test_bad_licence_is_not_saved(self):
        with self.assertRaises(licensing.LicenceError):
            licensing.install("not a licence")
        self.assertFalse((licensing.CONFIG_DIR / "licence.key").exists())

    def test_licence_beats_trial(self):
        licensing.start_trial(time.time() - 30 * DAY)
        licensing.install(self.licence())
        self.assertEqual(licensing.status().state, "licensed")

    def test_release_after_updates_window_is_not_covered(self):
        licensing.install(self.licence(updates_until="2026-01-01"))
        st = licensing.status()
        self.assertEqual(st.state, "not_covered")
        self.assertFalse(st.active)
        self.assertIn("1 January 2026", st.message)

    def test_damaged_saved_licence_falls_back_to_free(self):
        licensing.CONFIG_DIR.mkdir(parents=True)
        (licensing.CONFIG_DIR / "licence.key").write_text("garbage")
        st = licensing.status()
        self.assertEqual(st.state, "free")
        self.assertIn("can’t be used", st.message)


HAS_ADDON = any((d / "spruce_pro" / "__init__.py").is_file() for d in pro.ADDON_DIRS)


class TestOpenCore(Base):
    def setUp(self):
        super().setUp()
        pro._addon, pro._searched = None, False

    def tearDown(self):
        pro._addon, pro._searched = None, False
        super().tearDown()

    def test_free_edition_switch(self):
        with mock.patch.dict(os.environ, {"SPRUCE_NO_PRO": "1"}):
            self.assertIsNone(pro.addon())
            self.assertFalse(pro.unlocked())

    @unittest.skipUnless(HAS_ADDON, "the Pro add-on isn't in this checkout")
    def test_locked_without_licence_even_with_addon(self):
        self.assertTrue(pro.installed())
        self.assertFalse(pro.unlocked())
        self.assertIsNone(pro.page("performance"))
        self.assertIsNone(pro.files_tab("duplicates"))

    @unittest.skipUnless(HAS_ADDON, "the Pro add-on isn't in this checkout")
    def test_unlocked_with_trial(self):
        licensing.start_trial()
        self.assertTrue(pro.unlocked())

    def test_trial_without_addon_unlocks_nothing(self):
        """The free core alone: a trial or licence changes nothing without the add-on."""
        with mock.patch.object(pro, "ADDON_DIRS", []):
            licensing.start_trial()
            self.assertTrue(pro.status().active)
            self.assertFalse(pro.installed())
            self.assertFalse(pro.unlocked())
            self.assertIsNone(pro.page("cloud"))
            self.assertEqual(pro.preference_groups(None), [])

    def test_background_scan_needs_pro(self):
        self.assertEqual(pro.run_cli(["spruce", "--background-scan"]), 0)   # refused quietly, nothing run


if __name__ == "__main__":
    unittest.main()
