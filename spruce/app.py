"""Spruce main window: Smart Scan, Cleanup, Space Map, My Files, Applications, Updates."""
from __future__ import annotations

import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import SUPPORT_URL, __version__, edition, engine, monitor, protection, updates  # noqa: E402
from .spacemap import SpaceMapPage  # noqa: E402
from .ui_apps import AppsPage  # noqa: E402
from .ui_common import in_thread, spinner  # noqa: E402
from .ui_cloud import CloudPage  # noqa: E402
from .ui_files import FilesPage  # noqa: E402
from .ui_performance import PerformancePage  # noqa: E402
from .ui_protection import ProtectionPage  # noqa: E402
from .ui_updates import UpdatesPage  # noqa: E402

APP_ID = "com.pahalsoft.Spruce"

COFFEE_CSS = """
.coffee-banner {
  padding: 12px;
  border-radius: 12px;
  background: alpha(#ffdd00, 0.10);
  border: 1px solid alpha(#ffdd00, 0.35);
}
.coffee-cup { font-size: 22px; }
button.coffee-button {
  background: #ffdd00;
  color: #1d1d1f;
  font-weight: bold;
}
button.coffee-button:hover { background: #f5d000; }
button.coffee-button:active { background: #e6c400; }
"""
fmt = GLib.format_size

PAGES = [
    ("scan", "Smart Scan", "starred-symbolic"),
    ("cleanup", "Cleanup", "user-trash-symbolic"),
    ("space", "Space Map", "drive-harddisk-symbolic"),
    ("files", "My Files", "folder-documents-symbolic"),
    ("apps", "Applications", "view-app-grid-symbolic"),
    ("updates", "Updates", "software-update-available-symbolic"),
    ("performance", "Performance", "power-profile-performance-symbolic"),
    ("protection", "Protection", "security-high-symbolic"),
    ("cloud", "Cloud", "folder-remote-symbolic"),
]
VISIBLE_PAGES = [p for p in PAGES if edition.page_allowed(p[0])]


class SpruceWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Spruce", default_width=1060, default_height=720,
                         icon_name=APP_ID)
        self.rules = engine.load_rules()
        self.results: list[engine.ScanResult] = []
        self.checks: list[tuple[Gtk.CheckButton, engine.ScanResult]] = []
        self.busy = False

        self.toasts = Adw.ToastOverlay()
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(self._build_scan_page(), "scan")
        self.stack.add_named(self._build_cleanup_page(), "cleanup")
        self.space_page = SpaceMapPage(self.toasts)
        self.stack.add_named(self.space_page, "space")
        self.stack.add_named(FilesPage(), "files")
        for key, page in (("apps", AppsPage), ("updates", UpdatesPage), ("performance", PerformancePage),
                          ("protection", ProtectionPage), ("cloud", CloudPage)):
            if edition.page_allowed(key):         # the Flatpak edition leaves some out
                self.stack.add_named(page(), key)

        # sidebar
        self.sidebar = Gtk.ListBox(css_classes=["navigation-sidebar"])
        for key, title, icon in VISIBLE_PAGES:
            box = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=6)
            box.append(Gtk.Image(icon_name=icon))
            box.append(Gtk.Label(label=title, xalign=0, hexpand=True))
            row = Gtk.ListBoxRow(child=box)
            row.page_key = key
            self.sidebar.append(row)
        self.sidebar.connect("row-selected", self._on_page_selected)

        side_view = Adw.ToolbarView()
        side_view.add_top_bar(Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Spruce")))
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        side.append(Gtk.ScrolledWindow(child=self.sidebar, vexpand=True,
                                       hscrollbar_policy=Gtk.PolicyType.NEVER))
        side.append(self._coffee_banner())
        side_view.set_content(side)

        self.page_title = Adw.WindowTitle(title="Smart Scan")
        content_view = Adw.ToolbarView()
        header = Adw.HeaderBar(title_widget=self.page_title)
        menu = Gio.Menu()
        menu.append("Preferences", "app.preferences")
        menu.append("Buy me a coffee", "app.support")
        menu.append("About Spruce", "app.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                       tooltip_text="Main menu", primary=True))
        content_view.add_top_bar(header)
        content_view.set_content(self.stack)

        split = Adw.NavigationSplitView(min_sidebar_width=200, max_sidebar_width=240)
        split.set_sidebar(Adw.NavigationPage(title="Spruce", child=side_view))
        split.set_content(Adw.NavigationPage(title="Spruce", child=content_view))
        self.toasts.set_child(split)
        self.set_content(self.toasts)

        self.sidebar.select_row(self.sidebar.get_row_at_index(0))
        self._update_disk()

        # Testing aids: SPRUCE_PAGE=apps opens a page; SPRUCE_SCAN_PATH=/folder scans it in the Space Map.
        if GLib.getenv("SPRUCE_PAGE"):                 # "page" or "page/tab", e.g. performance/boot
            page, _, tab = GLib.getenv("SPRUCE_PAGE").partition("/")
            self.go_to(page)
            if tab:
                self._open_tab(self.stack.get_child_by_name(page), tab)
        test_path = GLib.getenv("SPRUCE_SCAN_PATH")
        if test_path:
            self.go_to("space")
            self.space_page.scan_path(test_path)

    # ------------------------------------------------------------ navigation

    def _on_page_selected(self, _box, row):
        if row is None:
            return
        self.stack.set_visible_child_name(row.page_key)
        self.page_title.set_title(dict((k, t) for k, t, _ in PAGES)[row.page_key])

    def _open_tab(self, widget, tab: str) -> bool:
        if isinstance(widget, Adw.ViewStack):
            widget.set_visible_child_name(tab)
            return True
        child = widget.get_first_child() if widget else None
        while child:
            if self._open_tab(child, tab):
                return True
            child = child.get_next_sibling()
        return False

    # ------------------------------------------------------------ preferences & about

    def show_preferences(self):
        dlg = Adw.PreferencesDialog(title="Preferences")
        page = Adw.PreferencesPage()
        dlg.add(page)
        from .prefs import groups
        # The weekly check and top-bar monitor live outside the app, so not in the sandbox.
        extra = [] if edition.SANDBOXED else groups(self)
        for group in [*extra, self._support_group()]:
            page.add(group)
        self._prefs = dlg
        dlg.connect("closed", lambda *_: setattr(self, "_prefs", None))
        dlg.present(self)

    def _coffee_banner(self) -> Gtk.Widget:
        """A small, always-visible card at the bottom of the sidebar."""
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, css_classes=["coffee-banner"],
                       margin_start=10, margin_end=10, margin_bottom=10)
        head = Gtk.Box(spacing=8)
        head.append(Gtk.Label(label="☕", css_classes=["coffee-cup"]))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        text.append(Gtk.Label(label="Spruce is free", xalign=0, css_classes=["heading"]))
        text.append(Gtk.Label(label="If it helps you, a coffee keeps it going.", xalign=0, wrap=True,
                              max_width_chars=22, css_classes=["caption", "dim-label"]))
        head.append(text)
        card.append(head)
        btn = Gtk.Button(label="Buy me a coffee", css_classes=["pill", "coffee-button"],
                         tooltip_text="Opens buymeacoffee.com in your browser")
        btn.connect("clicked", lambda *_: self.open_support())
        card.append(btn)
        return card

    def _support_group(self) -> Adw.PreferencesGroup:
        group = Adw.PreferencesGroup(
            title="Support Spruce",
            description="Spruce is free, with no ads, no tracking and nothing locked. "
                        "If it saved you some time or space, you can buy the developer a coffee.")
        row = Adw.ActionRow(title="Buy me a coffee", subtitle="Opens a page in your browser",
                            activatable=True)
        row.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        row.connect("activated", lambda *_: self.open_support())
        group.add(row)
        return group

    def open_support(self):
        Gtk.UriLauncher.new(SUPPORT_URL).launch(self, None, None, None)

    def show_about(self):
        Adw.AboutDialog(application_name="Spruce", application_icon=APP_ID, version=__version__,
                        comments="Keep your Ubuntu system clean, fast and safe.",
                        website="https://pahalsoft.com/apps/spruce",
                        issue_url="https://github.com/PahalSoft/spruce/issues",
                        copyright="© 2026 lokeshpahal",
                        license_type=Gtk.License.GPL_3_0,
                        support_url=SUPPORT_URL).present(self)

    def go_to(self, key: str):
        for i, (k, _, _) in enumerate(VISIBLE_PAGES):
            if k == key:
                self.sidebar.select_row(self.sidebar.get_row_at_index(i))

    # ------------------------------------------------------------ smart scan page

    def _build_scan_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, css_classes=["card"],
                       margin_top=24, margin_start=32, margin_end=32)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                        margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        title = Gtk.Box(spacing=8)
        title.append(Gtk.Image(icon_name="drive-harddisk-symbolic"))
        title.append(Gtk.Label(label="Ubuntu drive", xalign=0, css_classes=["heading"]))
        self.disk_label = Gtk.Label(xalign=1, hexpand=True, css_classes=["dim-label", "numeric"])
        title.append(self.disk_label)
        self.disk_bar = Gtk.LevelBar(min_value=0, max_value=1)
        self.disk_bar.add_offset_value("low", 0.75)
        self.disk_bar.add_offset_value("high", 0.9)
        self.disk_bar.add_offset_value("full", 1.0)
        inner.append(title)
        inner.append(self.disk_bar)
        card.append(inner)
        page.append(card)

        self.status = Adw.StatusPage(
            icon_name="edit-clear-all-symbolic", vexpand=True,
            title="Ready for a Smart Scan",
            description="Spruce checks caches, logs, old app versions and other leftovers "
                        "and shows how much space you can get back.\nNothing is deleted until you confirm.")
        buttons = Gtk.Box(spacing=12, halign=Gtk.Align.CENTER)
        self.scan_btn = Gtk.Button(label="Scan", css_classes=["pill", "suggested-action"])
        self.scan_btn.connect("clicked", self.start_scan)
        self.clean_rec_btn = Gtk.Button(label="Clean recommended", css_classes=["pill", "suggested-action"],
                                        visible=False)
        self.clean_rec_btn.connect("clicked", lambda *_: self.confirm_clean(
            [r for r in self.results if r.rule.recommended and r.cleanable]))
        self.review_btn = Gtk.Button(label="Review items", css_classes=["pill"], visible=False)
        self.review_btn.connect("clicked", lambda *_: self.go_to("cleanup"))
        self.scan_spinner = spinner(visible=False, width_request=32, height_request=32)
        for w in (self.scan_spinner, self.scan_btn, self.clean_rec_btn, self.review_btn):
            buttons.append(w)
        # Smart Scan also checks for updates; shown as a link to the Updates page.
        self.updates_btn = Gtk.Button(css_classes=["flat"], halign=Gtk.Align.CENTER, visible=False)
        self.updates_btn.connect("clicked", lambda *_: self.go_to("updates"))
        self.security_btn = Gtk.Button(css_classes=["flat"], halign=Gtk.Align.CENTER, visible=False)
        self.security_btn.connect("clicked", lambda *_: self.go_to("protection"))
        child = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        child.append(buttons)
        links = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        links.append(self.updates_btn)
        links.append(self.security_btn)
        child.append(links)
        self.status.set_child(child)
        page.append(self.status)
        return page

    def _check_updates(self):
        self.updates_btn.set_visible(False)
        self.security_btn.set_visible(False)
        if edition.SANDBOXED:                     # no Updates or Protection pages in the sandbox
            return

        def done(report):
            if isinstance(report, Exception):
                return
            n = len(report.updates)
            self.updates_btn.set_child(Adw.ButtonContent(
                icon_name="software-update-available-symbolic" if n else "object-select-symbolic",
                label=f"{n} updates available — review in Updates" if n else "All software is up to date"))
            self.updates_btn.set_visible(True)
        in_thread(updates.check, done)

        self.security_btn.set_visible(False)

        def security_done(checks):
            if isinstance(checks, Exception):
                return
            n = sum(c.status == protection.WARN for c in checks)
            self.security_btn.set_child(Adw.ButtonContent(
                icon_name="dialog-warning-symbolic" if n else "security-high-symbolic",
                label=f"{n} security issue{'s' if n != 1 else ''} — review in Protection" if n
                else "Security settings look good"))
            self.security_btn.set_visible(True)
        in_thread(protection.run_checks, security_done)

    def _update_disk(self):
        total, used, free = engine.disk_usage()
        self.disk_bar.set_value(used / total)
        self.disk_label.set_label(f"{fmt(used)} used of {fmt(total)} · {fmt(free)} free")

    def set_busy(self, busy: bool, message: str = ""):
        self.busy = busy
        self.scan_spinner.set_visible(busy)
        for w in (self.scan_btn, self.clean_rec_btn, self.review_btn, self.clean_btn, self.rescan_btn):
            w.set_sensitive(not busy)
        if busy:
            self.status.set_title(message)
            self.status.set_description("This can take a minute.")
            self.clean_rec_btn.set_visible(False)
            self.review_btn.set_visible(False)
            self.scan_btn.set_visible(False)

    def start_scan(self, *_):
        if self.busy:
            return
        self.set_busy(True, "Scanning…")
        in_thread(lambda: engine.scan(self.rules), self._scan_done)
        self._check_updates()

    def _scan_done(self, results):
        self.set_busy(False)
        self._update_disk()
        if isinstance(results, Exception):
            self.status.set_title("Scan failed")
            self.status.set_description(str(results))
            self.scan_btn.set_visible(True)
            return
        self.results = results
        total = sum(r.size for r in results if r.cleanable)
        rec = [r for r in results if r.rule.recommended and r.cleanable]
        rec_size = sum(r.size for r in rec)
        self.status.set_icon_name("object-select-symbolic" if total == 0 else "edit-clear-all-symbolic")
        if total == 0 and not rec:
            self.status.set_title("Your system is already clean")
            self.status.set_description("Nothing worth cleaning right now.")
        else:
            self.status.set_title(f"{fmt(total)} can be freed")
            self.status.set_description(
                f"Recommended items are safe to clean anytime: {fmt(rec_size)}.\n"
                "Review everything, including items that need a closer look, in Cleanup.")
        self.scan_btn.set_label("Scan again")
        self.scan_btn.set_css_classes(["pill"])
        self.scan_btn.set_visible(True)
        self.clean_rec_btn.set_visible(bool(rec))
        self.clean_rec_btn.set_label(f"Clean recommended ({fmt(rec_size)})")
        self.review_btn.set_visible(True)
        self._fill_cleanup()

    # ------------------------------------------------------------ cleanup page

    def _build_cleanup_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.prefs = Adw.PreferencesPage(vexpand=True)
        self.groups: list[Adw.PreferencesGroup] = []
        self.cleanup_empty = Adw.StatusPage(icon_name="system-search-symbolic", vexpand=True,
                                            title="No scan yet",
                                            description="Run a Smart Scan to see what can be cleaned.")
        go = Gtk.Button(label="Scan now", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        go.connect("clicked", self.start_scan)
        self.cleanup_empty.set_child(go)
        self.cleanup_stack = Gtk.Stack()
        self.cleanup_stack.add_named(self.cleanup_empty, "empty")
        self.cleanup_stack.add_named(self.prefs, "list")
        box.append(self.cleanup_stack)

        bar = Gtk.ActionBar()
        self.selection_label = Gtk.Label(css_classes=["numeric"])
        bar.pack_start(self.selection_label)
        self.clean_btn = Gtk.Button(label="Clean selected", css_classes=["suggested-action"], sensitive=False)
        self.clean_btn.connect("clicked", lambda *_: self.confirm_clean(
            [r for c, r in self.checks if c.get_active()]))
        self.rescan_btn = Gtk.Button(label="Scan again")
        self.rescan_btn.connect("clicked", self.start_scan)
        bar.pack_end(self.clean_btn)
        bar.pack_end(self.rescan_btn)
        box.append(bar)
        return box

    def _fill_cleanup(self):
        for g in self.groups:
            self.prefs.remove(g)
        self.groups, self.checks = [], []
        sections = [
            ("Your files", "Cleaned as you, no password needed.", False),
            ("System", "These ask for your admin password once.", True),
        ]
        has_items = [r for r in self.results if r.size or r.unknown_size]
        for title, desc, admin in sections:
            rows = [r for r in has_items if r.rule.needs_admin == admin]
            if not rows:
                continue
            group = Adw.PreferencesGroup(title=title, description=desc)
            for r in rows:
                group.add(self._make_row(r))
            self.prefs.add(group)
            self.groups.append(group)
        clean = [r for r in self.results if not (r.size or r.unknown_size)]
        if clean:
            group = Adw.PreferencesGroup(title="Already clean")
            exp = Adw.ExpanderRow(title=f"{len(clean)} items have nothing to clean",
                                  subtitle=", ".join(r.rule.title for r in clean))
            exp.set_subtitle_lines(1)
            for r in clean:
                exp.add_row(Adw.ActionRow(title=GLib.markup_escape_text(r.rule.title),
                                          subtitle=GLib.markup_escape_text(r.rule.description)))
            group.add(exp)
            self.prefs.add(group)
            self.groups.append(group)
        self.cleanup_stack.set_visible_child_name("list")
        self._update_selection()

    def _make_row(self, r: engine.ScanResult) -> Adw.ActionRow:
        lines = [r.rule.description]
        if r.detail:
            lines.append(r.detail)
        if r.blocked:
            lines.append(f"⚠ {r.blocked}")
        row = Adw.ActionRow(title=GLib.markup_escape_text(r.rule.title),
                            subtitle=GLib.markup_escape_text("\n".join(lines)))
        check = Gtk.CheckButton(valign=Gtk.Align.CENTER, sensitive=r.cleanable,
                                active=r.cleanable and r.rule.recommended)
        check.connect("toggled", lambda *_: self._update_selection())
        row.add_prefix(check)
        row.set_activatable_widget(check)
        if r.rule.recommended and r.cleanable:
            row.add_suffix(Gtk.Label(label="Recommended", valign=Gtk.Align.CENTER,
                                     css_classes=["caption", "accent"]))
        if r.unknown_size:
            size = "varies"
        elif r.size:
            size = fmt(r.size)
        else:
            size = "Nothing to clean"
        row.add_suffix(Gtk.Label(label=size, valign=Gtk.Align.CENTER, width_chars=10, xalign=1,
                                 css_classes=["numeric"] + ([] if r.size else ["dim-label"])))
        self.checks.append((check, r))
        return row

    def _update_selection(self):
        chosen = [r for c, r in self.checks if c.get_active()]
        self.selection_label.set_label(
            f"{len(chosen)} selected · {fmt(sum(r.size for r in chosen))}" if self.checks else "")
        self.clean_btn.set_sensitive(bool(chosen) and not self.busy)

    # ------------------------------------------------------------ cleaning

    def confirm_clean(self, results: list[engine.ScanResult]):
        if not results or self.busy:
            return
        total = sum(r.size for r in results)
        body = "\n".join(f"• {r.rule.title} — {'varies' if r.unknown_size else fmt(r.size)}" for r in results)
        if any(r.rule.needs_admin for r in results):
            body += "\n\nSystem items will ask for your admin password."
        if any(r.rule.kind == "trash" for r in results):
            body += "\n\nFiles in the Trash are deleted permanently."
        dlg = Adw.AlertDialog(heading=f"Clean {len(results)} items?", body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("clean", f"Clean {fmt(total)}")
        dlg.set_response_appearance("clean", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")
        dlg.connect("response", lambda _d, resp: resp == "clean" and self._run_clean(results))
        dlg.present(self)

    def _run_clean(self, results):
        self.set_busy(True, "Cleaning…")
        self.go_to("scan")
        in_thread(lambda: engine.clean(results, self.rules), self._clean_done)

    def _clean_done(self, outcome):
        self.set_busy(False)
        if isinstance(outcome, Exception):
            self.toasts.add_toast(Adw.Toast(title=f"Cleaning failed: {outcome}"))
            self.start_scan()
            return
        outcomes, freed = outcome
        failed = [(rule, msg) for rule, ok, msg in outcomes if not ok]
        self.toasts.add_toast(Adw.Toast(title=f"Freed {fmt(freed)}", timeout=6))
        if failed:
            dlg = Adw.AlertDialog(heading=f"{len(failed)} items were not cleaned",
                                  body="\n".join(f"• {rule.title}: {msg}" for rule, msg in failed))
            dlg.add_response("ok", "OK")
            dlg.present(self)
        self.start_scan()


class SpruceApp(Adw.Application):
    def __init__(self):
        flags = Gio.ApplicationFlags.DEFAULT_FLAGS
        if GLib.getenv("SPRUCE_PAGE") or GLib.getenv("SPRUCE_SCAN_PATH"):
            flags |= Gio.ApplicationFlags.NON_UNIQUE      # test runs open beside a running Spruce
        super().__init__(application_id=APP_ID, flags=flags)

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_string(COFFEE_CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        scan = Gio.SimpleAction.new("smart-scan", None)
        scan.connect("activate", lambda *_: self._smart_scan())
        self.add_action(scan)
        prefs = Gio.SimpleAction.new("preferences", None)
        prefs.connect("activate", lambda *_: self._window().show_preferences())
        self.add_action(prefs)
        support = Gio.SimpleAction.new("support", None)
        support.connect("activate", lambda *_: self._window().open_support())
        self.add_action(support)
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", lambda *_: self._window().show_about())
        self.add_action(about)
        if not GLib.getenv("SPRUCE_PAGE"):           # not during screenshots and tests
            threading.Thread(target=monitor.migrate_old_app_id, daemon=True).start()

    def _window(self) -> "SpruceWindow":
        win = self.get_active_window() or SpruceWindow(self)
        win.present()
        return win

    def _smart_scan(self):
        win = self._window()
        win.go_to("scan")
        win.start_scan()

    def do_activate(self):
        self._window()


def _use_source_icons():
    """In a source checkout the icon isn't installed, so look for it in data/icons."""
    from pathlib import Path
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk
    icons = Path(__file__).resolve().parent.parent / "data" / "icons"
    display = Gdk.Display.get_default()
    if display and icons.is_dir():
        Gtk.IconTheme.get_for_display(display).add_search_path(str(icons))


def run(argv) -> int:
    GLib.set_application_name("Spruce")
    Gtk.init()
    _use_source_icons()
    Gtk.Window.set_default_icon_name(APP_ID)
    app = SpruceApp()
    if "--smart-scan" in argv:
        app.register(None)
        app.activate_action("smart-scan", None)       # also reaches an already-open Spruce
    return app.run([a for a in argv if a not in ("--scan", "--smart-scan")])
