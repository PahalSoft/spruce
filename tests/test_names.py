"""Every name a module uses is defined or imported there.

Catches the mistake behind 0.6.3's Duplicates crash: code moved between modules
kept calling a helper that the new module never imported. Plain Python only
notices when that line runs, which for UI code can be long after release.
"""
import ast
import builtins
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "spruce"


def undefined_names(source: str) -> set[str]:
    tree = ast.parse(source)
    defined = set(dir(builtins)) | {"__file__", "__name__"}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            defined |= {(a.asname or a.name).split(".")[0] for a in node.names}
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            defined.add(node.id)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            defined |= set(node.names)
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    return used - defined


class TestNames(unittest.TestCase):
    def test_check_finds_a_missing_import(self):
        self.assertEqual(undefined_names("def f():\n    clear(x := 1)\n"), {"clear"})

    def test_no_module_uses_an_undefined_name(self):
        for path in sorted(PACKAGE.glob("*.py")):
            with self.subTest(module=path.name):
                self.assertEqual(undefined_names(path.read_text()), set())


if __name__ == "__main__":
    unittest.main()
