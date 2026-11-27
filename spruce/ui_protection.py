"""Protection page: security checks and ClamAV virus scan with quarantine."""
from __future__ import annotations

import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import engine, protection  # noqa: E402
from .ui_common import Panel, ago, alert, boxed_list, clear, esc, home_rel, in_thread, toast  # noqa: E402

ICONS = {protection.OK: ("object-select-symbolic", "success"),
         protection.WARN: ("dialog-warning-symbolic", "warning"),
         protection.INFO: ("dialog-information-symbolic", "dim-label")}
# Explanations shown before a fix that needs the admin password.
FIX_NOTES = {
    "enable_firewall": "Blocks other computers from connecting in, while everything you open still works. "
                       "Remote login (SSH) stays allowed if it's running.",
    "enable_auto_updates": "Security fixes will download and install by themselves each day.",
    "update_virus_db": "Downloads the latest virus definitions.",
}


class ProtectionPage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.views = Adw.ViewStack(vexpand=True)
        self.security = SecurityView(self)
        self.virus = VirusView()
        self.views.add_titled_with_icon(self.security, "security", "Security Checks", "security-high-symbolic")
        self.views.add_titled_with_icon(self.virus, "virus", "Virus Scan", "system-search-symbolic")
        self.append(Adw.ViewSwitcher(stack=self.views, policy=Adw.ViewSwitcherPolicy.WIDE,
                                     halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=4))
        self.append(self.views)


class SecurityView(Gtk.Box):
    def __init__(self, page: ProtectionPage):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.page = page
        self.loaded = False
        bar = Gtk.Box(spacing=8, margin_top=6, margin_start=24, margin_end=24)
        self.summary = Gtk.Label(xalign=0, hexpand=True, css_classes=["heading"])
        again = Gtk.Button(label="Check again")
        again.connect("clicked", lambda *_: self.load())
        bar.append(self.summary)
        bar.append(again)
        self.append(bar)
        scroller, self.list = boxed_list()
        self.panel = Panel("security-high-symbolic", "Security checks", "", scroller)
        self.append(self.panel)
        self.connect("map", lambda *_: not self.loaded and self.load())

    def load(self):
        self.loaded = True
        self.panel.busy("Checking your security settings…")
        in_thread(protection.run_checks, self._show)

    def _show(self, checks):
        if isinstance(checks, Exception):
            self.panel.empty("Checks failed", str(checks))
            return
        clear(self.list)
        warns = sum(c.status == protection.WARN for c in checks)
        self.summary.set_label(f"{warns} thing{'s' if warns != 1 else ''} need{'s' if warns == 1 else ''} attention"
                               if warns else "Everything important is in place")
        for c in checks:
            row = Adw.ActionRow(title=esc(c.title), subtitle=esc(c.detail))
            row.set_subtitle_lines(0)
            icon, css = ICONS[c.status]
            row.add_prefix(Gtk.Image(icon_name=icon, css_classes=[css], valign=Gtk.Align.CENTER))
            if c.fix_action:
                btn = Gtk.Button(label=c.fix_label, valign=Gtk.Align.CENTER,
                                 css_classes=["suggested-action"] if c.status == protection.WARN else [])
                btn.connect("clicked", lambda _b, chk=c: self.fix(chk))
                row.add_suffix(btn)
            self.list.append(row)
        self.panel.results()

    def fix(self, c: protection.Check):
        action = c.fix_action
        if action.startswith("page:"):
            target = action[5:]
            if target == "virus":
                self.page.views.set_visible_child_name("virus")
            else:
                root = self.get_root()
                root.go_to(target)
            return
        if action.startswith("gsettings:"):
            try:
                toast(self, protection.apply_user_fix(action))
            except Exception as e:  # noqa: BLE001
                alert(self, "Couldn't change the setting", str(e))
            self.load()
            return
        alert(self, f"{c.fix_label}: {c.title}?", FIX_NOTES.get(action, "") + "\n\nAsks for your admin password.",
              c.fix_label, destructive=False, on_confirm=lambda: self._run_helper(action))

    def _run_helper(self, action):
        self.panel.busy("Applying…")

        def done(result):
            ok, msg = (False, str(result)) if isinstance(result, Exception) else \
                result.get(action, (False, "No answer from the admin helper"))
            toast(self, msg if ok else f"Not changed: {msg}", timeout=6)
            self.load()
        in_thread(lambda: engine.run_helper([action]), done)


