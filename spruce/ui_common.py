"""Small UI helpers shared by Spruce's pages."""
from __future__ import annotations

import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk, Pango  # noqa: E402

fmt = GLib.format_size
esc = GLib.markup_escape_text


def spinner(**props) -> Gtk.Widget:
    """A loading spinner: libadwaita's where it has one (1.6+), GTK's on Ubuntu 24.04."""
    if hasattr(Adw, "Spinner"):
        return Adw.Spinner(**props)
    return Gtk.Spinner(spinning=True, **props)


def in_thread(work, done):
    """Run work() in a background thread, then done(result) on the UI thread.
    If work() raises, done() receives the exception."""
    def target():
        try:
            result = work()
        except Exception as e:  # noqa: BLE001
            result = e
        GLib.idle_add(done, result)
    threading.Thread(target=target, daemon=True).start()


def ago(ts: float) -> str:
    days = (time.time() - ts) / 86400
    if days < 1:
        return "today"
    if days < 2:
        return "yesterday"
    if days < 60:
        return f"{int(days)} days ago"
    if days < 730:
        return f"{int(days / 30)} months ago"
    return f"{int(days / 365)} years ago"


def home_rel(path) -> str:
    home = GLib.get_home_dir()
    s = str(path)
    return "~" + s[len(home):] if s.startswith(home + "/") else s


def show_in_folder(widget: Gtk.Widget, path: str):
    launcher = Gtk.FileLauncher.new(Gio.File.new_for_path(path))
    launcher.open_containing_folder(widget.get_root(), None, None)


def folder_button(path: str) -> Gtk.Button:
    b = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER,
                   tooltip_text="Show in Files", css_classes=["flat"])
    b.connect("clicked", lambda btn: show_in_folder(btn, path))
    return b


def size_label(size: int, dim=False) -> Gtk.Label:
    return Gtk.Label(label=fmt(size), valign=Gtk.Align.CENTER, width_chars=9, xalign=1,
                     css_classes=["numeric"] + (["dim-label"] if dim else []))


def alert(parent: Gtk.Widget, heading: str, body: str, action: str | None = None,
          destructive=True, on_confirm=None, extra: Gtk.Widget | None = None):
    """Show a dialog. With `action`, offers Cancel + action and calls on_confirm()."""
    dlg = Adw.AlertDialog(heading=heading, body=body)
    if extra:
        dlg.set_extra_child(extra)
    if action:
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("ok", action)
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                    else Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, r: r == "ok" and on_confirm and on_confirm())
    else:
        dlg.add_response("ok", "OK")
    dlg.present(parent)
    return dlg


def toast(widget: Gtk.Widget, text: str, timeout=4):
    root = widget.get_root()
    overlay = getattr(root, "toasts", None)
    if overlay:
        overlay.add_toast(Adw.Toast(title=text, timeout=timeout))


class Panel(Gtk.Stack):
    """Empty state -> busy spinner -> results, with an optional Stop button."""

    def __init__(self, icon: str, title: str, description: str, results: Gtk.Widget,
                 button: str | None = None, on_start=None, on_stop=None):
        super().__init__(vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.empty_page = Adw.StatusPage(icon_name=icon, title=title, description=description)
        if button:
            b = Gtk.Button(label=button, halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
            b.connect("clicked", lambda *_: on_start and on_start())
            self.empty_page.set_child(b)
        self.add_named(self.empty_page, "empty")

        self.busy_page = Adw.StatusPage(title="Working…")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        box.append(spinner(width_request=32, height_request=32))
        self.busy_label = Gtk.Label(css_classes=["dim-label"], ellipsize=Pango.EllipsizeMode.MIDDLE,
                                    max_width_chars=70)
        box.append(self.busy_label)
        if on_stop:
            stop = Gtk.Button(label="Stop", halign=Gtk.Align.CENTER, css_classes=["pill"])
            stop.connect("clicked", lambda *_: on_stop())
            box.append(stop)
        self.busy_page.set_child(box)
        self.add_named(self.busy_page, "busy")
        self.add_named(results, "results")

    def busy(self, title: str, detail: str = ""):
        self.busy_page.set_title(title)
        self.busy_label.set_label(detail)
        self.set_visible_child_name("busy")

    def detail(self, text: str):
        self.busy_label.set_label(text)

    def results(self):
        self.set_visible_child_name("results")

    def empty(self, title: str | None = None, description: str | None = None, icon: str | None = None):
        if title:
            self.empty_page.set_title(title)
        if description is not None:
            self.empty_page.set_description(description)
        if icon:
            self.empty_page.set_icon_name(icon)
        self.set_visible_child_name("empty")


def boxed_list() -> tuple[Gtk.ScrolledWindow, Gtk.ListBox]:
    lst = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE,
                      valign=Gtk.Align.START)
    clamp = Adw.Clamp(child=lst, maximum_size=900, margin_top=12, margin_bottom=24,
                      margin_start=12, margin_end=12)
    return Gtk.ScrolledWindow(child=clamp, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER), lst


def clear(listbox: Gtk.ListBox):
    while (row := listbox.get_row_at_index(0)) is not None:
        listbox.remove(row)


def dropdown(options: list[str], selected: int = 0) -> Gtk.DropDown:
    d = Gtk.DropDown.new_from_strings(options)
    d.set_selected(selected)
    return d
