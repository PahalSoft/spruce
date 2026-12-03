"""Preferences → Desktop sharing → Use a tablet as a screen: a guided panel."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import sharing, tablet  # noqa: E402
from .ui_common import in_thread, spinner  # noqa: E402

POLL_SECONDS = 2


class TabletPage(Adw.NavigationPage):
    """Plug in, keep the internet on Wi-Fi, and connect from the tablet's Remote Desktop app."""

    def __init__(self, toast):
        super().__init__(title="Tablet as a screen")
        self.toast = toast
        self._last = None
        page = Adw.PreferencesPage()
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)

        intro = Adw.PreferencesGroup(
            description="Connect an Android tablet with a USB cable and use it as a screen: much faster and "
                        "steadier than over Wi-Fi.")
        page.add(intro)

        # 1. plug in
        step1 = Adw.PreferencesGroup(title="1. Plug in the tablet")
        self.plug_row = Adw.ActionRow(
            title="Waiting for your tablet…",
            subtitle="Connect it with a USB cable, then on the tablet turn on Settings → Network → "
                     "Hotspot &amp; tethering → USB tethering.")
        self.plug_icon = Gtk.Stack(valign=Gtk.Align.CENTER)
        self.plug_icon.add_named(spinner(width_request=20, height_request=20), "wait")
        self.plug_icon.add_named(Gtk.Image(icon_name="object-select-symbolic", css_classes=["success"]), "ok")
        self.plug_row.add_prefix(self.plug_icon)
        step1.add(self.plug_row)
        page.add(step1)

        # 2. keep internet on Wi-Fi
        step2 = Adw.PreferencesGroup(
            title="2. Keep your internet on Wi-Fi",
            description="Otherwise Ubuntu may send its internet traffic through the tablet. With this on, the "
                        "cable is used only to reach the tablet. It also stops your computer using a phone "
                        "tethered over USB for internet.")
        self.local_row = Adw.SwitchRow(title="Use USB tethering only to reach the tablet",
                                       active=tablet.profile_exists())
        self.local_row.connect("notify::active", self._on_local)
        step2.add(self.local_row)
        page.add(step2)

        # 3. connect from the tablet
        step3 = Adw.PreferencesGroup(
            title="3. Connect from the tablet",
            description="Use a Remote Desktop (RDP) app, such as Microsoft's Windows App. Sign in with the "
                        "user name and password from Settings → System → Remote Desktop.")
        self.addr_row = Adw.ActionRow(title="Address", subtitle="Appears when the tablet is connected")
        self.addr_row.add_css_class("property")
        self.copy_btn = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy the address",
                                   valign=Gtk.Align.CENTER, css_classes=["flat"], sensitive=False)
        self.copy_btn.connect("clicked", self._copy)
        self.addr_row.add_suffix(self.copy_btn)
        step3.add(self.addr_row)
        self.share_row = Adw.ActionRow(title="Desktop Sharing")
        open_btn = Gtk.Button(label="Open Settings", valign=Gtk.Align.CENTER)
        open_btn.connect("clicked", lambda *_: self._open_settings())
        self.share_row.add_suffix(open_btn)
        step3.add(self.share_row)
        self.mode_row = Adw.ComboRow(title="The tablet shows", model=Gtk.StringList.new(["This screen (mirror)",
                                                                                          "A screen of its own (extend)"]))
        self.mode_row.set_selected(1 if sharing.mode() == sharing.EXTEND else 0)
        self.mode_row.connect("notify::selected", self._on_mode)
        step3.add(self.mode_row)
        self.fw_row = Adw.ActionRow(title="Your firewall blocks the tablet", visible=False,
                                    subtitle="Allow Remote Desktop over USB tethering by running this in a terminal:")
        self.fw_row.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic", css_classes=["warning"]))
        self.fw_cmd = Gtk.Label(selectable=True, wrap=True, xalign=0, css_classes=["monospace", "caption"])
        fw_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        step3.add(self.fw_row)
        fw_box.append(self.fw_cmd)
        self.fw_extra = Adw.PreferencesGroup(visible=False)
        self.fw_extra.add(fw_box)
        page.add(step3)
        page.add(self.fw_extra)

        self.refresh()
        self._timer = GLib.timeout_add_seconds(POLL_SECONDS, self._tick)
        self.connect("hidden", lambda *_: self._stop())

    # ------------------------------------------------------------ live state

    def _tick(self):
        in_thread(lambda: (tablet.tablet(), sharing.sharing_on(), tablet.firewall_on(), tablet.rdp_port()),
                  self._show)
        return GLib.SOURCE_CONTINUE

    def refresh(self):
        self._show((tablet.tablet(), sharing.sharing_on(), tablet.firewall_on(), tablet.rdp_port()))

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = None

    def _show(self, state):
        if isinstance(state, Exception):
            return
        link, sharing_on, firewall, port = state
        self._last = (link, port)
        if link is None:
            self.plug_row.set_title("Waiting for your tablet…")
            self.plug_icon.set_visible_child_name("wait")
            self.addr_row.set_subtitle("Appears when the tablet is connected")
            self.copy_btn.set_sensitive(False)
        elif link.address is None:
            self.plug_row.set_title("Tablet found, getting an address…")
            self.plug_icon.set_visible_child_name("wait")
            self.copy_btn.set_sensitive(False)
        else:
            self.plug_row.set_title("Tablet connected")
            self.plug_icon.set_visible_child_name("ok")
            self.addr_row.set_subtitle(tablet.connect_address(link, port))
            self.copy_btn.set_sensitive(True)
        self.share_row.set_subtitle("On" if sharing_on else "Off: turn on Desktop Sharing in Settings → System → "
                                                            "Remote Desktop")
        self.fw_row.set_visible(firewall)
        self.fw_extra.set_visible(firewall)
        self.fw_cmd.set_label(tablet.firewall_command(port))

    # ------------------------------------------------------------ actions

    def _on_local(self, row, _p):
        on = row.get_active()

        def work():
            if on:
                tablet.add_profile()
                link = tablet.tablet()
                if link:
                    tablet.use_profile_now(link.iface)
            else:
                tablet.remove_profile()

        def done(result):
            if isinstance(result, Exception):
                self.toast(f"Couldn't change the network setting: {result}")
                row.handler_block_by_func(self._on_local)
                row.set_active(not on)
                row.handler_unblock_by_func(self._on_local)
            else:
                self.toast("Your internet stays on Wi-Fi" if on else "USB tethering is back to normal")
        in_thread(work, done)

    def _on_mode(self, row, _p):
        try:
            sharing.set_mode(sharing.EXTEND if row.get_selected() == 1 else sharing.MIRROR)
            self.toast("Saved. It applies the next time the tablet connects", timeout=5)
        except Exception as e:  # noqa: BLE001
            self.toast(f"Couldn't change desktop sharing: {e}")

    def _copy(self, *_):
        if self._last and self._last[0] and self._last[0].address:
            text = tablet.connect_address(*self._last)
            Gdk.Display.get_default().get_clipboard().set(text)
            self.toast(f"Copied {text}")

    def _open_settings(self):
        try:
            Gio.Subprocess.new(["gnome-control-center", "system", "remote-desktop"], Gio.SubprocessFlags.NONE)
        except GLib.Error as e:
            self.toast(f"Couldn't open Settings: {e.message}")
