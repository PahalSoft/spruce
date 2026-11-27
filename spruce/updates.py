"""Updates engine: available updates from apt, Snap, Flatpak and firmware (fwupd)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

SOURCES = {
    "apt": "Ubuntu packages",
    "snap": "Snap apps",
    "flatpak": "Flatpak apps",
    "firmware": "Device firmware",
}
# Admin-helper action that installs each source's updates (firmware is done in its own app).
INSTALL_ACTION = {"apt": "apt_upgrade", "snap": "snap_refresh", "flatpak": "flatpak_update"}


@dataclass
class Update:
    source: str
    name: str
    current: str
    new: str


@dataclass
class UpdateReport:
    updates: list[Update] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)
    apt_checked: float = 0.0          # when apt last refreshed its package lists

    def by_source(self, source: str) -> list[Update]:
        return [u for u in self.updates if u.source == source]


def _run(cmd, timeout=90) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "LANG": "C"})
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired) as e:
        return -1, str(e)


def parse_apt(text: str) -> list[Update]:
    out = []
    for line in text.splitlines():
        m = re.match(r"^(\S+?)/\S+\s+(\S+)\s+\S+\s+\[upgradable from: ([^\]]+)\]", line)
        if m:
            out.append(Update("apt", m.group(1), m.group(3), m.group(2)))
    return out


def parse_snap(refresh_list: str, installed: str) -> list[Update]:
    current = {c[0]: c[1] for c in (l.split() for l in installed.splitlines()[1:]) if len(c) > 1}
    out = []
    for line in refresh_list.splitlines()[1:]:
        c = line.split()
        if len(c) >= 2:
            out.append(Update("snap", c[0], current.get(c[0], ""), c[1]))
    return out


def parse_flatpak(text: str) -> list[Update]:
    out = []
    for line in text.splitlines():
        c = line.split("\t")
        if c and c[0]:
            out.append(Update("flatpak", c[0], "", c[1] if len(c) > 1 else ""))
    return out


def parse_fwupd(text: str) -> list[Update]:
    try:
        devices = json.loads(text).get("Devices", [])
    except ValueError:
        return []
    out = []
    for d in devices:
        releases = d.get("Releases") or []
        if releases:
            out.append(Update("firmware", d.get("Name", "Device"), d.get("Version", ""),
                              releases[0].get("Version", "")))
    return out


def apt_last_checked() -> float:
    for p in ("/var/lib/apt/periodic/update-success-stamp", "/var/lib/apt/lists"):
        try:
            return Path(p).stat().st_mtime
        except OSError:
            pass
    return 0.0


def check() -> UpdateReport:
    """List available updates from the current package lists (no password needed)."""
    r = UpdateReport(apt_checked=apt_last_checked())
    code, out = _run(["apt", "list", "--upgradable"])
    r.updates += parse_apt(out)
    if shutil.which("snap"):
        _, installed = _run(["snap", "list"])
        code, out = _run(["snap", "refresh", "--list"])
        if code == 0:
            r.updates += parse_snap(out, installed)
        elif "All snaps up to date" not in out:
            r.errors["snap"] = "Could not check Snap updates"
    if shutil.which("flatpak"):
        code, out = _run(["flatpak", "remote-ls", "--updates", "--columns=application,version"])
        r.updates += parse_flatpak(out) if code == 0 else []
    if shutil.which("fwupdmgr"):
        code, out = _run(["fwupdmgr", "get-updates", "--json", "--no-unreported-check"], timeout=60)
        r.updates += parse_fwupd(out)
    return r


def available_sources() -> list[str]:
    tools = {"apt": "apt-get", "snap": "snap", "flatpak": "flatpak", "firmware": "fwupdmgr"}
    return [s for s, tool in tools.items() if shutil.which(tool)]
