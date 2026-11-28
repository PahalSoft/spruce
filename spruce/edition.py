"""Which edition of Spruce is running: the full app, or the sandboxed Flatpak edition.

Flatpak's sandbox can't run the admin helper, see other apps' processes or reach
system files, so the Flatpak edition leaves out everything that needs those:
system cleanup, the uninstaller, updates, performance and security checks, the
weekly check and the top-bar monitor. What remains works on your home folder.
"""
from __future__ import annotations

import os
from pathlib import Path

# SPRUCE_SANDBOXED=1 shows the Flatpak edition outside Flatpak, for testing.
SANDBOXED = Path("/.flatpak-info").exists() or os.environ.get("SPRUCE_SANDBOXED") == "1"

# Sidebar pages the sandboxed edition keeps.
SANDBOX_PAGES = {"scan", "cleanup", "space", "files", "cloud"}

# Inside the sandbox "/" is the sandbox itself, so measure the drive that holds your home.
DISK_PATH = str(Path.home()) if SANDBOXED else "/"


# Wording that names Ubuntu only where Spruce really is the Ubuntu app. The Flatpak
# edition runs on any distribution and measures the drive that holds your home.
DRIVE_LABEL = "Your drive" if SANDBOXED else "Ubuntu drive"
TAGLINE = ("Keep your home folder clean and see what fills your drive." if SANDBOXED
           else "Keep your Ubuntu system clean, fast and safe.")


def page_allowed(key: str) -> bool:
    return not SANDBOXED or key in SANDBOX_PAGES


def rule_allowed(rule) -> bool:
    """Cleanup items the sandbox can do safely: in your home folder, no admin helper,
    no commands on the host, and no "close this app first" check (the sandbox can't
    see whether a browser is running, so its cache is never offered there)."""
    if not SANDBOXED:
        return True
    return not rule.needs_admin and rule.kind != "docker_images" and not rule.close_apps
