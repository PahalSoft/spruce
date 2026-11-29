"""Reopen the apps you had open, when you log in.

Spruce's GNOME Shell extension remembers which apps have windows open (it writes
~/.local/state/spruce/open-apps.json once the list has settled, so apps closing during
shut down don't count). At log in, a login item runs `spruce --reopen-apps`, which
starts them again. Apps place their own windows, and what's inside them (tabs, files)
is up to each app.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import monitor, schedule

HOME = Path.home()
STATE = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "spruce/open-apps.json"
CONFIG_HOME = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
LOGIN_ITEM = CONFIG_HOME / "autostart/com.pahalsoft.Spruce.ReopenApps.desktop"
SPRUCE_ID = "com.pahalsoft.Spruce.desktop"
MAX_AGE = 14 * 86400          # a list older than this is from a session long ago: ignore it
DELAY = 3                     # seconds after log in before reopening
SPACING = 0.6                 # seconds between apps, so they don't all start at once


def login_item_text() -> str:
    command = " ".join(schedule.spruce_command())
    where = "" if command == "/usr/bin/spruce" else f"Path={schedule.PROJECT_ROOT}\n"
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Spruce: reopen your apps\n"
        "Comment=Reopens the apps you had open when you last logged out\n"
        f"Exec={command} --reopen-apps\n"
        f"{where}"
        "NoDisplay=true\n"
        "Terminal=false\n"
        f"X-GNOME-Autostart-Delay={DELAY}\n"
    )


def is_enabled() -> bool:
    return LOGIN_ITEM.exists() and monitor.feature_on("reopen_apps")


def status() -> str:
    if not is_enabled():
        return "Off"
    if not monitor.running():
        return "On. It starts remembering after you log out and back in"
    saved = saved_apps()
    if saved is None:
        return "On. Your open apps will be remembered in a minute"
    return f"On · remembering {len(saved)} app{'s' if len(saved) != 1 else ''}"


def enable() -> str:
    LOGIN_ITEM.parent.mkdir(parents=True, exist_ok=True)
    LOGIN_ITEM.write_text(login_item_text())
    return monitor.set_feature("reopen_apps", True) or "Turned on"


def disable() -> None:
    LOGIN_ITEM.unlink(missing_ok=True)
    monitor.set_feature("reopen_apps", False)


# ------------------------------------------------------------ choosing what to reopen

def saved_apps(now: float | None = None) -> list[str] | None:
    """The apps open at the end of the last session, or None if there is no recent list."""
    try:
        data = json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None
    now = time.time() if now is None else now
    if not isinstance(data.get("apps"), list) or now - float(data.get("saved", 0)) > MAX_AGE:
        return None
    return [a for a in data["apps"] if isinstance(a, str)]


def autostart_ids(dirs=None) -> set[str]:
    """Apps that already start by themselves at log in (reopening them would open them twice)."""
    if dirs is None:
        system = [Path(d) / "autostart" for d in
                  (os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":")]
        dirs = [CONFIG_HOME / "autostart", *system]
    ids, hidden = set(), set()
    for d in dirs:
        try:
            entries = sorted(Path(d).glob("*.desktop"))
        except OSError:
            continue
        for f in entries:
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            if "\nHidden=true" in text or "\nX-GNOME-Autostart-enabled=false" in text:
                hidden.add(f.name)          # a user's copy that switches a system one off
            elif f.name not in hidden:
                ids.add(f.name)
    return ids - hidden


def to_reopen(saved: list[str], autostarted: set[str], exists) -> list[str]:
    """Saved apps minus Spruce, ones that start by themselves and ones no longer installed."""
    out = []
    for app_id in saved:
        if app_id == SPRUCE_ID or app_id in autostarted or app_id in out or not exists(app_id):
            continue
        out.append(app_id)
    return out


def reopen(launch=None, exists=None, sleep=time.sleep) -> list[str]:
    """Start the remembered apps. Returns the ones started."""
    if launch is None or exists is None:
        import gi
        gi.require_version("Gio", "2.0")
        from gi.repository import Gio

        def exists(app_id):  # noqa: F811 - the real check
            return Gio.DesktopAppInfo.new(app_id) is not None

        def launch(app_id):  # noqa: F811
            Gio.DesktopAppInfo.new(app_id).launch([], None)
    saved = saved_apps()
    if not saved:
        return []
    started = []
    for app_id in to_reopen(saved, autostart_ids(), exists):
        try:
            launch(app_id)
            started.append(app_id)
        except Exception as e:  # noqa: BLE001 - one app failing shouldn't stop the rest
            print(f"spruce: couldn't reopen {app_id}: {e}", flush=True)
        sleep(SPACING)
    return started
