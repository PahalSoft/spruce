"""Preferences: weekly check, top-bar monitor, reopening apps at log in, desktop sharing."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .ui_common import ago, fmt  # noqa: E402

from . import monitor, reopen, schedule, sharing, tablet  # noqa: E402


def weekly_status() -> str:
    parts = []
    if schedule.is_enabled():
        nxt = schedule.next_run()
        parts.append(f"Next check: {nxt}" if nxt else "Scheduled")
    else:
        parts.append("Off")
    last = schedule.last_scan()
    if last:
        parts.append(f"last check {ago(last['time'])}: {fmt(last['junk'])} junk, "
                     f"{last['updates']} updates, {len(last['security'])} security issues")
    return " · ".join(parts)


def monitor_status() -> str:
    if not monitor.enabled():
        return "Off"
    return "On" if monitor.running() else "Turned on; log out and back in to see it"


def groups(window) -> list[Adw.PreferencesGroup]:
    def toast(text, timeout=4):
        window.toasts.add_toast(Adw.Toast(title=text, timeout=timeout))

    weekly = Adw.PreferencesGroup(
        title="Weekly check",
        description="Every Monday morning (or at the next startup if the computer was off) Spruce measures "
                    "junk, updates, security and free space, and notifies you if something needs a look. "
                    "It never deletes anything by itself.")
    sw = Adw.SwitchRow(title="Check every week", active=schedule.is_enabled())
    status = Adw.ActionRow(title="Status", subtitle=weekly_status())

    def toggle_weekly(row, _p):
        try:
            schedule.enable() if row.get_active() else schedule.disable()
        except Exception as e:  # noqa: BLE001
            toast(f"Couldn't change the weekly check: {e}")
        status.set_subtitle(weekly_status())
    sw.connect("notify::active", toggle_weekly)
    weekly.add(sw)
    weekly.add(status)

    bar = Adw.PreferencesGroup(
        title="Top bar",
        description="Shows free space in the top bar, with memory and processor use in its menu, and warns "
                    "you when the drive is over 90% full.")
    mon = Adw.SwitchRow(title="Storage monitor in the top bar", active=monitor.enabled(),
                        subtitle=monitor_status())

    def toggle_monitor(row, _p):
        try:
            message = monitor.set_feature("monitor", row.get_active())
            if message:
                toast(message, timeout=6)
        except Exception as e:  # noqa: BLE001
            toast(f"Couldn't change the top bar monitor: {e}")
        row.set_subtitle(monitor_status())
    mon.connect("notify::active", toggle_monitor)
    bar.add(mon)

    login = Adw.PreferencesGroup(
        title="When you log in",
        description="Like on a Mac: the apps you had open when you shut down or logged out open again. "
                    "Each app decides where its windows go and what's inside them, such as your browser tabs.")
    again = Adw.SwitchRow(title="Reopen the apps you had open", active=reopen.is_enabled(),
                          subtitle=reopen.status())

    def toggle_reopen(row, _p):
        try:
            if row.get_active():
                toast(reopen.enable(), timeout=6)
            else:
                reopen.disable()
        except Exception as e:  # noqa: BLE001
            toast(f"Couldn't change reopening apps: {e}")
        row.set_subtitle(reopen.status())
    again.connect("notify::active", toggle_reopen)
    login.add(again)
    groups = [weekly, bar, login]
    if sharing.available():
        groups.append(sharing_group(toast, window))
    return groups


SHARE_CHOICES = [(sharing.MIRROR, "Mirror"), (sharing.EXTEND, "Extend")]


def sharing_group(toast, window=None) -> Adw.PreferencesGroup:
    group = Adw.PreferencesGroup(
        title="Desktop sharing",
        description="When a tablet or another computer connects with Remote Desktop (RDP), Mirror shows it "
                    "this screen; Extend makes it a second screen, with its own windows.")
    row = Adw.ComboRow(title="Remote Desktop shows", subtitle=sharing.status(),
                       model=Gtk.StringList.new([label for _v, label in SHARE_CHOICES]))
    values = [v for v, _l in SHARE_CHOICES]
    current = sharing.mode()
    row.set_selected(values.index(current) if current in values else 0)

    def changed(r, _p):
        try:
            sharing.set_mode(values[r.get_selected()])
            toast("Saved. It applies the next time a device connects", timeout=5)
        except Exception as e:  # noqa: BLE001
            toast(f"Couldn't change desktop sharing: {e}")
    row.connect("notify::selected", changed)
    group.add(row)

    if tablet.available() and window is not None:
        usb = Adw.ActionRow(title="Use a tablet as a screen",
                            subtitle="Connect an Android tablet with a USB cable: faster than Wi-Fi",
                            activatable=True)
        usb.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))

        def open_tablet(_r):
            from .ui_tablet import TabletPage
            dialog = getattr(window, "_prefs", None)
            if dialog is not None:
                dialog.push_subpage(TabletPage(toast))
        usb.connect("activated", open_tablet)
        group.add(usb)
    return group
