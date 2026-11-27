"""Duplicates tab, shown in My Files."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

from .files import MB  # noqa: E402
from .ui_common import ago, alert, clear, dropdown, esc, fmt, folder_button, in_thread  # noqa: E402
from .ui_files import MAX_ROWS, SelectableView  # noqa: E402

from . import duplicates  # noqa: E402

DUP_SIZES = [("Over 1 MB", 1 * MB), ("Over 10 MB", 10 * MB), ("Over 100 MB", 100 * MB)]


class DuplicatesView(SelectableView):
    def __init__(self):
        super().__init__("edit-copy-symbolic", "Find duplicate files",
                         "Spruce compares file contents, not just names, to find exact copies in your files. "
                         "One copy of each is always kept.")
        self.groups: list[duplicates.DuplicateGroup] = []
        self.size_dd = dropdown([n for n, _ in DUP_SIZES], 0)
        self.toolbar.append(self.size_dd)
        self.toolbar.append(self.scan_btn)

    def start(self):
        self._cancel = False
        self.scan_btn.set_sensitive(False)
        min_size = DUP_SIZES[self.size_dd.get_selected()][1]
        self.panel.busy("Looking for duplicates…", "Comparing file contents can take a minute.")
        in_thread(lambda: duplicates.find_duplicates(min_size=min_size, cancelled=lambda: self._cancel,
                                                progress=self._progress), self._done)

    def _done(self, result):
        self.scan_btn.set_sensitive(True)
        self.scan_btn.set_label("Scan again")
        if isinstance(result, Exception):
            self.panel.empty("Scan failed", str(result))
            return
        self.groups = result
        self.show()

    def show(self):
        clear(self.list)
        self.checks = []
        if not self.groups:
            self.panel.empty("No duplicates found", "Your files have no exact copies of this size.",
                             "object-select-symbolic")
            self.update_selection()
            return
        for g in self.groups[:MAX_ROWS]:
            exp = Adw.ExpanderRow(title=esc(g.files[0].name),
                                  subtitle=f"{len(g.files)} copies · {fmt(g.size)} each · "
                                           f"{fmt(g.wasted)} can be freed")
            for i, f in enumerate(g.files):
                row = Adw.ActionRow(title=esc(f.folder), subtitle=f"Modified {ago(f.mtime)}")
                check = self._check(f, active=i > 0)
                row.add_prefix(check)
                row.set_activatable_widget(check)
                if i == 0:
                    row.add_suffix(Gtk.Label(label="Suggested to keep", valign=Gtk.Align.CENTER,
                                             css_classes=["caption", "accent"]))
                row.add_suffix(folder_button(f.path))
                exp.add_row(row)
            self.list.append(exp)
        wasted = sum(g.wasted for g in self.groups)
        self.note.set_label(f"{len(self.groups)} sets of copies · {fmt(wasted)} can be freed"
                            + (f" · showing the top {MAX_ROWS}" if len(self.groups) > MAX_ROWS else ""))
        self.note.set_visible(True)
        self.panel.results()
        self.update_selection()

    def allow_trash(self, chosen) -> bool:
        all_gone = duplicates.check_keeps_one(self.groups, {f.path for f in chosen})
        if all_gone:
            alert(self, "Keep at least one copy",
                  "Every copy is selected for these files. Untick one copy of each:\n\n"
                  + "\n".join(f"• {g.files[0].name}" for g in all_gone[:10]))
            return False
        return True

    def after_trash(self, paths: set[str]):
        for g in self.groups:
            g.files = [f for f in g.files if f.path not in paths]
        self.groups = [g for g in self.groups if len(g.files) > 1]
        self.show()
