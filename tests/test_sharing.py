"""Desktop sharing mode. Changes run in a child process with GSETTINGS_BACKEND=memory, so the
real GNOME setting of whoever runs the tests is never touched."""
import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

from spruce import sharing

ROOT = Path(__file__).resolve().parent.parent
HAS_KEY = sharing._settings() is not None


def in_memory(code: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, GSETTINGS_BACKEND="memory")
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=30)


@unittest.skipUnless(HAS_KEY, "this GNOME has no RDP screen-share-mode")
class TestSharing(unittest.TestCase):
    def test_switching_modes(self):
        p = in_memory("""
            from spruce import sharing
            print(sharing.mode())
            sharing.set_mode(sharing.EXTEND)
            print(sharing.mode())
            sharing.set_mode(sharing.MIRROR)
            print(sharing.mode())
        """)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout.split(), ["mirror-primary", "extend", "mirror-primary"])

    def test_rejects_unknown_modes(self):
        p = in_memory("""
            from spruce import sharing
            try:
                sharing.set_mode("exten")
            except ValueError:
                print("refused")
        """)
        self.assertEqual(p.stdout.strip(), "refused", p.stderr)

    def test_status_says_when_sharing_is_off(self):
        p = in_memory("""
            from spruce import sharing
            print(sharing.status())
        """)
        self.assertIn("Desktop Sharing is off", p.stdout)


class TestWithoutTheSetting(unittest.TestCase):
    def test_hidden_when_gnome_lacks_it(self):
        from unittest import mock
        with mock.patch.object(sharing, "_settings", return_value=None):
            self.assertFalse(sharing.available())
            self.assertEqual(sharing.mode(), sharing.MIRROR)
            with self.assertRaises(RuntimeError):
                sharing.set_mode(sharing.EXTEND)


if __name__ == "__main__":
    unittest.main()
