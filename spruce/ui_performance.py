"""Performance page: running apps, startup apps, boot time and maintenance."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import engine  # noqa: E402
from . import performance  # noqa: E402
from .ui_common import Panel, alert, boxed_list, clear, esc, fmt, in_thread, toast  # noqa: E402

REFRESH_SECONDS = 4
MAX_APPS = 40


class PerformancePage(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        views = Adw.ViewStack(vexpand=True)
        views.add_titled_with_icon(RunningView(), "running", "Running Apps", "power-profile-performance-symbolic")
        views.add_titled_with_icon(StartupView(), "startup", "Startup Apps", "system-run-symbolic")
        views.add_titled_with_icon(BootView(), "boot", "Boot & Maintenance", "system-reboot-symbolic")
        self.append(Adw.ViewSwitcher(stack=views, policy=Adw.ViewSwitcherPolicy.WIDE,
                                     halign=Gtk.Align.CENTER, margin_top=8, margin_bottom=4))
        self.append(views)


def _card(title: str) -> tuple[Gtk.Box, Gtk.Label, Gtk.LevelBar]:
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["card"], hexpand=True)
    inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=12, margin_bottom=12,
                    margin_start=12, margin_end=12)
    head = Gtk.Box(spacing=8)
    head.append(Gtk.Label(label=title, xalign=0, css_classes=["heading"]))
    value = Gtk.Label(xalign=1, hexpand=True, css_classes=["dim-label", "numeric"])
    head.append(value)
    bar = Gtk.LevelBar(min_value=0, max_value=1)
    bar.add_offset_value("low", 0.7)
    bar.add_offset_value("high", 0.9)
    bar.add_offset_value("full", 1.0)
    inner.append(head)
    inner.append(bar)
    card.append(inner)
    return card, value, bar


# ------------------------------------------------------------------ running apps

class RunningView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self._timer = 0
        self._sampling = False
        cards = Gtk.Box(spacing=12, margin_top=6, margin_start=24, margin_end=24)
        mem_card, self.mem_label, self.mem_bar = _card("Memory")
        cpu_card, self.cpu_label, self.cpu_bar = _card("Processor")
        cards.append(mem_card)
        cards.append(cpu_card)
        self.append(cards)

        bar = Gtk.Box(spacing=8, margin_top=8, margin_start=24, margin_end=24)
        bar.append(Gtk.Label(label="Apps using the most resources", xalign=0, hexpand=True,
                             css_classes=["heading"]))
        self.sort = Gtk.DropDown.new_from_strings(["By memory", "By processor"])
        self.sort.connect("notify::selected", lambda *_: self.refresh())
        bar.append(self.sort)
        self.append(bar)

        self.scroller, self.list = boxed_list()
        self.panel = Panel("power-profile-performance-symbolic", "Measuring…", "", self.scroller)
        self.append(self.panel)
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        if not self.list.get_row_at_index(0):
            self.panel.busy("Measuring apps…")
        self.refresh()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self):
        self.refresh()
        return True

    def refresh(self):
        if self._sampling:
            return
        self._sampling = True
        in_thread(lambda: (performance.sample_apps(1.0), performance.memory_info(), performance.cpu_load()),
                  self._show)

    def _show(self, result):
        self._sampling = False
        if isinstance(result, Exception):
            self.panel.empty("Couldn't measure apps", str(result))
            return
        apps, mem, (load, cores) = result
        self.mem_bar.set_value(mem.used / mem.total if mem.total else 0)
        swap = f" · swap {fmt(mem.swap_used)}" if mem.swap_used else ""
        self.mem_label.set_label(f"{fmt(mem.used)} of {fmt(mem.total)}{swap}")
        self.cpu_bar.set_value(min(1.0, load / cores))
        self.cpu_label.set_label(f"{min(100, load / cores * 100):.0f}% busy · {cores} cores")
        if self.sort.get_selected() == 1:
            apps = sorted(apps, key=lambda a: a.cpu, reverse=True)
        vadj = self.scroller.get_vadjustment()
        pos = vadj.get_value()
        clear(self.list)
        for a in apps[:MAX_APPS]:
            row = Adw.ActionRow(title=esc(a.name),
                                subtitle=f"{len(a.pids)} process{'es' if len(a.pids) > 1 else ''}"
                                + (" · part of the desktop" if a.session else "")
                                + ("" if a.own else " · system"))
            cpu = Gtk.Label(label=f"{a.cpu:.0f}%", width_chars=6, xalign=1, valign=Gtk.Align.CENTER,
                            css_classes=["numeric"] + (["warning"] if a.cpu >= 80 else ["dim-label"]),
                            tooltip_text="Processor use (100% = one core)")
            mem = Gtk.Label(label=fmt(a.memory), width_chars=9, xalign=1, valign=Gtk.Align.CENTER,
                            css_classes=["numeric"])
            row.add_suffix(cpu)
            row.add_suffix(mem)
            btn = Gtk.Button(label="Quit", valign=Gtk.Align.CENTER, sensitive=performance.can_quit(a))
            if not performance.can_quit(a):
                btn.set_tooltip_text("Part of the desktop or the system")
            btn.connect("clicked", lambda _b, app=a: self.ask_quit(app))
            row.add_suffix(btn)
            self.list.append(row)
        GLib.idle_add(vadj.set_value, pos)          # keep the scroll position across refreshes
        self.panel.results()

    def ask_quit(self, app: performance.AppUsage):
        alert(self, f"Quit {app.name}?",
              "Unsaved work in it may be lost. It frees about " + fmt(app.memory) + " of memory.",
              "Quit", on_confirm=lambda: self._quit(app))

    def _quit(self, app, force=False):
        try:
            n = performance.quit_app(app, force)
        except PermissionError as e:
            alert(self, "Can't quit this app", str(e))
            return
        toast(self, f"{'Force quit' if force else 'Asked'} {app.name} to stop ({n} processes)")
        if not force:
            GLib.timeout_add_seconds(4, self._check_stopped, app)

    def _check_stopped(self, app):
        alive = [p for p in app.pids if GLib.file_test(f"/proc/{p}", GLib.FileTest.EXISTS)]
        if alive:
            alert(self, f"{app.name} is still running",
                  "It didn't close when asked. Force quit stops it immediately; unsaved work is lost.",
                  "Force Quit", on_confirm=lambda: self._quit(app, force=True))
        self.refresh()
        return False


# ------------------------------------------------------------------ startup apps

class StartupView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.prefs = Adw.PreferencesPage()
        self.groups: list[Adw.PreferencesGroup] = []
        self.append(self.prefs)
        self.prefs.set_vexpand(True)
        self.connect("map", lambda *_: self.load())

    def load(self):
        for g in self.groups:
            self.prefs.remove(g)
        self.groups = []
        items = performance.list_startup()
        own = [s for s in items if not s.system]
        system = [s for s in items if s.system]
        g = Adw.PreferencesGroup(title="Apps that start when you log in",
                                 description="Turning one off only stops it starting by itself; you can still "
                                             "open it normally. Changes take effect next time you log in.")
        if not own:
            g.add(Adw.ActionRow(title="No startup apps to manage"))
        for s in own:
            row = Adw.SwitchRow(title=esc(s.name), subtitle=esc(s.comment or s.id), active=s.enabled)
            row.connect("notify::active", lambda r, _p, item=s: self._toggle(r, item))
            g.add(row)
        self.prefs.add(g)
        self.groups.append(g)
        if system:
            sg = Adw.PreferencesGroup(title="Part of Ubuntu")
            exp = Adw.ExpanderRow(title=f"{len(system)} desktop components",
                                  subtitle="These keep the desktop working and are not changed here.")
            for s in system:
                exp.add_row(Adw.ActionRow(title=esc(s.name), subtitle=esc(s.comment or s.id)))
            sg.add(exp)
            self.prefs.add(sg)
            self.groups.append(sg)

    def _toggle(self, row, item):
        try:
            performance.set_startup_enabled(item, row.get_active())
            toast(self, f"{item.name} will {'start' if row.get_active() else 'not start'} at login")
        except Exception as e:  # noqa: BLE001
            alert(self, "Couldn't change this startup app", str(e))


# ------------------------------------------------------------------ boot & maintenance

class BootView(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.loaded = False
        self.prefs = Adw.PreferencesPage()
        self.groups: list[Adw.PreferencesGroup] = []
        self.panel = Panel("system-reboot-symbolic", "Startup time", "", self.prefs)
        self.append(self.panel)
        self._reverting = False
        self.connect("map", lambda *_: not self.loaded and self.load())

    def load(self):
        self.loaded = True
        self.panel.busy("Reading startup times…")
        in_thread(lambda: (performance.boot_report(), performance.trim_status()), self._show)

    def _show(self, result):
        if isinstance(result, Exception):
            self.panel.empty("Couldn't read startup times", str(result))
            return
        report, (trim_on, trim_last) = result
        for g in self.groups:
            self.prefs.remove(g)
        self.groups = []

        names = {"firmware": "Firmware (BIOS)", "loader": "Boot menu", "kernel": "Linux kernel",
                 "initrd": "Early startup", "userspace": "Ubuntu services"}
        g = Adw.PreferencesGroup(title=f"Last startup took {report.total:.1f} seconds")
        before_ubuntu = report.parts.get("firmware", 0) + report.parts.get("loader", 0)
        if report.total and before_ubuntu / report.total > 0.4:
            g.set_description(f"{before_ubuntu:.0f} s of that is before Ubuntu starts: the computer's firmware "
                              "and the boot menu. A shorter boot-menu wait (for example in GRUB "
                              "settings) or Fast Boot in the BIOS would help most.")
        for key, label in names.items():
            if key in report.parts:
                g.add(self._time_row(label, report.parts[key]))
        self._add(g)

        if report.slowest:
            sg = Adw.PreferencesGroup(title="Slowest services")
            for name, secs in report.slowest[:6]:
                sg.add(self._time_row(name.removesuffix(".service"), secs))
            self._add(sg)

        if report.optional:
            og = Adw.PreferencesGroup(title="Optional services",
                                      description="Safe to switch off on most desktops. Changing them asks for "
                                                  "your password and applies at the next startup.")
            for svc, enabled in report.optional.items():
                row = Adw.SwitchRow(title=esc(svc.removesuffix(".service")),
                                    subtitle=esc(performance.OPTIONAL_SERVICES[svc]), active=enabled)
                row.connect("notify::active", lambda r, _p, s=svc: self._toggle_service(r, s))
                og.add(row)
            self._add(og)

        mg = Adw.PreferencesGroup(title="Maintenance")
        trim = Adw.ActionRow(title="SSD TRIM",
                             subtitle=("Runs weekly by itself" if trim_on else "Not scheduled")
                             + (f" · last ran {trim_last}" if trim_last and trim_last != "n/a" else "")
                             + ". Keeps SSDs fast by telling them which space is free.")
        btn = Gtk.Button(label="Run now", valign=Gtk.Align.CENTER)
        btn.connect("clicked", lambda *_: self._helper("run_trim", "Running TRIM…"))
        trim.add_suffix(btn)
        mg.add(trim)
        self._add(mg)
        self.panel.results()

    def _time_row(self, label: str, secs: float) -> Adw.ActionRow:
        row = Adw.ActionRow(title=esc(label))
        row.add_suffix(Gtk.Label(label=f"{secs:.1f} s", css_classes=["numeric", "dim-label"]))
        return row

    def _add(self, group):
        self.prefs.add(group)
        self.groups.append(group)

    def _toggle_service(self, row, svc):
        if self._reverting:
            return
        action = f"{'enable' if row.get_active() else 'disable'}_service:{svc}"

        def done(result):
            ok, msg = (False, str(result)) if isinstance(result, Exception) else \
                result.get(action, (False, "No answer from the admin helper"))
            if ok:
                toast(self, msg)
            else:
                self._reverting = True
                row.set_active(not row.get_active())
                self._reverting = False
                toast(self, f"Not changed: {msg}")
        in_thread(lambda: engine.run_helper([action]), done)

    def _helper(self, action, message):
        toast(self, message, timeout=2)

        def done(result):
            ok, msg = (False, str(result)) if isinstance(result, Exception) else \
                result.get(action, (False, "No answer from the admin helper"))
            toast(self, msg if ok else f"Failed: {msg}")
        in_thread(lambda: engine.run_helper([action]), done)
