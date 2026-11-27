import os
import tempfile
import time
import unittest
from pathlib import Path

from spruce import engine


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self._home = engine.HOME
        engine.HOME = self.home

    def tearDown(self):
        engine.HOME = self._home
        self.tmp.cleanup()

    def write(self, rel, size=5000, age_days=0):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x" * size)
        if age_days:
            t = time.time() - age_days * 86400
            os.utime(p, (t, t))
        return p

    def rule(self, **kw):
        base = dict(id="t", title="T", group="user", kind="paths", description="d")
        base.update(kw)
        return engine.Rule(**base)


class TestRules(Base):
    def test_shipped_rules_load(self):
        rules = engine.load_rules()
        self.assertGreater(len(rules), 10)
        self.assertEqual(len({r.id for r in rules}), len(rules), "rule ids must be unique")

    def test_system_kinds_match_helper(self):
        from spruce import helper
        system = {r.kind for r in engine.load_rules() if r.needs_admin}
        self.assertLessEqual(system, set(helper.ACTIONS))

    def test_bad_kind_rejected(self):
        bad = Path(self.tmp.name) / "bad.toml"
        bad.write_text('[[rule]]\nid="x"\ntitle="x"\ngroup="system"\nkind="paths"\ndescription="x"\n')
        with self.assertRaises(ValueError):
            engine.load_rules(bad)


class TestSizes(Base):
    def test_parse_size(self):
        self.assertEqual(engine.parse_size("1.5G"), int(1.5 * 1024 ** 3))
        self.assertEqual(engine.parse_size("1.486GB", base=1000), 1_486_000_000)
        self.assertEqual(engine.parse_size("20.48kB (1%)", base=1000), 20480)
        self.assertEqual(engine.parse_size("0B"), 0)

    def test_paths_rule_measures_and_cleans(self):
        self.write(".cache/thumbnails/a.png")
        self.write(".cache/thumbnails/large/b.png")
        keep = self.write(".cache/other/c")
        rule = self.rule(paths=[str(self.home / ".cache/thumbnails")])
        res = engine.measure(rule, [rule])
        self.assertGreater(res.size, 0)
        engine.clean_user(res, [rule])
        self.assertFalse((self.home / ".cache/thumbnails").exists())
        self.assertTrue(keep.exists())

    def test_refuses_outside_home(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        rule = self.rule(paths=[str(outside)])
        with self.assertRaises(RuntimeError):
            engine.clean_user(engine.ScanResult(rule, size=1), [rule])
        self.assertTrue(outside.exists())

    def test_refuses_home_itself(self):
        rule = self.rule(paths=[str(self.home)])
        with self.assertRaises(RuntimeError):
            engine.clean_user(engine.ScanResult(rule, size=1), [rule])

    def test_older_skips_recent_and_other_rules(self):
        old = self.write(".cache/app/old", age_days=60)
        new = self.write(".cache/app/new")
        covered = self.write(".cache/thumbnails/old", age_days=60)
        older = self.rule(id="o", kind="older", paths=[str(self.home / ".cache")], days=30)
        thumbs = self.rule(id="th", paths=[str(self.home / ".cache/thumbnails")])
        res = engine.measure(older, [older, thumbs])
        self.assertEqual(res.size, old.stat().st_blocks * 512)
        engine.clean_user(res, [older, thumbs])
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertTrue(covered.exists())

    def test_blocked_rule_is_not_cleaned(self):
        self.write(".cache/x/a")
        rule = self.rule(paths=[str(self.home / ".cache/x")])
        res = engine.ScanResult(rule, size=10, blocked="Close it")
        self.assertFalse(res.cleanable)
        with self.assertRaises(RuntimeError):
            engine.clean_user(res, [rule])
        self.assertTrue((self.home / ".cache/x/a").exists())

    def test_running_apps_detects_self(self):
        comm = Path("/proc/self/comm").read_text().strip()
        self.assertIn(comm, engine.running_apps([comm, "no-such-app-xyz"]))


if __name__ == "__main__":
    unittest.main()
