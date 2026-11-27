"""Install, enable and remove the Spruce Monitor top-bar extension, and the app launcher."""
from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

HOME = Path.home()
UUID = "spruce-monitor@spruce.app"
PROJECT_ROOT = Path(__file__).resolve().parent.parent  # where `python3 -m spruce` runs from
SOURCE = PROJECT_ROOT / "data" / "extension" / UUID
DATA = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share")
TARGET = DATA / "gnome-shell/extensions" / UUID
SYSTEM_EXT = Path("/usr/share/gnome-shell/extensions") / UUID    # from the .deb
LAUNCHER = DATA / "applications/com.pahalsoft.Spruce.desktop"


def launcher_text() -> str:
    exe = sys.executable
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Spruce\n"
        "Comment=Clean caches and junk, and see what fills your drive\n"
        f"Exec={exe} -m spruce\n"
        f"Path={PROJECT_ROOT}\n"
        "Icon=edit-clear-all\n"
        "Terminal=false\n"
        "Categories=Utility;\n"
        "StartupWMClass=com.pahalsoft.Spruce\n"
        "Actions=smart-scan;\n\n"
        "[Desktop Action smart-scan]\n"
        "Name=Run Smart Scan\n"
        f"Exec={exe} -m spruce --smart-scan\n"
    )


OLD_DESKTOP_ID = "app.spruce.Spruce.desktop"        # before 0.7.0
NEW_DESKTOP_ID = "com.pahalsoft.Spruce.desktop"


def migrate_old_app_id(run=subprocess.run) -> bool:
    """Carry a dock icon pinned under the old app ID over to the new one, and remove the
    old source-checkout launcher. Safe to call every start; returns True if it changed anything."""
    changed = False
    old_launcher = DATA / "applications" / OLD_DESKTOP_ID
    try:
        if old_launcher.is_file() and "-m spruce" in old_launcher.read_text():
            old_launcher.unlink()
            changed = True
    except OSError:
        pass
    try:
        got = run(["gsettings", "get", "org.gnome.shell", "favorite-apps"],
                  capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return changed
    if got.returncode != 0 or OLD_DESKTOP_ID not in got.stdout:
        return changed
    try:
        favs = ast.literal_eval(got.stdout.strip().removeprefix("@as "))
    except (ValueError, SyntaxError):
        return changed
    new = []
    for app in favs:
        app = NEW_DESKTOP_ID if app == OLD_DESKTOP_ID else app
        if app not in new:
            new.append(app)
    try:
        run(["gsettings", "set", "org.gnome.shell", "favorite-apps", str(new)], timeout=5)
    except (OSError, subprocess.SubprocessError):
        return changed
    return True


def install_launcher() -> None:
    """(Re)write the app launcher so it has the Run Smart Scan action the extension uses."""
    LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
    LAUNCHER.write_text(launcher_text())


def _gsettings_list(key: str) -> list[str]:
    out = subprocess.run(["gsettings", "get", "org.gnome.shell", key], capture_output=True, text=True).stdout
    out = out.strip().removeprefix("@as ")
    return [s.strip().strip("'") for s in out.strip("[]").split(",") if s.strip()]


def _gsettings_set(key: str, items: list[str]) -> None:
    value = "[" + ", ".join(f"'{i}'" for i in items) + "]"
    subprocess.run(["gsettings", "set", "org.gnome.shell", key, value], check=True)


def packaged() -> bool:
    from .engine import is_installed
    return is_installed() and (SYSTEM_EXT / "extension.js").exists()


def installed() -> bool:
    return (TARGET / "extension.js").exists() or packaged()


def enabled() -> bool:
    return installed() and UUID in _gsettings_list("enabled-extensions") \
        and UUID not in _gsettings_list("disabled-extensions")


def running() -> bool:
    """True when GNOME Shell has actually loaded it (it only notices new extensions after log in)."""
    out = subprocess.run(["gnome-extensions", "info", UUID], capture_output=True, text=True).stdout
    return "State: ACTIVE" in out or "State: ENABLED" in out


def install() -> str:
    """Copy the extension into place and enable it. Returns a status message."""
    if not packaged():                       # source checkout: copy into your home folder
        if not SOURCE.is_dir():
            raise FileNotFoundError(f"Extension files not found in {SOURCE}")
        install_launcher()
        if TARGET.exists():
            shutil.rmtree(TARGET)
        shutil.copytree(SOURCE, TARGET)
    on = [u for u in _gsettings_list("enabled-extensions") if u != UUID] + [UUID]
    _gsettings_set("enabled-extensions", on)
    _gsettings_set("disabled-extensions", [u for u in _gsettings_list("disabled-extensions") if u != UUID])
    subprocess.run(["gnome-extensions", "enable", UUID], capture_output=True)
    if running():
        return "The storage monitor is in your top bar"
    return "Installed. Log out and back in to see it in your top bar"


def uninstall() -> None:
    subprocess.run(["gnome-extensions", "disable", UUID], capture_output=True)
    _gsettings_set("enabled-extensions", [u for u in _gsettings_list("enabled-extensions") if u != UUID])
    if TARGET.exists():                      # only ever our own copy, never the packaged one
        shutil.rmtree(TARGET)
