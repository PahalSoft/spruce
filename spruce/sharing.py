"""Desktop sharing: whether a remote desktop (RDP) client mirrors this screen or gets a
screen of its own.

GNOME's Remote Desktop (Settings → System → Remote Desktop → Desktop Sharing) shows the
primary screen by default. In "extend" mode it creates a virtual monitor instead, so a
tablet or laptop connecting over RDP becomes a second screen. GNOME Settings doesn't show
this choice; it is the screen-share-mode key of org.gnome.desktop.remote-desktop.rdp.
"""
from __future__ import annotations

SCHEMA = "org.gnome.desktop.remote-desktop.rdp"
KEY = "screen-share-mode"
MIRROR, EXTEND = "mirror-primary", "extend"
MODES = (MIRROR, EXTEND)


def _settings():
    """The RDP settings, or None where this GNOME has no screen-share-mode (before GNOME 46)."""
    import gi
    gi.require_version("Gio", "2.0")
    from gi.repository import Gio
    source = Gio.SettingsSchemaSource.get_default()
    schema = source.lookup(SCHEMA, True) if source else None
    if schema is None or not schema.has_key(KEY):
        return None
    return Gio.Settings.new(SCHEMA)


def available() -> bool:
    from . import edition
    return not edition.SANDBOXED and _settings() is not None


def mode() -> str:
    s = _settings()
    return s.get_string(KEY) if s else MIRROR


def set_mode(value: str) -> None:
    if value not in MODES:
        raise ValueError(value)
    s = _settings()
    if s is None:
        raise RuntimeError("This version of GNOME can't extend the desktop over Remote Desktop")
    s.set_string(KEY, value)
    s.sync()


def sharing_on() -> bool:
    """Desktop Sharing is switched on in Settings."""
    s = _settings()
    return bool(s and s.get_boolean("enable"))


def status() -> str:
    if not sharing_on():
        return "Desktop Sharing is off (Settings → System → Remote Desktop)"
    return "Applies the next time a device connects"
