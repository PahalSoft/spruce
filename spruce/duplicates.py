"""Duplicates: exact copies in your files, compared by content.

Uses the core file walker, so it skips the same hidden and build folders as
Large & Old. Removal goes through the core Trash helper.
"""
from __future__ import annotations

import hashlib
import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from .files import HOME, MB, FileInfo, walk_files

CHUNK = 1 << 20


@dataclass
class DuplicateGroup:
    size: int
    files: list[FileInfo] = field(default_factory=list)   # files[0] is the suggested one to keep

    @property
    def wasted(self) -> int:
        return self.size * (len(self.files) - 1)


def _hash(path: str, partial: bool) -> str | None:
    h = hashlib.blake2b(digest_size=20)
    try:
        with open(path, "rb") as fh:
            if partial:
                h.update(fh.read(64 * 1024))
                size = os.fstat(fh.fileno()).st_size
                if size > 128 * 1024:
                    fh.seek(size - 64 * 1024)
                    h.update(fh.read(64 * 1024))
            else:
                while chunk := fh.read(CHUNK):
                    h.update(chunk)
    except OSError:
        return None
    return h.hexdigest()


def _keep_score(f: FileInfo):
    """Lower is better to keep: avoid Downloads/temporary copies, prefer short paths and the oldest."""
    p = f.path.lower()
    return ("/downloads/" in p, " (1)" in p or "copy" in os.path.basename(p), len(f.path), f.mtime)


def find_duplicates(root: Path = HOME, min_size: int = 1 * MB, cancelled=None, progress=None) -> list[DuplicateGroup]:
    """Groups of files with identical content (size, then quick hash, then full hash)."""
    by_size: dict[int, list[FileInfo]] = defaultdict(list)
    inodes = set()
    for p, st in walk_files(root, cancelled=cancelled, progress=progress):
        if st.st_size < min_size or (st.st_dev, st.st_ino) in inodes:
            continue                                  # hard links are the same file, not copies
        inodes.add((st.st_dev, st.st_ino))
        by_size[st.st_size].append(FileInfo(p, st.st_size, st.st_mtime, st.st_atime))
    groups = []
    for size, files in by_size.items():
        if len(files) < 2:
            continue
        if cancelled and cancelled():
            return []
        for partial_group in _group_by(files, lambda f: _hash(f.path, True)):
            for full_group in _group_by(partial_group, lambda f: _hash(f.path, False)):
                groups.append(DuplicateGroup(size, sorted(full_group, key=_keep_score)))
    groups.sort(key=lambda g: g.wasted, reverse=True)
    return groups


def _group_by(files, key):
    buckets = defaultdict(list)
    for f in files:
        k = key(f)
        if k is not None:
            buckets[k].append(f)
    return [b for b in buckets.values() if len(b) > 1]


def check_keeps_one(groups: list[DuplicateGroup], selected: set[str]) -> list[DuplicateGroup]:
    """Groups where every copy is selected for removal (not allowed)."""
    return [g for g in groups if all(f.path in selected for f in g.files)]