class VirusView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._cancel = False
        self.checks: list[tuple[Gtk.CheckButton, protection.Infection]] = []

        # results: threats list + quarantine list
        results = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.result_title = Adw.StatusPage(vexpand=False)
        results.append(self.result_title)
        scroller, self.list = boxed_list()
        results.append(scroller)
        self.quarantine_btn = Gtk.Button(label="Quarantine selected", halign=Gtk.Align.CENTER,
                                         css_classes=["pill", "destructive-action"], margin_bottom=12)
        self.quarantine_btn.connect("clicked", lambda *_: self.quarantine_selected())
        results.append(self.quarantine_btn)
        self.panel = Panel("system-search-symbolic", "Virus scan", "", results, on_stop=self._stop)

        # empty page content: install or scan buttons
        self.buttons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        self.panel.empty_page.set_child(self.buttons)
        self.append(self.panel)

        qbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, margin_start=24, margin_end=24, margin_bottom=12)
        self.qgroup = Adw.ExpanderRow(title="Quarantine")
        lst = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        lst.append(self.qgroup)
        qbox.append(lst)
        self.append(qbox)
        self.qrows: list[Gtk.Widget] = []
        self.connect("map", lambda *_: self.refresh())

    # ------------------------------------------------------------ state

    def refresh(self):
        if self.panel.get_visible_child_name() == "busy":
            return
        self._fill_quarantine()
        while (c := self.buttons.get_first_child()) is not None:
            self.buttons.remove(c)
        if not protection.clamav_installed():
            self.panel.empty("ClamAV isn't installed",
                             "ClamAV is a free virus scanner. Linux rarely gets viruses, but files you "
                             "download can carry Windows or Office malware that you might pass on.",
                             "system-search-symbolic")
            b = Gtk.Button(label="Install ClamAV", css_classes=["pill", "suggested-action"])
            b.connect("clicked", lambda *_: self.install())
            self.buttons.append(b)
            return
        age = protection.definitions_age()
        if age is None:
            self.panel.empty("Downloading virus definitions",
                             "ClamAV is installed and fetching its virus definitions. This takes a few minutes.",
                             "folder-download-symbolic")
            for label, fn in (("Check again", self.refresh), ("Update definitions", self.update_db)):
                b = Gtk.Button(label=label, css_classes=["pill"])
                b.connect("clicked", lambda *_b, f=fn: f())
                self.buttons.append(b)
            return
        self.panel.empty("Scan for viruses",
                         f"Virus definitions updated {ago(time.time() - age)}. "
                         "Quick scan checks Downloads, Desktop and Documents; full scan checks your whole "
                         "home folder (code dependencies and caches are skipped).",
                         "system-search-symbolic")
        row = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        quick = Gtk.Button(label="Quick scan", css_classes=["pill", "suggested-action"])
        quick.connect("clicked", lambda *_: self.scan(protection.quick_folders(), "Quick scan"))
        full = Gtk.Button(label="Full scan", css_classes=["pill"])
        full.connect("clicked", lambda *_: self.scan([str(protection.HOME)], "Full scan"))
        row.append(quick)
        row.append(full)
        self.buttons.append(row)
        upd = Gtk.Button(label="Update definitions", css_classes=["flat"])
        upd.connect("clicked", lambda *_: self.update_db())
        self.buttons.append(upd)

    def install(self):
        alert(self, "Install ClamAV?",
              "Downloads the ClamAV virus scanner from Ubuntu (about 50 MB, plus about 300 MB of virus "
              "definitions that keep themselves up to date). Asks for your admin password.",
              "Install", destructive=False, on_confirm=lambda: self._helper("install_clamav", "Installing ClamAV…"))

    def update_db(self):
        self._helper("update_virus_db", "Updating virus definitions…")

    def _helper(self, action, title):
        self.panel.busy(title)

        def done(result):
            ok, msg = (False, str(result)) if isinstance(result, Exception) else \
                result.get(action, (False, "No answer from the admin helper"))
            toast(self, msg if ok else f"Failed: {msg}", timeout=6)
            self.panel.set_visible_child_name("empty")
            self.refresh()
        in_thread(lambda: engine.run_helper([action]), done)

    # ------------------------------------------------------------ scanning

    def _stop(self):
        self._cancel = True

    def scan(self, folders, label):
        self._cancel = False
        self.panel.busy(f"{label}…", "Loading virus definitions (about 30 seconds)…")

        def progress(n, current):
            GLib.idle_add(self.panel.detail, f"{n:,} files scanned · {home_rel(current)}")

        in_thread(lambda: protection.run_scan(folders, progress, lambda: self._cancel),
                  lambda r: self._done(r, label))

    def _done(self, result, label):
        if isinstance(result, Exception):
            self.panel.empty("Scan failed", str(result))
            return
        clear(self.list)
        self.checks = []
        found = result.infected
        status = "stopped" if result.cancelled else "finished"
        if not found:
            self.result_title.set_icon_name("object-select-symbolic")
            self.result_title.set_title("No threats found")
        else:
            self.result_title.set_icon_name("dialog-warning-symbolic")
            self.result_title.set_title(f"{len(found)} threat{'s' if len(found) > 1 else ''} found")
        self.result_title.set_description(
            f"{label} {status}: {result.scanned:,} files scanned"
            + (f", {result.errors} couldn't be read" if result.errors else "") + ".")
        for inf in found:
            row = Adw.ActionRow(title=esc(home_rel(inf.path)), subtitle=esc(inf.threat))
            c = Gtk.CheckButton(active=True, valign=Gtk.Align.CENTER)
            self.checks.append((c, inf))
            row.add_prefix(c)
            row.set_activatable_widget(c)
            self.list.append(row)
        self.quarantine_btn.set_visible(bool(found))
        back = Gtk.Button(label="Done", halign=Gtk.Align.CENTER, css_classes=["pill"])
        back.connect("clicked", lambda *_: self.refresh())
        self.result_title.set_child(back)
        self.panel.results()

    def quarantine_selected(self):
        chosen = [i for c, i in self.checks if c.get_active()]
        errors = []
        for inf in chosen:
            try:
                protection.quarantine(inf.path, inf.threat)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{home_rel(inf.path)}: {e}")
        toast(self, f"Moved {len(chosen) - len(errors)} files to quarantine")
        if errors:
            alert(self, "Some files were not quarantined", "\n".join(errors[:10]))
        self.refresh()

    # ------------------------------------------------------------ quarantine

    def _fill_quarantine(self):
        for r in self.qrows:
            self.qgroup.remove(r)
        self.qrows = []
        items = protection.quarantined()
        self.qgroup.set_subtitle(f"{len(items)} files, locked so they can't be opened or run"
                                 if items else "Empty")
        for item in items:
            row = Adw.ActionRow(title=esc(home_rel(item["original"])),
                                subtitle=esc(f"{item['threat']} · quarantined {ago(item['time'])}"))
            restore = Gtk.Button(label="Restore", valign=Gtk.Align.CENTER, css_classes=["flat"])
            restore.connect("clicked", lambda _b, it=item: self._restore(it))
            delete = Gtk.Button(label="Delete", valign=Gtk.Align.CENTER, css_classes=["flat", "error"])
            delete.connect("clicked", lambda _b, it=item: alert(
                self, "Delete this file permanently?", "It can't be recovered afterwards.", "Delete",
                on_confirm=lambda: self._delete(it)))
            row.add_suffix(restore)
            row.add_suffix(delete)
            self.qgroup.add_row(row)
            self.qrows.append(row)

    def _restore(self, item):
        alert(self, "Restore this file?",
              f"It goes back to {home_rel(item['original'])}. Only do this if you're sure it's a false alarm.",
              "Restore", on_confirm=lambda: self._do(protection.restore, item, "File restored"))

    def _delete(self, item):
        self._do(protection.delete_quarantined, item, "File deleted")

    def _do(self, fn, item, message):
        try:
            fn(item)
            toast(self, message)
        except Exception as e:  # noqa: BLE001
            alert(self, "That didn't work", str(e))
        self._fill_quarantine()
