"""Similar Photos tab (in My Files): groups of look-alike photos with thumbnails."""
from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Pango  # noqa: E402

from . import photos  # noqa: E402
from .ui_common import alert, dropdown, esc, fmt, folder_button, in_thread  # noqa: E402
from .ui_files import SelectableView  # noqa: E402

THUMB_W, THUMB_H = 168, 126
MAX_GROUPS = 100


def _texture(pb: GdkPixbuf.Pixbuf) -> Gdk.Texture:
    fmt_ = Gdk.MemoryFormat.R8G8B8A8 if pb.get_has_alpha() else Gdk.MemoryFormat.R8G8B8
    return Gdk.MemoryTexture.new(pb.get_width(), pb.get_height(), fmt_, pb.read_pixel_bytes(), pb.get_rowstride())


class SimilarPhotosView(SelectableView):
    def __init__(self):
        super().__init__("image-x-generic-symbolic", "Find similar photos",
                         "Spruce compares how photos look, so it finds resized copies, re-saved versions and "
                         "near-identical shots in Pictures, Downloads and Desktop. "
                         "The sharpest copy of each group is suggested to keep.")
        self.groups: list[photos.PhotoGroup] = []
        self.level = dropdown(list(photos.THRESHOLDS), 1)
        self.toolbar.append(self.level)
        self.toolbar.append(self.scan_btn)
        self._thumb_job = 0

    def start(self):
        self._cancel = False
        self.scan_btn.set_sensitive(False)
        threshold = list(photos.THRESHOLDS.values())[self.level.get_selected()]
        self.panel.busy("Looking for similar photos…", "The first scan reads every photo; later scans are quick.")

        def progress(done, total):
            GLib.idle_add(self.panel.detail, f"Compared {done:,} of {total:,} photos")

        in_thread(lambda: photos.find_similar(threshold=threshold, progress=progress,
                                              cancelled=lambda: self._cancel), self._done)

    def _done(self, result):
        self.scan_btn.set_sensitive(True)
        self.scan_btn.set_label("Scan again")
        if isinstance(result, Exception):
            self.panel.empty("Scan failed", str(result))
            return
        self.groups, self.count = result
        self.show()

    def show(self):
        while (row := self.list.get_row_at_index(0)) is not None:
            self.list.remove(row)
        self.checks = []
        if not self.groups:
            self.panel.empty("No similar photos found",
                             f"Spruce compared {getattr(self, 'count', 0):,} photos and found no look-alikes.",
                             "object-select-symbolic")
            self.update_selection()
            return
        pending = []
        for g in self.groups[:MAX_GROUPS]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=10, margin_bottom=10,
                          margin_start=12, margin_end=12)
            box.append(Gtk.Label(label=f"{len(g.photos)} similar photos · {fmt(g.wasted)} can be freed",
                                 xalign=0, css_classes=["heading"]))
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, min_children_per_line=2, max_children_per_line=6,
                               column_spacing=8, row_spacing=8, homogeneous=True)
            for i, p in enumerate(g.photos):
                flow.append(self._tile(p, keep=i == 0, pending=pending))
            box.append(flow)
            self.list.append(Gtk.ListBoxRow(child=box, activatable=False))
        wasted = sum(g.wasted for g in self.groups)
        self.note.set_label(f"{len(self.groups)} groups from {self.count:,} photos · {fmt(wasted)} can be freed"
                            + (f" · showing the top {MAX_GROUPS}" if len(self.groups) > MAX_GROUPS else ""))
        self.note.set_visible(True)
        self.panel.results()
        self.update_selection()
        self._load_thumbs(pending)

    def _tile(self, p: photos.Photo, keep: bool, pending: list) -> Gtk.Widget:
        tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, width_request=THUMB_W,
                       halign=Gtk.Align.CENTER)
        pic = Gtk.Picture(width_request=THUMB_W, height_request=THUMB_H, content_fit=Gtk.ContentFit.COVER,
                          can_shrink=True, hexpand=False, css_classes=["card"], tooltip_text=p.path)
        pending.append((pic, p.path))
        overlay = Gtk.Overlay(child=pic)
        check = self._check(p, active=not keep)
        check.set_halign(Gtk.Align.START)
        check.set_valign(Gtk.Align.START)
        check.set_margin_start(6)
        check.set_margin_top(6)
        overlay.add_overlay(check)
        if keep:
            badge = Gtk.Label(label="Keep", halign=Gtk.Align.END, valign=Gtk.Align.START, margin_end=6,
                              margin_top=6, css_classes=["caption", "accent", "osd"])
            overlay.add_overlay(badge)
        tile.append(overlay)
        info = Gtk.Box(spacing=2)
        info.append(Gtk.Label(label=f"{p.width}×{p.height} · {fmt(p.size)}", xalign=0, hexpand=True,
                              ellipsize=Pango.EllipsizeMode.END, css_classes=["caption", "dim-label"]))
        btn = folder_button(p.path)
        btn.set_valign(Gtk.Align.CENTER)
        info.append(btn)
        tile.append(info)
        tile.append(Gtk.Label(label=esc(p.name), xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE,
                              max_width_chars=20, css_classes=["caption"]))
        return tile

    def _load_thumbs(self, pending):
        self._thumb_job += 1
        job = self._thumb_job

        def work():
            for pic, path in pending:
                if job != self._thumb_job:
                    return
                try:
                    pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, THUMB_W, THUMB_H, True)
                    pb = pb.apply_embedded_orientation() or pb
                except GLib.Error:
                    continue
                GLib.idle_add(lambda pic=pic, pb=pb: pic.set_paintable(_texture(pb)) or False)
        in_thread(work, lambda _r: None)

    def allow_trash(self, chosen) -> bool:
        selected = {p.path for p in chosen}
        all_gone = [g for g in self.groups if all(p.path in selected for p in g.photos)]
        if all_gone:
            alert(self, "Keep at least one photo",
                  "Every photo is selected in these groups. Untick one in each:\n\n"
                  + "\n".join(f"• {g.photos[0].name}" for g in all_gone[:10]))
            return False
        return True

    def after_trash(self, paths: set[str]):
        for g in self.groups:
            g.photos = [p for p in g.photos if p.path not in paths]
        self.groups = [g for g in self.groups if len(g.photos) > 1]
        self.show()

