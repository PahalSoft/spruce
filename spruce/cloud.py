"""Cloud storage report: largest files in your cloud, and files you also keep locally.

Reads cloud drives that GNOME Online Accounts mounts in Files (Google Drive,
OneDrive) and, if installed, rclone remotes. It never changes anything in the
cloud: the only action offered is moving a *local* copy to the Trash.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import files

HOME = Path.home()
CLOUD_SCHEMES = ("google-drive", "onedrive", "owncloud", "nextcloud", "dav", "davs")
MIN_LOCAL_MATCH = 1_000_000          # only match local copies of files over 1 MB
MAX_FILES = 200_000


@dataclass
class CloudFile:
    source: str          # e.g. "Google Drive (you@gmail.com)"
    path: str            # display path inside the cloud
    size: int
    mtime: float
    uri: str = ""        # for "Open in Files"

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


@dataclass
class LocalCopy:
    cloud: CloudFile
    local: str


@dataclass
class CloudReport:
    sources: list[str] = field(default_factory=list)
    files: list[CloudFile] = field(default_factory=list)
    copies: list[LocalCopy] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(f.size for f in self.files)


# ------------------------------------------------------------------ sources

def gio_mounts() -> list[tuple[str, "object"]]:
    """(label, Gio.File root) for mounted cloud drives (Online Accounts)."""
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio
    out = []
    for mount in Gio.VolumeMonitor.get().get_mounts():
        root = mount.get_root()
        if root.get_uri_scheme() in CLOUD_SCHEMES:
            out.append((mount.get_name(), root))
    return out


def rclone_remotes() -> list[str]:
    if not shutil.which("rclone"):
        return []
    p = subprocess.run(["rclone", "listremotes"], capture_output=True, text=True, timeout=30)
    return [r.strip() for r in p.stdout.splitlines() if r.strip().endswith(":")]


def available() -> list[str]:
    return [label for label, _ in gio_mounts()] + [f"{r} (rclone)" for r in rclone_remotes()]


# ------------------------------------------------------------------ listing

def list_gio(label: str, root, progress=None, cancelled=None) -> list[CloudFile]:
    """Walk a Gio location (works for cloud mounts and, in tests, local folders)."""
    from gi.repository import Gio
    attrs = "standard::display-name,standard::type,standard::size,time::modified,standard::is-hidden"
    out, stack = [], [(root, "")]
    while stack and len(out) < MAX_FILES:
        if cancelled and cancelled():
            break
        folder, display = stack.pop()
        try:
            enum = folder.enumerate_children(attrs, Gio.FileQueryInfoFlags.NONE, None)
        except Exception:  # noqa: BLE001 - unreadable folder: skip it
            continue
        for info in enum:
            name = info.get_display_name()
            child = folder.get_child(info.get_name())
            path = f"{display}/{name}"
            if info.get_file_type() == Gio.FileType.DIRECTORY:
                stack.append((child, path))
            elif info.get_file_type() == Gio.FileType.REGULAR:
                mt = info.get_modification_date_time()
                out.append(CloudFile(label, path, info.get_size(), mt.to_unix() if mt else 0, child.get_uri()))
        if progress:
            progress(len(out), display or "/")
    return out


def list_rclone(remote: str, cancelled=None) -> list[CloudFile]:
    p = subprocess.run(["rclone", "lsjson", "-R", "--files-only", "--no-mimetype", remote],
                       capture_output=True, text=True, timeout=3600)
    out = []
    for item in json.loads(p.stdout or "[]")[:MAX_FILES]:
        try:
            mt = time.mktime(time.strptime(item["ModTime"][:19], "%Y-%m-%dT%H:%M:%S"))
        except (KeyError, ValueError):
            mt = 0
        out.append(CloudFile(f"{remote} (rclone)", "/" + item["Path"], int(item.get("Size", 0)), mt))
    return out


def find_local_copies(cloud: list[CloudFile], roots: list[Path] | None = None, cancelled=None) -> list[LocalCopy]:
    """Local files with the same name and size as a cloud file."""
    wanted: dict[tuple[str, int], CloudFile] = {}
    for f in cloud:
        if f.size >= MIN_LOCAL_MATCH:
            wanted.setdefault((f.name.lower(), f.size), f)
    copies = []
    for root in roots or [HOME]:
        for p, st in files.walk_files(root, cancelled=cancelled):
            hit = wanted.get((os.path.basename(p).lower(), st.st_size))
            if hit:
                copies.append(LocalCopy(hit, p))
    copies.sort(key=lambda c: c.cloud.size, reverse=True)
    return copies


def scan(progress=None, cancelled=None) -> CloudReport:
    r = CloudReport()
    for label, root in gio_mounts():
        r.sources.append(label)
        try:
            r.files += list_gio(label, root, progress, cancelled)
        except Exception as e:  # noqa: BLE001
            r.errors[label] = str(e)
    for remote in rclone_remotes():
        label = f"{remote} (rclone)"
        r.sources.append(label)
        try:
            r.files += list_rclone(remote, cancelled)
        except Exception as e:  # noqa: BLE001
            r.errors[label] = str(e)
    r.files.sort(key=lambda f: f.size, reverse=True)
    if r.files:
        r.copies = find_local_copies(r.files, cancelled=cancelled)
    return r
