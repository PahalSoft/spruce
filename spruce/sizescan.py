"""Folder size scanning for the Space Map. No GTK here, so worker processes start fast.

Measuring a folder means reading the details of every file in it. On a first scan
(nothing cached yet) that is mostly waiting for the drive, one file at a time. Big
folders are therefore split into subtrees that separate processes walk at the same
time, which keeps the drive busy. Threads don't help: Python's interpreter lock makes
them slower than one walker.
"""
from __future__ import annotations

import contextlib
import multiprocessing
import os
import stat
import sys
import time
import types

SMALL_FILE = 1 << 20          # files under 1 MiB are grouped per folder
SPLIT_TASKS = 48              # split the top of the tree until there are this many subtrees
SPLIT_DEPTH = 3               # ...but look at most this many levels down to find them
PARALLEL_MIN = 8              # fewer subtrees than this: not worth starting processes


class Node:
    __slots__ = ("name", "path", "size", "is_dir", "children", "parent", "group", "items")

    def __init__(self, name, path, size=0, is_dir=False, parent=None, group=False, items=1):
        self.name, self.path, self.size, self.is_dir = name, path, size, is_dir
        self.children: list[Node] = []
        self.parent, self.group = parent, group
        self.items = items        # files and folders this node stands for, itself included

    def __repr__(self):
        return f"Node({self.name!r}, {self.size})"


def list_dir(path: str, dev: int):
    """One folder's direct contents: (subfolder names, [(big file name, size)], small size, small count)."""
    dirs, big, small_size, small_count = [], [], 0, 0
    try:
        with os.scandir(path) as it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISDIR(st.st_mode):
                    if st.st_dev == dev:            # stay on this filesystem
                        dirs.append(e.name)
                else:
                    size = st.st_blocks * 512
                    if size >= SMALL_FILE:
                        big.append((e.name, size))
                    else:
                        small_size += size
                        small_count += 1
    except OSError:
        pass
    return dirs, big, small_size, small_count


def walk(path: str, dev: int) -> list[tuple]:
    """Every folder under `path` (included) as flat records, parents before children:
    (index of parent record or -1, folder name, big files, small size, small count).
    Flat, so sending it back from a worker process is cheap and never recursive."""
    out, stack = [], [(-1, path, os.path.basename(path))]
    while stack:
        parent, p, name = stack.pop()
        dirs, big, small_size, small_count = list_dir(p, dev)
        me = len(out)
        out.append((parent, name, big, small_size, small_count))
        stack.extend((me, os.path.join(p, d), d) for d in dirs)
    return out


def _walk_task(args):
    return args[0], walk(*args)


def _fill(node: Node, dirs, big, small_size, small_count) -> list[Node]:
    """Add one folder's files to `node`; return its subfolder nodes (also added)."""
    subs = [Node(d, os.path.join(node.path, d), is_dir=True, parent=node) for d in dirs]
    node.children.extend(subs)
    node.children.extend(Node(n, os.path.join(node.path, n), s, parent=node) for n, s in big)
    if small_count:
        label = f"{small_count} small file" + ("s" if small_count > 1 else "")
        node.children.append(Node(label, node.path, small_size, parent=node, group=True, items=small_count))
    return subs


def _attach(top: Node, records: list[tuple]) -> int:
    """Build the nodes for walk() records under `top` (the first record). Returns folders added."""
    nodes = [top]
    for i, (parent, name, big, small_size, small_count) in enumerate(records):
        if i:
            p = nodes[parent]
            node = Node(name, os.path.join(p.path, name), is_dir=True, parent=p)
            p.children.append(node)
            nodes.append(node)
        node = nodes[i]
        node.children.extend(Node(n, os.path.join(node.path, n), s, parent=node) for n, s in big)
        if small_count:
            label = f"{small_count} small file" + ("s" if small_count > 1 else "")
            node.children.append(Node(label, node.path, small_size, parent=node, group=True, items=small_count))
    return len(records)


def _total(top: Node) -> None:
    order, stack = [], [top]
    while stack:
        n = stack.pop()
        order.append(n)
        stack.extend(c for c in n.children if c.is_dir)
    for node in reversed(order):            # children come after parents in `order`
        node.size = sum(c.size for c in node.children)
        node.items = 1 + sum(c.items for c in node.children)
        node.children.sort(key=lambda c: c.size, reverse=True)


@contextlib.contextmanager
def _without_main_module():
    """Start worker processes without them re-importing the program's main script.

    multiprocessing normally re-runs the parent's __main__ in each worker. For Spruce
    that would be the launcher (or a test harness), and the workers only need this
    module, so hide __main__ while the pool starts."""
    real = sys.modules.get("__main__")
    sys.modules["__main__"] = types.ModuleType("__main__")
    try:
        yield
    finally:
        if real is not None:
            sys.modules["__main__"] = real


def _start_pool(workers: int):
    try:
        with _without_main_module():
            # forkserver: never fork the GTK process itself.
            return multiprocessing.get_context("forkserver").Pool(workers)
    except (OSError, ValueError):
        return None


def scan_tree(root: str, progress=None, cancelled=lambda: False, workers: int | None = None) -> Node | None:
    """Build a size tree of `root`, staying on its filesystem. Small files are grouped.

    `progress(folders, current_path)` is called now and then; `cancelled()` is checked
    between subtrees. Returns None if cancelled."""
    root = os.path.abspath(root)
    dev = os.lstat(root).st_dev
    top = Node(os.path.basename(root) or root, root, is_dir=True)
    count, last = 0, 0.0

    def tick(path):
        nonlocal last
        if progress and time.monotonic() - last > 0.2:
            last = time.monotonic()
            progress(count, path)

    # Walk the top levels here, until there are enough subtrees to share out.
    level = [top]
    for _ in range(SPLIT_DEPTH):
        nxt = []
        for node in level:
            if cancelled():
                return None
            nxt += _fill(node, *list_dir(node.path, dev))
            count += 1
            tick(node.path)
        level = nxt
        if len(level) >= SPLIT_TASKS or not level:
            break

    workers = workers or min(8, os.cpu_count() or 1)
    pool = None
    if len(level) >= PARALLEL_MIN and workers > 1:
        pool = _start_pool(workers)
    try:
        by_path = {n.path: n for n in level}
        tasks = [(n.path, dev) for n in level]
        results = (pool.imap_unordered(_walk_task, tasks, chunksize=1) if pool
                   else map(_walk_task, tasks))
        for path, records in results:
            if cancelled():
                return None
            count += _attach(by_path[path], records)
            tick(path)
    finally:
        if pool:
            pool.terminate()
    _total(top)
    return top
