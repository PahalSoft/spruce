"""My Files engine: large and old files in your home folder (duplicates are in duplicates.py).

Only looks at your own files: hidden folders (app settings and caches) and
build/dependency folders are skipped. Removal always goes to the Trash.
"""
from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass
from pathlib import Path

HOME = Path.home()
MB = 1000 * 1000
# Folders that hold build output or downloaded dependencies, not your files.
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", "venv", ".gradle", ".dart_tool",
             "Pods", ".next", ".nuxt", ".cache", "site-packages", ".tox", ".mypy_cache"}
# Output folders skipped when they sit next to a project file (code build output).
BUILD_DIRS = {"build", "dist", "target", "out", "obj", "bin"}
PROJECT_MARKERS = ("pubspec.yaml", "package.json", "build.gradle", "build.gradle.kts", "settings.gradle",
                   "pom.xml", "Cargo.toml", "CMakeLists.txt", "Makefile", "pyproject.toml", "setup.py",
                   "go.mod", "Gemfile", "composer.json", "AndroidManifest.xml")


def is_build_output(parent: str, name: str) -> bool:
    return name in BUILD_DIRS and any(os.path.exists(os.path.join(parent, m)) for m in PROJECT_MARKERS)


@dataclass
class FileInfo:
    path: str
    size: int
    mtime: float
    atime: float

    @property
    def last_used(self) -> float:
        return max(self.mtime, self.atime)

    @property
    def name(self) -> str:
        return os.path.basename(self.path)

    @property
    def folder(self) -> str:
        return os.path.dirname(self.path)


def walk_files(root: Path = HOME, include_hidden: bool = False, cancelled=None, progress=None):
    """Yield (path, stat) for regular files under root, skipping hidden and build folders."""
    stack, seen, count, last = [str(root)], 0, 0, 0.0
    while stack:
        if cancelled and cancelled():
            return
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    if not include_hidden and e.name.startswith("."):
                        continue
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.name not in SKIP_DIRS and not is_build_output(d, e.name):
                                stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            count += 1
                            yield e.path, e.stat(follow_symlinks=False)
                    except OSError:
                        pass
        except OSError:
            pass
        if progress and time.monotonic() - last > 0.25:
            last = time.monotonic()
            progress(count)


def collect_large(root: Path = HOME, floor: int = 10 * MB, cancelled=None, progress=None) -> list[FileInfo]:
    """All files at least `floor` bytes, largest first. Filter further with filter_large()."""
    out = [FileInfo(p, st.st_blocks * 512, st.st_mtime, st.st_atime)
           for p, st in walk_files(root, cancelled=cancelled, progress=progress)
           if st.st_blocks * 512 >= floor]
    out.sort(key=lambda f: f.size, reverse=True)
    return out


def filter_large(files: list[FileInfo], min_size: int, min_age_days: int = 0, now: float | None = None):
    cutoff = (now or time.time()) - min_age_days * 86400
    return [f for f in files if f.size >= min_size and (min_age_days == 0 or f.last_used < cutoff)]


def inside_home(path: str) -> bool:
    real = Path(os.path.realpath(path))
    return real != HOME and HOME in real.parents


def move_to_trash(paths: list[str]) -> tuple[int, list[str]]:
    """Move files/folders to the Trash. Returns (moved count, error messages)."""
    from gi.repository import Gio
    moved, errors = 0, []
    for p in paths:
        if not inside_home(p):
            errors.append(f"{p}: outside your home folder, not touched")
            continue
        try:
            Gio.File.new_for_path(p).trash(None)
            moved += 1
        except Exception as e:  # noqa: BLE001 - GLib.Error and friends
            errors.append(f"{os.path.basename(p)}: {getattr(e, 'message', e)}")
    return moved, errors

