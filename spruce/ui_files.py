"""My Files page: large & old files, and duplicate files."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from . import files  # noqa: E402
from .ui_common import (Panel, ago, alert, boxed_list, clear, dropdown, esc, fmt,  # noqa: E402
                        folder_button, in_thread, size_label, toast)

MB = files.MB
SIZES = [("Over 50 MB", 50 * MB), ("Over 100 MB", 100 * MB), ("Over 500 MB", 500 * MB), ("Over 1 GB", 1000 * MB)]
AGES = [("Any age", 0), ("Not opened in 3 months", 90), ("Not opened in 6 months", 180),
        ("Not opened in a year", 365)]
MAX_ROWS = 300
TRASH_NOTE = "They go to the Trash, so you can restore them from Files until you empty it."


class FilesPage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        views = Adw.ViewStack(vexpand=True)
        views.add_titled_with_icon(LargeFilesView(), "large", "Large & Old", "document-open-recent-symbolic")
        # Duplicates and Similar Photos are Spruce Pro: the add-on's tab, or a locked screen.
        from . import pro
        from .ui_pro import LockedPage
        for key, name in (("duplicates", "dups"), ("similar_photos", "photos")):
            f = pro.FEATURES[key]
            views.add_titled_with_icon(pro.files_tab(key) or LockedPage(key), name, f.title, f.icon)
        self.append(Adw.ViewSwitcher(stack=views, policy=Adw.ViewSwitcherPolicy.WIDE,
                                     halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=4))
        self.append(views)


class SelectableView(Gtk.Box):
    """Shared layout: toolbar, panel with a list, action bar with selection total + Trash."""

    def __init__(self, icon, title, description):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._cancel = False
        self.checks: list[tuple[Gtk.CheckButton, files.FileInfo]] = []
        self.toolbar = Gtk.Box(spacing=8, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12,
                               halign=Gtk.Align.CENTER)
        self.scan_btn = Gtk.Button(label="Scan", css_classes=["suggested-action"])
        self.scan_btn.connect("clicked", lambda *_: self.start())
        self.append(self.toolbar)
        scroller, self.list = boxed_list()
        self.note = Gtk.Label(css_classes=["dim-label", "caption"], margin_bottom=6, visible=False)
        results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        results.append(scroller)
        results.append(self.note)
        self.panel = Panel(icon, title, description, results, "Scan", self.start,
                           on_stop=lambda: setattr(self, "_cancel", True))
        self.append(self.panel)
        bar = Gtk.ActionBar()
        self.sel_label = Gtk.Label(css_classes=["numeric"])
        bar.pack_start(self.sel_label)
        self.trash_btn = Gtk.Button(label="Move to Trash", css_classes=["destructive-action"], sensitive=False)
        self.trash_btn.connect("clicked", lambda *_: self.confirm_trash())
        bar.pack_end(self.trash_btn)
        self.append(bar)

    def selected(self) -> list[files.FileInfo]:
        return [f for c, f in self.checks if c.get_active()]

    def update_selection(self, *_):
        chosen = self.selected()
        self.sel_label.set_label(f"{len(chosen)} selected · {fmt(sum(f.size for f in chosen))}"
                                 if self.checks else "")
        self.trash_btn.set_sensitive(bool(chosen))

    def _check(self, f: files.FileInfo, active: bool) -> Gtk.CheckButton:
        c = Gtk.CheckButton(valign=Gtk.Align.CENTER, active=active)
        c.connect("toggled", self.update_selection)
        self.checks.append((c, f))
        return c

    def _progress(self, count):
        from gi.repository import GLib
        GLib.idle_add(self.panel.detail, f"Looked at {count:,} files")

    def confirm_trash(self):
        chosen = self.selected()
        if not chosen or not self.allow_trash(chosen):
            return
        alert(self, f"Move {len(chosen)} files to the Trash?",
              f"{fmt(sum(f.size for f in chosen))} in total. {TRASH_NOTE}",
              "Move to Trash", on_confirm=lambda: self._trash(chosen))

    def allow_trash(self, chosen) -> bool:
        return True

    def _trash(self, chosen):
        paths = [f.path for f in chosen]
        self.trash_btn.set_sensitive(False)

        def done(result):
            if isinstance(result, Exception):
                alert(self, "Could not move files to the Trash", str(result))
                return
            moved, errors = result
            toast(self, f"Moved {moved} files to the Trash")
            if errors:
                alert(self, f"{len(errors)} files were not moved", "\n".join(errors[:15]))
            self.after_trash(set(paths))
        in_thread(lambda: files.move_to_trash(paths), done)


class LargeFilesView(SelectableView):
    def __init__(self):
        super().__init__("document-open-recent-symbolic", "Find large and forgotten files",
                         "Spruce looks through your own files (not app settings or code build output) "
                         "for big files and files you haven't opened in a long time.")
        self.all: list[files.FileInfo] = []
        self.size_dd = dropdown([n for n, _ in SIZES], 1)
        self.age_dd = dropdown([n for n, _ in AGES], 0)
        for dd in (self.size_dd, self.age_dd):
            dd.connect("notify::selected", lambda *_: self.all and self.show())
            self.toolbar.append(dd)
        self.toolbar.append(self.scan_btn)

    def start(self):
        self._cancel = False
        self.scan_btn.set_sensitive(False)
        self.panel.busy("Looking for large files…")
        in_thread(lambda: files.collect_large(cancelled=lambda: self._cancel, progress=self._progress),
                  self._done)

    def _done(self, result):
        self.scan_btn.set_sensitive(True)
        self.scan_btn.set_label("Scan again")
        if isinstance(result, Exception):
            self.panel.empty("Scan failed", str(result))
            return
        self.all = result
        self.show()

    def show(self):
        size = SIZES[self.size_dd.get_selected()][1]
        age = AGES[self.age_dd.get_selected()][1]
        found = files.filter_large(self.all, size, age)
        clear(self.list)
        self.checks = []
        if not found:
            self.panel.empty("Nothing found", "No files match these filters. Try a smaller size or any age.",
                             "object-select-symbolic")
            self.update_selection()
            return
        for f in found[:MAX_ROWS]:
            row = Adw.ActionRow(title=esc(f.name), subtitle=esc(f"{f.folder}\nLast opened {ago(f.last_used)}"))
            check = self._check(f, False)
            row.add_prefix(check)
            row.set_activatable_widget(check)
            row.add_suffix(size_label(f.size))
            row.add_suffix(folder_button(f.path))
            self.list.append(row)
        total = sum(f.size for f in found)
        self.note.set_label(f"{len(found)} files · {fmt(total)}"
                            + (f" · showing the largest {MAX_ROWS}" if len(found) > MAX_ROWS else ""))
        self.note.set_visible(True)
        self.panel.results()
        self.update_selection()

    def after_trash(self, paths: set[str]):
        self.all = [f for f in self.all if f.path not in paths]
        self.show()
