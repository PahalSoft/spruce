"""Open core: which features are Spruce Pro, and loading the Pro add-on.

The free core (GPL) knows the *names* of the Pro features, so it can show them
as locked with an honest explanation. Their code lives in the separate
`spruce_pro` add-on, which is only loaded while a licence or trial is active.

Set SPRUCE_NO_PRO=1 to run a source checkout as the free edition.
"""
from __future__ import annotations

import importlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from . import licensing

API_VERSION = 1      # must match spruce_pro.API_VERSION

# Where the add-on can live: next to a source checkout, or installed by the spruce-pro package.
ADDON_DIRS = [Path(__file__).resolve().parent.parent / "pro", Path("/usr/share/spruce-pro")]


@dataclass(frozen=True)
class Feature:
    title: str
    icon: str
    summary: str


FEATURES = {
    "duplicates": Feature(
        "Duplicates", "edit-copy-symbolic",
        "Find exact copies of your files by comparing their contents. One copy of each is always kept."),
    "similar_photos": Feature(
        "Similar Photos", "image-x-generic-symbolic",
        "Find resized, re-saved and near-identical photos, and keep the sharpest of each."),
    "performance": Feature(
        "Performance", "power-profile-performance-symbolic",
        "See what uses your memory and processor, switch off startup apps, and find out why startup is slow."),
    "cloud": Feature(
        "Cloud", "folder-remote-symbolic",
        "See what fills your Google Drive or OneDrive, and which files you also keep on this computer."),
    "weekly_check": Feature(
        "Weekly check", "alarm-symbolic",
        "A weekly check that measures junk, updates and security, and tells you when something needs a look."),
    "top_bar": Feature(
        "Top-bar monitor", "drive-harddisk-symbolic",
        "Free space, memory and processor in the top bar, with a warning when the drive is nearly full."),
}

_addon = None
_searched = False


def addon():
    """The spruce_pro module, or None if the add-on isn't installed (or is the wrong version)."""
    global _addon, _searched
    if _searched:
        return _addon
    _searched = True
    if os.environ.get("SPRUCE_NO_PRO"):
        return None
    for d in ADDON_DIRS:
        if (d / "spruce_pro" / "__init__.py").is_file():
            if str(d) not in sys.path:
                sys.path.insert(0, str(d))
            try:
                mod = importlib.import_module("spruce_pro")
            except Exception:  # noqa: BLE001 - a broken add-on must not break the free app
                return None
            if getattr(mod, "API_VERSION", None) == API_VERSION:
                _addon = mod
            return _addon
    return None


def installed() -> bool:
    return addon() is not None


def status() -> licensing.Status:
    return licensing.status()


def unlocked() -> bool:
    """Pro features can run: the add-on is installed and a licence or trial is active."""
    return installed() and status().active


def page(key: str):
    return addon().page(key) if unlocked() else None


def files_tab(key: str):
    return addon().files_tab(key) if unlocked() else None


def preference_groups(window) -> list:
    return addon().preference_groups(window) if unlocked() else []


def run_cli(argv: list[str]) -> int | None:
    """Let the add-on handle options like --background-scan. None means not handled."""
    if "--background-scan" in argv and not unlocked():
        print("The weekly check is part of Spruce Pro, and Pro isn't active on this computer.", file=sys.stderr)
        return 0
    return addon().cli(argv) if unlocked() else None
