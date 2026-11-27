"""Spruce Pro in the free app: locked screens, the licence dialog and the Preferences section.

Upgrade prompts appear only where a Pro feature would be — never in the middle
of cleaning, and never as a pop-up.
"""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import licensing, pro  # noqa: E402
from .ui_common import alert, esc, toast  # noqa: E402

PRO_LIST = "Duplicates, Similar Photos, Performance, Cloud, the weekly check and the top-bar monitor"


def open_buy_page(*_):
    Gio.AppInfo.launch_default_for_uri(licensing.BUY_URL, None)


def _refresh(widget: Gtk.Widget):
    root = widget.get_root()
    if root is not None and hasattr(root, "refresh_pro"):
        root.refresh_pro()


def start_trial(widget: Gtk.Widget):
    try:
        st = licensing.start_trial()
    except licensing.LicenceError as e:
        alert(widget, "Couldn’t start the trial", str(e))
        return
    toast(widget, f"Spruce Pro trial started — {st.trial_days_left} days, everything unlocked", timeout=6)
    _refresh(widget)


def enter_licence(widget: Gtk.Widget):
    """Dialog to paste a licence, or load it from the file attached to the purchase email."""
    buf = Gtk.TextBuffer()
    view = Gtk.TextView(buffer=buf, monospace=True, wrap_mode=Gtk.WrapMode.CHAR,
                        top_margin=8, bottom_margin=8, left_margin=8, right_margin=8)
    scroller = Gtk.ScrolledWindow(child=view, min_content_height=140, min_content_width=420,
                                  css_classes=["card"])
    open_btn = Gtk.Button(label="Open licence file…", halign=Gtk.Align.START, css_classes=["flat"])

    def opened(dialog, result):
        try:
            f = dialog.open_finish(result)
            ok, data, _etag = f.load_contents(None)
            buf.set_text(data.decode("utf-8", errors="replace"))
        except GLib.Error:
            pass                                        # cancelled, or unreadable: nothing to do
    open_btn.connect("clicked", lambda *_: Gtk.FileDialog(title="Open licence file").open(
        widget.get_root(), None, opened))
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.append(scroller)
    box.append(open_btn)

    def activate():
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        try:
            lic = licensing.install(text)
        except licensing.LicenceError as e:
            alert(widget, "That licence can’t be used", str(e))
            return
        toast(widget, f"Spruce Pro is active — thank you, {lic.licensee}!", timeout=6)
        _refresh(widget)

    alert(widget, "Enter your Spruce Pro licence",
          "Paste the licence block from your purchase email, or open the licence file attached to it. "
          "It’s checked on this computer — nothing is sent anywhere.",
          "Activate", destructive=False, on_confirm=activate, extra=box)


def _buttons(widget_for_actions: Gtk.Widget, st: licensing.Status) -> Gtk.Box:
    box = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
    if st.state in ("free", "trial_over", "not_covered") and licensing.can_start_trial():
        b = Gtk.Button(label=f"Try Pro free for {licensing.TRIAL_DAYS} days",
                       css_classes=["pill", "suggested-action"])
        b.connect("clicked", lambda *_: start_trial(widget_for_actions))
        box.append(b)
    enter = Gtk.Button(label="Enter licence…", css_classes=["pill"])
    enter.connect("clicked", lambda *_: enter_licence(widget_for_actions))
    box.append(enter)
    buy = Gtk.Button(label="Buy Spruce Pro", css_classes=["pill"] if box.get_first_child() is not enter
                     else ["pill", "suggested-action"])
    buy.connect("clicked", open_buy_page)
    box.append(buy)
    return box


class LockedPage(Adw.Bin):
    """Stands in for a Pro feature while Pro isn't active."""

    def __init__(self, key: str):
        super().__init__(vexpand=True)
        f = pro.FEATURES[key]
        st = pro.status()
        page = Adw.StatusPage(icon_name=f.icon, title=f"{f.title} is part of Spruce Pro")
        if st.active and not pro.installed():
            desc = (f"{f.summary}\n\nYour Pro {'licence' if st.state == 'licensed' else 'trial'} is active, but "
                    "the Spruce Pro add-on isn’t installed on this computer. Install the spruce-pro package "
                    "from your purchase email to use it.")
        else:
            desc = f"{f.summary}\n\nSpruce Pro also includes {PRO_LIST}. Buy once and keep it."
            if st.state in ("trial_over", "not_covered"):
                desc += f"\n\n{st.message}."
        page.set_description(desc)
        if not (st.active and not pro.installed()):
            page.set_child(_buttons(self, st))
        self.set_child(page)


def licence_group(window) -> Adw.PreferencesGroup:
    """The 'Spruce Pro' section at the top of Preferences."""
    st = pro.status()
    g = Adw.PreferencesGroup(title="Spruce Pro")
    if st.state == "licensed":
        lic = st.licence
        until = f"updates until {lic.updates_until:%d %B %Y}" if lic.updates_until else "updates for life"
        detail = f"{lic.email} · {until}"
    elif st.state == "trial":
        detail = f"Everything is unlocked. Includes {PRO_LIST}."
    else:
        detail = f"Unlocks {PRO_LIST}."
    if st.active and not pro.installed():
        detail += " The Spruce Pro add-on isn’t installed on this computer yet."
    row = Adw.ActionRow(title=esc(st.message), subtitle=esc(detail))
    row.set_subtitle_lines(0)
    row.add_prefix(Gtk.Image(icon_name="object-select-symbolic" if st.active else "starred-symbolic",
                             css_classes=["accent"] if st.active else []))
    g.add(row)

    actions = Adw.ActionRow(title="Licence")
    if st.state == "licensed":
        rm = Gtk.Button(label="Remove licence", valign=Gtk.Align.CENTER, css_classes=["flat"])

        def remove():
            licensing.remove()
            toast(window, "Licence removed from this computer")
            window.refresh_pro()
        rm.connect("clicked", lambda *_: alert(
            window, "Remove the licence from this computer?",
            "Pro features lock again here. Keep your purchase email — you can enter the licence again any time.",
            "Remove", on_confirm=remove))
        actions.add_suffix(rm)
    else:
        if st.state != "trial" and licensing.can_start_trial():
            t = Gtk.Button(label=f"Try free for {licensing.TRIAL_DAYS} days", valign=Gtk.Align.CENTER)
            t.connect("clicked", lambda *_: start_trial(window))
            actions.add_suffix(t)
        e = Gtk.Button(label="Enter licence…", valign=Gtk.Align.CENTER)
        e.connect("clicked", lambda *_: enter_licence(window))
        actions.add_suffix(e)
        b = Gtk.Button(label="Buy", valign=Gtk.Align.CENTER, css_classes=["suggested-action"])
        b.connect("clicked", open_buy_page)
        actions.add_suffix(b)
    g.add(actions)
    return g


def locked_preference_group() -> Adw.PreferencesGroup:
    """Weekly check and top-bar monitor, shown locked while Pro isn't active."""
    g = Adw.PreferencesGroup(title="Automation", description="Part of Spruce Pro.")
    for key in ("weekly_check", "top_bar"):
        f = pro.FEATURES[key]
        row = Adw.ActionRow(title=esc(f.title), subtitle=esc(f.summary), sensitive=False)
        row.set_subtitle_lines(0)
        row.add_suffix(Gtk.Image(icon_name="system-lock-screen-symbolic"))
        g.add(row)
    return g
