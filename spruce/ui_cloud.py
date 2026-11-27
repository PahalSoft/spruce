"""Cloud page: what fills your cloud storage, and local copies of cloud files."""
from __future__ import annotations

import subprocess

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import files  # noqa: E402
from . import cloud  # noqa: E402
from .ui_common import Panel, ago, alert, esc, fmt, folder_button, home_rel, in_thread, toast  # noqa: E402

TOP_FILES = 100


class CloudPage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._cancel = False
        self.groups: list[Adw.PreferencesGroup] = []
        self.checks: list[tuple[Gtk.CheckButton, cloud.LocalCopy]] = []
        self.prefs = Adw.PreferencesPage()
        self.panel = Panel("folder-remote-symbolic", "Your cloud storage",
                           "Spruce looks through Google Drive or OneDrive accounts connected in Settings → "
                           "Online Accounts (with Files turned on), and rclone remotes. It shows what takes the "
                           "most space and which files you also keep on this computer. Nothing in the cloud is "
                           "ever changed.", self.prefs, on_stop=lambda: setattr(self, "_cancel", True))
        btns = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        self.scan_btn = Gtk.Button(label="Scan cloud storage", css_classes=["pill", "suggested-action"])
        self.scan_btn.connect("clicked", lambda *_: self.start())
        accounts = Gtk.Button(label="Connect an account", css_classes=["pill"])
        accounts.connect("clicked", lambda *_: self.open_accounts())
        btns.append(self.scan_btn)
        btns.append(accounts)
        self.panel.empty_page.set_child(btns)
        self.append(self.panel)

        bar = Gtk.ActionBar()
        self.sel_label = Gtk.Label(css_classes=["numeric"])
        bar.pack_start(self.sel_label)
        self.trash_btn = Gtk.Button(label="Move local copies to Trash", css_classes=["destructive-action"],
                                    sensitive=False)
        self.trash_btn.connect("clicked", lambda *_: self.confirm_trash())
        rescan = Gtk.Button(label="Scan again")
        rescan.connect("clicked", lambda *_: self.start())
        bar.pack_end(self.trash_btn)
        bar.pack_end(rescan)
        self.append(bar)

    def open_accounts(self):
        try:
            subprocess.Popen(["gnome-control-center", "online-accounts"], start_new_session=True)
        except OSError:
            toast(self, "Open Settings → Online Accounts to connect Google or Microsoft")

    def start(self):
        self._cancel = False
        self.panel.busy("Reading your cloud storage…", "Large drives can take a few minutes.")

        def progress(n, where):
            GLib.idle_add(self.panel.detail, f"{n:,} files · {where}")

        in_thread(lambda: cloud.scan(progress, lambda: self._cancel), self._done)

    def _done(self, report):
        if isinstance(report, Exception):
            self.panel.empty("Scan failed", str(report))
            return
        if not report.sources:
            self.panel.empty("No cloud storage connected",
                             "Connect Google or Microsoft in Settings → Online Accounts and turn on Files, "
                             "then scan again.", "folder-remote-symbolic")
            return
        for g in self.groups:
            self.prefs.remove(g)
        self.groups, self.checks = [], []

        summary = Adw.PreferencesGroup(title=f"{fmt(report.total)} in {len(report.files):,} files",
                                       description="From " + ", ".join(report.sources))
        for src, err in report.errors.items():
            summary.add(Adw.ActionRow(title=esc(src), subtitle=esc(f"Couldn't read: {err}")))
        self._add(summary)

        big = Adw.PreferencesGroup(title="Largest files in your cloud",
                                   description="Delete files you don't need on the provider's website or in Files.")
        for f in report.files[:TOP_FILES]:
            row = Adw.ActionRow(title=esc(f.name), subtitle=esc(f"{f.source} · {f.path.rsplit('/', 1)[0] or '/'}"
                                                              + (f" · changed {ago(f.mtime)}" if f.mtime else "")))
            row.add_suffix(Gtk.Label(label=fmt(f.size), css_classes=["numeric"]))
            if f.uri:
                b = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER, css_classes=["flat"],
                               tooltip_text="Show in Files")
                b.connect("clicked", lambda _b, uri=f.uri: self._open_parent(uri))
                row.add_suffix(b)
            big.add(row)
        self._add(big)

        local = Adw.PreferencesGroup(
            title=f"Also on this computer ({len(report.copies)})",
            description="Files in your home folder with the same name and size as a cloud file. Removing the "
                        "local copy frees space here; the cloud copy stays.")
        if not report.copies:
            local.add(Adw.ActionRow(title="No local copies found"))
        for c in report.copies[:TOP_FILES * 2]:
            row = Adw.ActionRow(title=esc(home_rel(c.local)), subtitle=esc(f"Also in {c.cloud.source}: {c.cloud.path}"))
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            check.connect("toggled", lambda *_: self._update())
            self.checks.append((check, c))
            row.add_prefix(check)
            row.set_activatable_widget(check)
            row.add_suffix(Gtk.Label(label=fmt(c.cloud.size), css_classes=["numeric"]))
            row.add_suffix(folder_button(c.local))
            local.add(row)
        self._add(local)
        self._update()
        self.panel.results()

    def _add(self, g):
        self.prefs.add(g)
        self.groups.append(g)

    def _open_parent(self, uri: str):
        parent = Gio.File.new_for_uri(uri).get_parent()
        if parent:
            Gio.AppInfo.launch_default_for_uri(parent.get_uri(), None)

    def _update(self):
        chosen = [c for chk, c in self.checks if chk.get_active()]
        self.sel_label.set_label(f"{len(chosen)} selected · {fmt(sum(c.cloud.size for c in chosen))}"
                                 if self.checks else "")
        self.trash_btn.set_sensitive(bool(chosen))

    def confirm_trash(self):
        chosen = [c for chk, c in self.checks if chk.get_active()]
        alert(self, f"Move {len(chosen)} local copies to the Trash?",
              "Only the copies on this computer are moved. The files in your cloud are not touched. "
              "Spruce matched them by name and size; check the cloud copy is the one you want to keep.",
              "Move to Trash", on_confirm=lambda: self._trash(chosen))

    def _trash(self, chosen):
        def done(result):
            if isinstance(result, Exception):
                alert(self, "Could not move files", str(result))
                return
            moved, errors = result
            toast(self, f"Moved {moved} local copies to the Trash")
            if errors:
                alert(self, f"{len(errors)} files were not moved", "\n".join(errors[:10]))
            self.start()
        in_thread(lambda: files.move_to_trash([c.local for c in chosen]), done)
