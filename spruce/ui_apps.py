"""Applications page: uninstall apps completely, and clean leftovers of removed apps."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import apps, engine, files  # noqa: E402
from .ui_common import (Panel, ago, alert, boxed_list, clear, esc, fmt, folder_button,  # noqa: E402
                        home_rel, in_thread, size_label, toast)


class AppsPage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        views = Adw.ViewStack(vexpand=True)
        views.add_titled_with_icon(InstalledView(), "installed", "Installed", "view-app-grid-symbolic")
        views.add_titled_with_icon(LeftoversView(), "leftovers", "Leftovers", "edit-clear-all-symbolic")
        self.append(Adw.ViewSwitcher(stack=views, policy=Adw.ViewSwitcherPolicy.WIDE,
                                     halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=4))
        self.append(views)


def _icon(app: apps.App) -> Gtk.Image:
    img = Gtk.Image(pixel_size=32)
    try:
        img.set_from_gicon(Gio.Icon.new_for_string(app.icon or "application-x-executable"))
    except GLib.Error:
        img.set_from_icon_name("application-x-executable")
    return img


class InstalledView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.loaded = False
        self.busy = False
        self.search = Gtk.SearchEntry(placeholder_text="Search apps", margin_top=6, margin_bottom=6,
                                      halign=Gtk.Align.CENTER, width_request=360)
        self.search.connect("search-changed", lambda *_: self.list.invalidate_filter())
        self.append(self.search)
        scroller, self.list = boxed_list()
        self.list.set_filter_func(self._filter)
        self.panel = Panel("view-app-grid-symbolic", "Your apps", "", scroller)
        self.append(self.panel)
        self.summary = Gtk.Label(css_classes=["dim-label", "caption"], margin_bottom=8)
        self.append(self.summary)
        self.connect("map", lambda *_: not self.loaded and self.load())

    def _filter(self, row) -> bool:
        text = self.search.get_text().strip().lower()
        a = getattr(row, "app", None)
        return not text or (a and (text in a.name.lower() or text in a.package.lower()))

    def load(self):
        self.loaded = True
        self.panel.busy("Listing your apps…")
        in_thread(apps.list_apps, self._loaded)

    def _loaded(self, result):
        if isinstance(result, Exception):
            self.panel.empty("Could not list apps", str(result))
            return
        clear(self.list)
        for a in result:
            row = Adw.ActionRow(title=esc(a.name),
                                subtitle=esc(" · ".join(x for x in (a.source_label, a.version) if x)))
            row.app = a
            row.add_prefix(_icon(a))
            row.add_suffix(size_label(a.size, dim=True))
            btn = Gtk.Button(label="Uninstall", valign=Gtk.Align.CENTER)
            if a.protected:
                btn.set_sensitive(False)
                btn.set_tooltip_text("Part of Ubuntu")
            btn.connect("clicked", lambda _b, app=a: self.ask_uninstall(app))
            row.add_suffix(btn)
            self.list.append(row)
        self.summary.set_label(f"{len(result)} apps · {fmt(sum(a.size for a in result))}")
        self.panel.results()

    # ------------------------------------------------------------ uninstall

    def ask_uninstall(self, app: apps.App):
        if self.busy:
            return
        self.busy = True
        toast(self, f"Checking what removing {app.name} involves…", timeout=2)

        def planned(plan):
            self.busy = False
            if isinstance(plan, Exception):
                alert(self, "Could not plan the removal", str(plan))
                return
            if plan.blocked:
                alert(self, f"Can't uninstall {app.name}", plan.blocked)
                return
            self._show_plan(plan)
        in_thread(lambda: apps.plan_uninstall(app), planned)

    def _show_plan(self, plan: apps.UninstallPlan):
        app = plan.app
        body = f"{app.source_label} · {fmt(app.size)}."
        others = [p for p in plan.removes if p != app.package]
        if others:
            body += "\n\nThese packages are removed with it: " + ", ".join(others[:12]) + \
                    (" …" if len(others) > 12 else "")
        body += "\n\nYou'll be asked for your admin password."
        extra, checks = None, []
        if plan.leftovers:
            extra = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            extra.append(Gtk.Label(label="Also move its leftover folders to the Trash:", xalign=0,
                                   css_classes=["heading"]))
            for path, size in plan.leftovers:
                c = Gtk.CheckButton(label=f"{home_rel(path)}  ({fmt(size)})", active=apps.is_cache_like(path))
                checks.append((c, path))
                extra.append(c)
            extra.append(Gtk.Label(label="Settings and data folders are not ticked: they can hold profiles, "
                                         "logins or documents.", xalign=0, wrap=True, max_width_chars=50,
                                   css_classes=["dim-label", "caption"]))
        alert(self, f"Uninstall {app.name}?", body, "Uninstall", extra=extra,
              on_confirm=lambda: self._uninstall(app, [p for c, p in checks if c.get_active()]))

    def _uninstall(self, app: apps.App, leftovers):
        self.panel.busy(f"Uninstalling {app.name}…", "This can take a minute.")

        def work():
            action = apps.helper_action(app)
            if action is None:
                ok, msg = apps.uninstall_user_flatpak(app)
            else:
                ok, msg = engine.run_helper([action]).get(action, (False, "No answer from the admin helper"))
            moved = 0
            if ok and leftovers:
                moved, _errors = files.move_to_trash([str(p) for p in leftovers])
            return ok, msg, moved

        def done(result):
            if isinstance(result, Exception):
                alert(self, f"{app.name} was not uninstalled", str(result))
            else:
                ok, msg, moved = result
                if ok:
                    toast(self, f"{app.name} uninstalled" + (f", {moved} leftover folders moved to the Trash"
                                                             if moved else ""), timeout=6)
                else:
                    alert(self, f"{app.name} was not uninstalled", msg)
            self.load()
        in_thread(work, done)


class LeftoversView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.checks: list[tuple[Gtk.CheckButton, apps.Orphan]] = []
        scroller, self.list = boxed_list()
        self.panel = Panel("edit-clear-all-symbolic", "Leftovers from removed apps",
                           "Settings and cache folders that no installed app uses and that haven't changed "
                           "in 30 days. Check each one before removing it; they go to the Trash.",
                           scroller, "Find leftovers", self.start)
        self.append(self.panel)
        bar = Gtk.ActionBar()
        self.sel_label = Gtk.Label(css_classes=["numeric"])
        bar.pack_start(self.sel_label)
        self.rescan = Gtk.Button(label="Scan again")
        self.rescan.connect("clicked", lambda *_: self.start())
        self.trash_btn = Gtk.Button(label="Move to Trash", css_classes=["destructive-action"], sensitive=False)
        self.trash_btn.connect("clicked", lambda *_: self.confirm())
        bar.pack_end(self.trash_btn)
        bar.pack_end(self.rescan)
        self.append(bar)

    def start(self):
        self.panel.busy("Looking for leftovers…")
        in_thread(lambda: apps.find_orphans(apps.list_apps()), self._done)

    def _done(self, result):
        if isinstance(result, Exception):
            self.panel.empty("Scan failed", str(result))
            return
        clear(self.list)
        self.checks = []
        if not result:
            self.panel.empty("No leftovers found", "Every settings folder belongs to an app you have.",
                             "object-select-symbolic")
            self._update()
            return
        for o in result:
            row = Adw.ActionRow(title=esc(home_rel(o.path)), subtitle=f"Last changed {ago(o.last_change)}")
            c = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            c.connect("toggled", lambda *_: self._update())
            self.checks.append((c, o))
            row.add_prefix(c)
            row.set_activatable_widget(c)
            row.add_suffix(size_label(o.size))
            row.add_suffix(folder_button(str(o.path)))
            self.list.append(row)
        self.panel.results()
        self._update()

    def _update(self):
        chosen = [o for c, o in self.checks if c.get_active()]
        self.sel_label.set_label(f"{len(chosen)} selected · {fmt(sum(o.size for o in chosen))}"
                                 if self.checks else "")
        self.trash_btn.set_sensitive(bool(chosen))

    def confirm(self):
        chosen = [o for c, o in self.checks if c.get_active()]
        alert(self, f"Move {len(chosen)} folders to the Trash?",
              "You can restore them from the Trash in Files until you empty it.",
              "Move to Trash", on_confirm=lambda: self._trash(chosen))

    def _trash(self, chosen):
        def done(result):
            if isinstance(result, Exception):
                alert(self, "Could not move folders", str(result))
                return
            moved, errors = result
            toast(self, f"Moved {moved} folders to the Trash")
            if errors:
                alert(self, f"{len(errors)} folders were not moved", "\n".join(errors[:15]))
            self.start()
        in_thread(lambda: files.move_to_trash([str(o.path) for o in chosen]), done)
