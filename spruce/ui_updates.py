"""Updates page: apt, Snap, Flatpak and firmware updates in one place."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, Gtk  # noqa: E402

from . import engine, updates  # noqa: E402
from .ui_common import Panel, ago, alert, esc, in_thread, toast  # noqa: E402

FIRMWARE_APP = "firmware-updater_firmware-updater.desktop"
COLLAPSE_AFTER = 8


class UpdatesPage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.loaded = False
        self.report: updates.UpdateReport | None = None
        self.groups: list[Adw.PreferencesGroup] = []

        bar = Gtk.Box(spacing=8, margin_top=8, margin_bottom=8, margin_start=16, margin_end=16)
        self.checked_label = Gtk.Label(xalign=0, hexpand=True, css_classes=["dim-label"])
        self.check_btn = Gtk.Button(label="Check online", tooltip_text="Download the latest package lists "
                                                                       "(asks for your password)")
        self.check_btn.connect("clicked", lambda *_: self.refresh_online())
        self.all_btn = Gtk.Button(label="Update all", css_classes=["suggested-action"], sensitive=False)
        self.all_btn.connect("clicked", lambda *_: self.confirm_install(
            [s for s in updates.INSTALL_ACTION if self.report and self.report.by_source(s)]))
        for w in (self.checked_label, self.check_btn, self.all_btn):
            bar.append(w)
        self.append(bar)

        self.prefs = Adw.PreferencesPage()
        self.panel = Panel("software-update-available-symbolic", "Updates", "", self.prefs)
        self.append(self.panel)
        self.connect("map", lambda *_: not self.loaded and self.load())

    # ------------------------------------------------------------ checking

    def load(self):
        self.loaded = True
        self.panel.busy("Checking for updates…")
        in_thread(updates.check, self._loaded)

    def refresh_online(self):
        self.panel.busy("Checking for updates online…", "Downloading the latest package lists.")
        self.check_btn.set_sensitive(False)

        def work():
            res = engine.run_helper(["apt_refresh"]).get("apt_refresh", (False, "No answer"))
            return res, updates.check()

        def done(result):
            self.check_btn.set_sensitive(True)
            if isinstance(result, Exception):
                toast(self, str(result))
                self.load()
                return
            (ok, msg), report = result
            if not ok:
                toast(self, f"Could not refresh package lists: {msg}")
            self._loaded(report)
        in_thread(work, done)

    def _loaded(self, report):
        if isinstance(report, Exception):
            self.panel.empty("Could not check for updates", str(report))
            return
        self.report = report
        self.checked_label.set_label(
            f"Package lists refreshed {ago(report.apt_checked)}" if report.apt_checked else "")
        for g in self.groups:
            self.prefs.remove(g)
        self.groups = []
        for source, title in updates.SOURCES.items():
            items = report.by_source(source)
            if not items and source not in report.errors:
                continue
            group = Adw.PreferencesGroup(title=f"{title} ({len(items)})")
            if source in report.errors:
                group.set_description(report.errors[source])
            if items:
                group.set_header_suffix(self._source_button(source))
            rows = [Adw.ActionRow(title=esc(u.name),
                                  subtitle=esc(f"{u.current} → {u.new}" if u.current else u.new))
                    for u in items]
            if len(rows) > COLLAPSE_AFTER:
                for r in rows[:COLLAPSE_AFTER]:
                    group.add(r)
                more = Adw.ExpanderRow(title=f"Show {len(rows) - COLLAPSE_AFTER} more")
                for r in rows[COLLAPSE_AFTER:]:
                    more.add_row(r)
                group.add(more)
            else:
                for r in rows:
                    group.add(r)
            self.prefs.add(group)
            self.groups.append(group)
        installable = [u for u in report.updates if u.source in updates.INSTALL_ACTION]
        self.all_btn.set_sensitive(bool(installable))
        self.all_btn.set_label(f"Update all ({len(installable)})" if installable else "Update all")
        if not report.updates:
            self.panel.empty("Everything is up to date", "No updates for your apps, packages or firmware.",
                             "object-select-symbolic")
        else:
            self.panel.results()

    def _source_button(self, source: str) -> Gtk.Button:
        if source == "firmware":
            b = Gtk.Button(label="Open Firmware Updater", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_: self._open_firmware())
        else:
            b = Gtk.Button(label="Update", valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda *_: self.confirm_install([source]))
        return b

    def _open_firmware(self):
        info = Gio.DesktopAppInfo.new(FIRMWARE_APP)
        if info:
            info.launch([], None)
        else:
            toast(self, "Install Firmware Updater from the App Center to update firmware")

    # ------------------------------------------------------------ installing

    def confirm_install(self, sources: list[str]):
        if not self.report or not sources:
            return
        count = sum(len(self.report.by_source(s)) for s in sources)
        names = ", ".join(updates.SOURCES[s] for s in sources)
        alert(self, f"Install {count} updates?",
              f"From: {names}.\n\nThis can take several minutes and asks for your admin password. "
              "Apps that are open may need restarting afterwards.",
              "Install", destructive=False, on_confirm=lambda: self._install(sources))

    def _install(self, sources):
        actions = [updates.INSTALL_ACTION[s] for s in sources]
        self.panel.busy("Installing updates…", "This can take several minutes. You can keep using your computer.")
        self.all_btn.set_sensitive(False)

        def done(result):
            if isinstance(result, Exception):
                alert(self, "Updates were not installed", str(result))
            else:
                answers = {a: result.get(a, (False, "No answer from the admin helper")) for a in actions}
                failed = [(a, m) for a, (ok, m) in answers.items() if not ok]
                if failed:
                    alert(self, "Some updates were not installed", "\n".join(f"• {m}" for _a, m in failed))
                else:
                    toast(self, "Updates installed", timeout=6)
            self.load()
        in_thread(lambda: engine.run_helper(actions), done)
