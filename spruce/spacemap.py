"""Space Map: scan a folder tree, show its biggest items as bubbles (or tiles), and move
the ones you choose to the Trash."""
from __future__ import annotations

import math
import os
import shutil
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gsk, Gtk, Pango  # noqa: E402

from .sizescan import SMALL_FILE, Node, scan_tree  # noqa: E402,F401 - re-exported for tests
from . import edition, files, spacelens  # noqa: E402
from .ui_common import alert, in_thread, spinner  # noqa: E402

fmt = GLib.format_size
MAX_TILES = 60                # tiles drawn per level; the rest become "smaller items"
PALETTE = [(0x62, 0xa0, 0xea), (0x57, 0xe3, 0x89), (0xf8, 0xe4, 0x5c), (0xff, 0xa3, 0x48),
           (0xf6, 0x61, 0x51), (0xc0, 0x61, 0xcb), (0xcd, 0xab, 0x8f), (0x5b, 0xc8, 0xaf),
           (0x99, 0xc1, 0xf1), (0xdc, 0x8a, 0xdd)]
TEXT = (0x24 / 255, 0x1f / 255, 0x31 / 255)
OTHER = "Other items"          # name of the bubble that stands for everything else


# ------------------------------------------------------------------ model

def visible_children(node: Node) -> list[Node]:
    """Children worth a tile; the rest are merged into one 'smaller items' node."""
    kids = [c for c in node.children if c.size > 0]
    if not kids:
        return []
    keep = [c for c in kids[:MAX_TILES] if c.size >= node.size * 0.002]
    rest = kids[len(keep):]
    if rest:
        keep.append(Node(f"{len(rest)} smaller items", node.path, sum(c.size for c in rest),
                         parent=node, group=True))
    return keep


def squarify(sizes: list[float], x: float, y: float, w: float, h: float):
    """Squarified treemap layout. `sizes` sorted largest first. Returns [(x, y, w, h)]."""
    rects = []
    total = sum(sizes)
    if total <= 0 or w <= 0 or h <= 0:
        return [(x, y, 0.0, 0.0)] * len(sizes)
    scale = w * h / total
    areas = [s * scale for s in sizes]

    def worst(row, side):
        s = sum(row)
        return max(side * side * max(row) / (s * s), s * s / (side * side * min(row)))

    i = 0
    while i < len(areas):
        side = min(w, h)
        row = [areas[i]]
        j = i + 1
        while j < len(areas) and areas[j] > 0 and worst(row + [areas[j]], side) <= worst(row, side):
            row.append(areas[j])
            j += 1
        s = sum(row)
        if w >= h:                      # lay the row as a column on the left
            cw = s / h
            yy = y
            for a in row:
                rects.append((x, yy, cw, a / cw))
                yy += a / cw
            x, w = x + cw, w - cw
        else:                           # lay the row along the top
            rh = s / w
            xx = x
            for a in row:
                rects.append((xx, y, a / rh, rh))
                xx += a / rh
            y, h = y + rh, h - rh
        i = j
    return rects


# ------------------------------------------------------------------ treemap widget

def _rgba(c, lighten=0.0) -> Gdk.RGBA:
    rgba = Gdk.RGBA()
    rgba.red, rgba.green, rgba.blue = ((v + (255 - v) * lighten) / 255 for v in c)
    rgba.alpha = 1.0
    return rgba


def _rect(x, y, w, h) -> Graphene.Rect:
    return Graphene.Rect().init(x, y, w, h)


TEXT_RGBA = _rgba(TEXT)
WHITE = _rgba((255, 255, 255))


class Treemap(Gtk.Widget):
    """Treemap drawn with GTK 4 snapshots (no cairo bindings needed)."""
    __gsignals__ = {"open-node": (GObject.SignalFlags.RUN_FIRST, None, (object,))}

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True)
        self.node: Node | None = None
        self.tiles: list[tuple[float, float, float, float, Node]] = []
        self.hover: Node | None = None
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._on_tooltip)
        click = Gtk.GestureClick()
        click.connect("released", self._on_click)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", lambda *_: self._set_hover(None))
        self.add_controller(motion)
        self.set_cursor(Gdk.Cursor.new_from_name("pointer", None))

    def set_node(self, node: Node):
        self.node, self.hover = node, None
        self.queue_draw()

    def _hit(self, x, y) -> Node | None:
        for tx, ty, tw, th, n in self.tiles:
            if tx <= x < tx + tw and ty <= y < ty + th:
                return n
        return None

    def _set_hover(self, node):
        if node is not self.hover:
            self.hover = node
            self.queue_draw()

    def _on_motion(self, _c, x, y):
        self._set_hover(self._hit(x, y))

    def _on_click(self, _g, _n, x, y):
        node = self._hit(x, y)
        if node and node.is_dir and node.children:
            self.emit("open-node", node)

    def _on_tooltip(self, _w, x, y, _kb, tooltip):
        node = self._hit(x, y)
        if not node:
            return False
        hint = "\nClick to open" if node.is_dir and node.children else ""
        tooltip.set_text(f"{node.name}\n{fmt(node.size)}\n{node.path}{hint}")
        return True

    def _label(self, snap, text, x, y, w, bold=False, small=False):
        if w < 24:
            return
        layout = self.create_pango_layout(text)
        layout.set_font_description(Pango.FontDescription.from_string(
            f"Sans {'Bold ' if bold else ''}{8 if small else 9}"))
        layout.set_width(int((w - 8) * Pango.SCALE))
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        snap.save()
        point = Graphene.Point()
        point.x, point.y = x + 4, y + 2
        snap.translate(point)
        snap.append_layout(layout, TEXT_RGBA)
        snap.restore()

    def _outline(self, snap, x, y, w, h, t=3):
        for r in ((x, y, w, t), (x, y + h - t, w, t), (x, y, t, h), (x + w - t, y, t, h)):
            snap.append_color(WHITE, _rect(*r))

    def do_snapshot(self, snap):
        self.tiles = []
        width, height = self.get_width(), self.get_height()
        if not self.node or width <= 0 or height <= 0:
            return
        kids = visible_children(self.node)
        rects = squarify([k.size for k in kids], 0, 0, width, height)
        for i, (k, (x, y, w, h)) in enumerate(zip(kids, rects)):
            base = PALETTE[i % len(PALETTE)]
            x, y, w, h = x + 1, y + 1, w - 2, h - 2
            if w <= 0 or h <= 0:
                continue
            self.tiles.append((x, y, w, h, k))
            snap.append_color(_rgba(base, 0.65 if k.group else 0.0), _rect(x, y, w, h))
            if k.is_dir and k.children and w > 70 and h > 50:      # second level inside the tile
                sub = visible_children(k)
                for j, (sx, sy, sw, sh) in enumerate(
                        squarify([s.size for s in sub], x + 3, y + 20, w - 6, h - 23)):
                    if sw < 2 or sh < 2:
                        continue
                    shade = 0.35 + 0.25 * (j % 2) + (0.2 if sub[j].group else 0)
                    snap.append_color(_rgba(base, shade), _rect(sx + 0.5, sy + 0.5, sw - 1, sh - 1))
                    if sw > 60 and sh > 18:
                        self._label(snap, sub[j].name, sx, sy, sw, small=True)
            if h > 16:
                self._label(snap, f"{k.name}  {fmt(k.size)}", x, y, w, bold=True)
            if k is self.hover:
                self._outline(snap, x, y, w, h)


# ------------------------------------------------------------------ bubble widget

def _mix(c, other, t) -> tuple[int, int, int]:
    return tuple(round(a + (b - a) * t) for a, b in zip(c, other))


def _accent() -> Gdk.RGBA:
    style = Adw.StyleManager.get_default()
    if hasattr(style, "get_accent_color_rgba"):          # libadwaita 1.6+
        return style.get_accent_color_rgba()
    return _rgba((0x35, 0x84, 0xe4))


def color_for(index: int):
    return PALETTE[index % len(PALETTE)]


class Bubbles(Gtk.Widget):
    """The biggest items of a folder as bubbles, sized by how much space they take."""
    __gsignals__ = {
        "open-node": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        "show-rest": (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__(hexpand=True, vexpand=True)
        self.items: list[tuple[Node, tuple]] = []          # (node, colour); a group node = "Other items"
        self.selected: set = set()
        self.circles: list[tuple[float, float, float, Node, tuple]] = []
        self.hover: Node | None = None
        self.set_has_tooltip(True)
        self.connect("query-tooltip", self._on_tooltip)
        click = Gtk.GestureClick()
        click.connect("released", self._on_click)
        self.add_controller(click)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda _c, x, y: self._set_hover(self._hit(x, y)))
        motion.connect("leave", lambda *_: self._set_hover(None))
        self.add_controller(motion)
        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self.queue_draw())

    def set_items(self, items, selected):
        self.items, self.selected, self.hover = items, selected, None
        self.queue_draw()

    def _hit(self, x, y):
        for cx, cy, r, node, _c in self.circles:
            if math.hypot(x - cx, y - cy) <= r:
                return node
        return None

    def _set_hover(self, node):
        if node is not self.hover:
            self.hover = node
            self.set_cursor(Gdk.Cursor.new_from_name("pointer", None) if node and self._openable(node) else None)
            self.queue_draw()

    @staticmethod
    def _openable(node) -> bool:
        return node.group and node.name == OTHER or (node.is_dir and bool(node.children))

    def _on_click(self, _g, _n, x, y):
        node = self._hit(x, y)
        if node is None:
            return
        if node.group and node.name == OTHER:
            self.emit("show-rest")
        elif node.is_dir and node.children:
            self.emit("open-node", node)

    def _on_tooltip(self, _w, x, y, _kb, tooltip):
        node = self._hit(x, y)
        if not node:
            return False
        if node.group and node.name == OTHER:
            tooltip.set_text(f"{node.items:,} other items · {fmt(node.size)}\nClick to list them")
        else:
            hint = "\nClick to open" if node.is_dir and node.children else ""
            tooltip.set_text(f"{node.name}\n{fmt(node.size)}\n{node.path}{hint}")
        return True

    def _text(self, snap, text, cx, y, width, size, bold, color):
        layout = self.create_pango_layout(text)
        layout.set_font_description(Pango.FontDescription.from_string(f"Sans {'Bold ' if bold else ''}{size}"))
        layout.set_width(int(width * Pango.SCALE))
        layout.set_alignment(Pango.Alignment.CENTER)
        layout.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        snap.save()
        point = Graphene.Point()
        point.x, point.y = cx - width / 2, y
        snap.translate(point)
        snap.append_layout(layout, color)
        snap.restore()
        return layout.get_pixel_size()[1]

    def _icon(self, snap, name, cx, cy, size):
        theme = Gtk.IconTheme.get_for_display(self.get_display())
        icon = theme.lookup_icon(name, None, size, self.get_scale_factor(), Gtk.TextDirection.NONE, 0)
        snap.save()
        point = Graphene.Point()
        point.x, point.y = cx - size / 2, cy - size / 2
        snap.translate(point)
        icon.snapshot(snap, size, size)
        snap.restore()

    def do_snapshot(self, snap):
        self.circles = []
        width, height = self.get_width(), self.get_height()
        if not self.items or width <= 0 or height <= 0:
            return
        dark = Adw.StyleManager.get_default().get_dark()
        bg = (0x24, 0x24, 0x24) if dark else (0xfa, 0xfa, 0xfa)
        text = WHITE if dark else TEXT_RGBA
        dim = _rgba((0xc0, 0xbf, 0xbc)) if dark else _rgba((0x5e, 0x5c, 0x64))
        accent = _accent()
        packed = spacelens.pack_circles(spacelens.bubble_radii([n.size for n, _c in self.items], smallest=0.4),
                                        aspect=max(1.0, width / max(height, 1)))
        placed = spacelens.fit_circles(packed, width, height, margin=10)
        for (cx, cy, r), (node, colour) in zip(placed, self.items):
            self.circles.append((cx, cy, r, node, colour))
            other = node.group and node.name == OTHER
            fill = _mix(colour, bg, 0.88 if other else (0.62 if dark else 0.55))
            ring = _mix(colour, bg, 0.6 if other else (0.15 if dark else 0.0))
            rect = Gsk.RoundedRect()
            rect.init_from_rect(_rect(cx - r, cy - r, 2 * r, 2 * r), r)
            snap.push_rounded_clip(rect)
            snap.append_color(_rgba(fill), _rect(cx - r, cy - r, 2 * r, 2 * r))
            snap.pop()
            chosen = node in self.selected
            line = 4.0 if chosen else (3.0 if node is self.hover else 1.5)
            color = accent if chosen else _rgba(ring)
            snap.append_border(rect, [line] * 4, [color] * 4)
            # icon, name and size, as much as fits
            inner = r * 1.75
            lines_h = 34 if r > 34 else 16
            icon_size = 48 if r > 95 else (32 if r > 62 else 0)
            top = cy - (icon_size + 4 + lines_h) / 2 if icon_size else cy - lines_h / 2
            if icon_size:
                self._icon(snap, "view-more-symbolic" if other else
                           ("folder" if node.is_dir else "text-x-generic"), cx, top + icon_size / 2, icon_size)
                top += icon_size + 4
            if r < 18:
                continue
            name = (OTHER if r >= 45 else "Other") if other else node.name
            h = self._text(snap, name, cx, top, inner, 10 if r > 50 else 8, True, text)
            if r > 34:
                self._text(snap, fmt(node.size), cx, top + h, inner, 9 if r > 50 else 8, False, dim)
            if chosen and r > 26:
                self._icon(snap, "object-select-symbolic", cx + r * 0.62, cy - r * 0.62, 16)


# ------------------------------------------------------------------ page

def folder_label(path: str) -> str:
    """Short menu label: ~/Documents/project, or the full path outside your home folder."""
    home = str(Path.home())
    if path == home:
        return "Home folder"
    return "~" + path[len(home):] if path.startswith(home + "/") else path


def _row_box(**kw) -> Gtk.Box:
    return Gtk.Box(spacing=10, margin_top=6, margin_bottom=6, margin_start=8, margin_end=10, **kw)


class SpaceMapPage(Gtk.Box):
    LOCATIONS = [("Home folder", str(Path.home()))] + ([] if edition.SANDBOXED else [("Whole Ubuntu drive", "/")])
    CHOOSE = "Choose a folder…"
    MAX_RECENT = 5             # folders you picked stay in the menu (newest first)
    MAX_ROWS = 300             # rows under "Other items"

    def __init__(self, toasts: Adw.ToastOverlay):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.toasts = toasts
        self.root: Node | None = None
        self.current: Node | None = None
        self._cancel = False
        self._scanning = False
        self.locations = list(self.LOCATIONS)         # plus folders you pick
        self._last_choice = 0
        self._setting = 0            # > 0 while Spruce itself changes the menu
        self._picker_open = False
        self.selected: set = set()   # nodes chosen for removal, in any folder
        self.back: list[Node] = []
        self.forward: list[Node] = []
        self.show_rest = False

        bar = Gtk.Box(spacing=8, margin_top=8, margin_bottom=4, margin_start=12, margin_end=12)
        self.model = Gtk.StringList.new([n for n, _ in self.locations] + [self.CHOOSE])
        self.location = Gtk.DropDown(model=self.model, tooltip_text="What to map")
        self.location.connect("notify::selected", self._on_location)
        self.scan_btn = Gtk.Button(label="Scan", css_classes=["suggested-action"])
        self.scan_btn.connect("clicked", self.start_scan)
        bar.append(self.location)
        bar.append(self.scan_btn)
        self.append(bar)

        self.stack = Gtk.Stack(vexpand=True)
        empty = Adw.StatusPage(icon_name="drive-harddisk-symbolic", title="See what fills your drive",
                               description=("Choose your home folder or any folder, and press " if edition.SANDBOXED
                                            else "Choose your home folder, the whole drive or any folder, and press ")
                               + "Scan. Big items show as big bubbles; click one to look inside.")
        self.stack.add_named(empty, "empty")

        scanning = Adw.StatusPage(title="Scanning…")
        sbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        sbox.append(spinner(width_request=32, height_request=32))
        self.progress_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=60,
                                        css_classes=["dim-label"])
        sbox.append(self.progress_label)
        stop = Gtk.Button(label="Stop", halign=Gtk.Align.CENTER, css_classes=["pill"])
        stop.connect("clicked", lambda *_: setattr(self, "_cancel", True))
        sbox.append(stop)
        scanning.set_child(sbox)
        self.stack.add_named(scanning, "scanning")
        self.stack.add_named(self._build_map(), "map")
        self.append(self.stack)

    # ------------------------------------------------------------ layout

    def _build_map(self) -> Gtk.Widget:
        view = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        # navigation: back / forward / up, the folder's name, and how to show it
        nav = Gtk.CenterBox(margin_start=12, margin_end=12, margin_top=4, margin_bottom=8)
        arrows = Gtk.Box(css_classes=["linked"])
        self.back_btn = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back", sensitive=False)
        self.back_btn.connect("clicked", lambda *_: self.go_back())
        self.fwd_btn = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Forward", sensitive=False)
        self.fwd_btn.connect("clicked", lambda *_: self.go_forward())
        self.up_btn = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Up one folder", sensitive=False)
        self.up_btn.connect("clicked", lambda *_: self.current and self.current.parent
                            and self.show_node(self.current.parent))
        for b in (self.back_btn, self.fwd_btn, self.up_btn):
            arrows.append(b)
        nav.set_start_widget(arrows)
        title = Gtk.Box(spacing=8)
        title.append(Gtk.Image(icon_name="folder"))
        self.title_label = Gtk.Label(css_classes=["heading"], ellipsize=Pango.EllipsizeMode.MIDDLE,
                                     max_width_chars=40)
        title.append(self.title_label)
        nav.set_center_widget(title)
        ends = Gtk.Box(spacing=8)
        views = Gtk.Box(css_classes=["linked"])
        self.bubbles_btn = Gtk.ToggleButton(icon_name="view-grid-symbolic", tooltip_text="Bubbles", active=True)
        self.tiles_btn = Gtk.ToggleButton(icon_name="view-dual-symbolic", tooltip_text="Tiles",
                                          group=self.bubbles_btn)
        self.bubbles_btn.connect("toggled", self._on_view)
        views.append(self.bubbles_btn)
        views.append(self.tiles_btn)
        ends.append(views)
        self.open_btn = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Open in Files", sensitive=False)
        self.open_btn.connect("clicked", self._open_in_files)
        ends.append(self.open_btn)
        nav.set_end_widget(ends)
        view.append(nav)

        body = Gtk.Box(spacing=12, margin_start=12, margin_end=12, vexpand=True)
        # left: the folder card and its items
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, css_classes=["card"], width_request=340)
        head = Gtk.Box(spacing=12, margin_top=14, margin_start=14, margin_end=14)
        head.append(Gtk.Image(icon_name="folder", pixel_size=48))
        names = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, spacing=2)
        self.card_name = Gtk.Label(xalign=0, css_classes=["title-3"], ellipsize=Pango.EllipsizeMode.MIDDLE)
        self.card_info = Gtk.Label(xalign=0, css_classes=["dim-label"])
        names.append(self.card_name)
        names.append(self.card_info)
        head.append(names)
        card.append(head)
        self.select_btn = Gtk.MenuButton(label="Select: None", css_classes=["flat"], halign=Gtk.Align.START,
                                         margin_start=8, margin_top=6)
        pop = Gtk.Popover()
        choices = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, margin_top=4, margin_bottom=4)
        for label, everything in (("Everything in this folder", True), ("Nothing in this folder", False)):
            b = Gtk.Button(label=label, css_classes=["flat"])
            b.connect("clicked", lambda _b, e=everything: (pop.popdown(), self.select_all(e)))
            choices.append(b)
        pop.set_child(choices)
        self.select_btn.set_popover(pop)
        card.append(self.select_btn)
        self.list = Gtk.ListBox(css_classes=["navigation-sidebar"], selection_mode=Gtk.SelectionMode.NONE)
        self.list.connect("row-activated", self._on_row)
        card.append(Gtk.ScrolledWindow(child=self.list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        body.append(card)

        # right: bubbles or tiles
        self.views = Gtk.Stack(hexpand=True, vexpand=True)
        self.bubbles = Bubbles()
        self.bubbles.connect("open-node", lambda _b, n: self.show_node(n))
        self.bubbles.connect("show-rest", lambda *_: self.set_show_rest(True))
        self.views.add_named(self.bubbles, "bubbles")
        self.treemap = Treemap()
        self.treemap.connect("open-node", lambda _t, n: self.show_node(n))
        self.views.add_named(self.treemap, "tiles")
        body.append(self.views)
        view.append(body)

        # bottom: the drive, and what is selected
        foot = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_top=10, margin_bottom=12)
        drive = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, width_request=340)
        labels = Gtk.Box()
        self.drive_name = Gtk.Label(xalign=0, hexpand=True, css_classes=["heading"])
        self.drive_use = Gtk.Label(xalign=1, css_classes=["dim-label", "numeric"])
        labels.append(self.drive_name)
        labels.append(self.drive_use)
        drive.append(labels)
        self.drive_bar = Gtk.LevelBar(min_value=0, max_value=1)
        for offset in (Gtk.LEVEL_BAR_OFFSET_LOW, Gtk.LEVEL_BAR_OFFSET_HIGH, Gtk.LEVEL_BAR_OFFSET_FULL):
            self.drive_bar.remove_offset_value(offset)      # one plain colour, not traffic lights
        drive.append(self.drive_bar)
        foot.append(drive)
        self.sel_label = Gtk.Label(xalign=1, hexpand=True, css_classes=["numeric"])
        foot.append(self.sel_label)
        self.review_btn = Gtk.Button(label="Review and Remove…", css_classes=["pill", "destructive-action"],
                                     sensitive=False)
        self.review_btn.connect("clicked", lambda *_: self.review())
        foot.append(self.review_btn)
        view.append(foot)
        return view

    def _on_view(self, *_):
        self.views.set_visible_child_name("bubbles" if self.bubbles_btn.get_active() else "tiles")

    # ------------------------------------------------------------ scanning

    def start_scan(self, *_):
        if self._scanning:
            return
        idx = self.location.get_selected()
        if idx >= len(self.locations):              # "Choose a folder…" is selected
            self._pick_folder()
            return
        name, path = self.locations[idx]
        self.scan_path(path, name)

    # ------------------------------------------------------------ choosing a folder

    def _quietly(self, change):
        """Change the menu without treating it as a user choice. Editing the list moves the
        selected row, and GTK reports that as a new selection; without this guard a row moving
        onto "Choose a folder…" would open the picker again."""
        self._setting += 1
        try:
            return change()
        finally:
            self._setting -= 1

    def _select(self, idx: int):
        self._quietly(lambda: self.location.set_selected(idx))
        self._last_choice = idx

    def _on_location(self, *_):
        if self._setting:
            return
        idx = self.location.get_selected()
        if idx == len(self.locations):              # the "Choose a folder…" item
            self._pick_folder()
        else:
            self._last_choice = idx

    def _pick_folder(self):
        if self._picker_open:                       # never stack a second picker
            return
        self._picker_open = True
        dialog = Gtk.FileDialog(title="Choose a folder to map", modal=True,
                                initial_folder=Gio.File.new_for_path(str(Path.home())))
        dialog.select_folder(self.get_root(), None, self._picked)

    def _picked(self, dialog, result):
        self._picker_open = False
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:                          # cancelled
            folder = None
        path = folder.get_path() if folder else None
        if folder and not path:
            self.toasts.add_toast(Adw.Toast(title="That location isn't on this computer, so it can't be mapped"))
        if not path:
            self._select(self._last_choice)
            return
        self._select(self._quietly(lambda: self.add_location(path)))
        self.scan_path(path, self.locations[self._last_choice][0])

    def add_location(self, path: str) -> int:
        """Put a picked folder in the menu (most recent first, after the built-in ones). Returns its index."""
        path = os.path.abspath(path)
        fixed = len(self.LOCATIONS)
        for i, (_n, p) in enumerate(self.locations):
            if p == path:
                if i < fixed:
                    return i                        # home or / : use the built-in entry
                self.locations.pop(i)
                self.model.remove(i)
                break
        self.locations.insert(fixed, (folder_label(path), path))
        self.model.splice(fixed, 0, [folder_label(path)])
        while len(self.locations) > fixed + self.MAX_RECENT:
            self.locations.pop()
            self.model.remove(len(self.locations))
        return fixed

    def scan_path(self, path: str, name: str = ""):
        if self._scanning:
            return
        self._scanning, self._cancel = True, False
        started = time.monotonic()
        self.scan_btn.set_sensitive(False)
        self.progress_label.set_label(path)
        self.stack.set_visible_child_name("scanning")

        def progress(count, current):
            GLib.idle_add(self.progress_label.set_label, f"{count:,} folders · {current}")

        def work():
            tree = scan_tree(path, progress, lambda: self._cancel)
            GLib.idle_add(self._scan_done, tree, time.monotonic() - started)
        threading.Thread(target=work, daemon=True).start()

    def _scan_done(self, tree, seconds):
        print(f"spruce: space scan finished in {seconds:.1f}s", file=sys.stderr, flush=True)
        self._scanning = False
        self.scan_btn.set_sensitive(True)
        self.scan_btn.set_label("Scan again")
        if tree is None:
            self.stack.set_visible_child_name("map" if self.root else "empty")
            return
        self.set_tree(tree)
        if tree.path == "/":
            self.toasts.add_toast(Adw.Toast(
                title="Folders that need admin rights to read are not counted", timeout=5))

    def set_tree(self, tree: Node):
        """Show a freshly scanned tree (also used by the screenshot tool)."""
        self.root = tree
        self.selected.clear()
        self.back.clear()
        self.forward.clear()
        self.current = None
        self._update_drive()
        self.stack.set_visible_child_name("map")
        self.show_node(tree)

    def _update_drive(self):
        try:
            usage = shutil.disk_usage(self.root.path)
        except OSError:
            return
        used = usage.total - usage.free
        self.drive_name.set_label(edition.DRIVE_LABEL)
        self.drive_use.set_label(f"{fmt(used)} of {fmt(usage.total)} used")
        self.drive_bar.set_value(used / usage.total if usage.total else 0)

    # ------------------------------------------------------------ navigation

    def show_node(self, node: Node, record: bool = True):
        if record and self.current is not None and node is not self.current:
            self.back.append(self.current)
            self.forward.clear()
        self.current = node
        self.show_rest = False
        self.title_label.set_label(folder_label(node.path) if node is self.root else node.name)
        self.card_name.set_label(node.name or node.path)
        inside = max(node.items - 1, 0)
        self.card_info.set_label(f"{fmt(node.size)}  ·  {inside:,} item{'s' if inside != 1 else ''}")
        self.back_btn.set_sensitive(bool(self.back))
        self.fwd_btn.set_sensitive(bool(self.forward))
        self.up_btn.set_sensitive(node.parent is not None)
        self.open_btn.set_sensitive(True)
        self.treemap.set_node(node)
        self.refresh()

    def go_back(self):
        if self.back:
            self.forward.append(self.current)
            self.show_node(self.back.pop(), record=False)

    def go_forward(self):
        if self.forward:
            self.back.append(self.current)
            self.show_node(self.forward.pop(), record=False)

    def set_show_rest(self, show: bool):
        self.show_rest = show
        self.refresh()

    def _on_row(self, _list, row):
        node = getattr(row, "node", None)
        if getattr(row, "toggles_rest", False):
            self.set_show_rest(not self.show_rest)
        elif node is not None and node.is_dir and node.children:
            self.show_node(node)

    def _open_in_files(self, *_):
        if self.current:
            uri = Gio.File.new_for_path(self.current.path).get_uri()
            Gio.AppInfo.launch_default_for_uri(uri, None)

    # ------------------------------------------------------------ list and bubbles

    def refresh(self):
        """Redraw the list, bubbles and selection bar for the current folder."""
        node = self.current
        if node is None:
            return
        top, rest = spacelens.split_items(node)
        colours = {id(n): color_for(i) for i, n in enumerate(top)}
        while (row := self.list.get_row_at_index(0)) is not None:
            self.list.remove(row)
        if not top:
            self.list.append(Gtk.ListBoxRow(child=Gtk.Label(label="This folder is empty", margin_top=12,
                                                            margin_bottom=12, css_classes=["dim-label"]),
                                            activatable=False))
        for n in top:
            self.list.append(self._item_row(n, colours[id(n)]))
        if rest:
            self.list.append(self._rest_row(rest))
            if self.show_rest:
                for n in rest[:self.MAX_ROWS]:
                    self.list.append(self._item_row(n, None, indent=True))
        items = [(n, colours[id(n)]) for n in top]
        if rest:
            other = Node(OTHER, node.path, sum(n.size for n in rest), group=True,
                         items=sum(n.items for n in rest))
            items.append((other, (0x9a, 0x99, 0x96)))
        self.bubbles.set_items(items, self.selected)
        self._update_selection()

    def _item_row(self, node: Node, colour, indent=False) -> Gtk.ListBoxRow:
        opens = node.is_dir and bool(node.children)
        row = Gtk.ListBoxRow(activatable=opens)
        row.node = node
        box = _row_box()
        if indent:
            box.set_margin_start(28)
        reason = spacelens.protected_reason(node)
        if reason:
            info = Gtk.MenuButton(icon_name="help-about-symbolic", css_classes=["flat", "circular"],
                                  valign=Gtk.Align.CENTER, halign=Gtk.Align.CENTER,
                                  tooltip_text="Why can't this be selected?")
            info.set_popover(Gtk.Popover(child=Gtk.Label(label=reason, wrap=True, max_width_chars=34,
                                                         margin_top=8, margin_bottom=8,
                                                         margin_start=8, margin_end=8)))
            lead = info
        else:
            check = Gtk.CheckButton(active=node in self.selected, valign=Gtk.Align.CENTER,
                                    tooltip_text="Choose for removal")
            check.connect("toggled", lambda c, n=node: self.set_selected(n, c.get_active()))
            check.set_halign(Gtk.Align.CENTER)
            lead = check
        slot = Gtk.Box(width_request=34, halign=Gtk.Align.CENTER)      # same width for both, so names line up
        slot.append(lead)
        box.append(slot)
        icon = "folder" if node.is_dir else ("view-more-symbolic" if node.group else "text-x-generic")
        box.append(Gtk.Image(icon_name=icon, pixel_size=24))
        name = Gtk.Label(label=node.name, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE)
        if node.name.startswith(".") or node.group:
            name.add_css_class("dim-label")
        box.append(name)
        if colour is not None:
            dot = Gtk.Label(use_markup=True, label=f"<span foreground='#{''.join(f'{c:02x}' for c in colour)}'>●</span>")
            box.append(dot)
        box.append(Gtk.Label(label=fmt(node.size), css_classes=["dim-label", "numeric"]))
        box.append(Gtk.Image(icon_name="go-next-symbolic", opacity=1.0 if opens else 0.0))
        row.set_child(box)
        return row

    def _rest_row(self, rest) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.toggles_rest = True
        box = _row_box()
        box.append(Gtk.Image(icon_name="pan-down-symbolic" if self.show_rest else "pan-end-symbolic"))
        count = len(rest)
        box.append(Gtk.Label(label=f"Other items ({count:,})", xalign=0, hexpand=True))
        box.append(Gtk.Label(label=fmt(sum(n.size for n in rest)), css_classes=["dim-label", "numeric"]))
        row.set_child(box)
        return row

    # ------------------------------------------------------------ selection

    def selectable_here(self) -> list[Node]:
        if self.current is None:
            return []
        return [n for n in self.current.children if n.size > 0 and not spacelens.protected_reason(n)]

    def set_selected(self, node: Node, on: bool):
        if on:
            self.selected.add(node)
        else:
            self.selected.discard(node)
        self.bubbles.queue_draw()
        self._update_selection()

    def select_all(self, everything: bool):
        for n in self.selectable_here():
            (self.selected.add if everything else self.selected.discard)(n)
        self.refresh()

    def _update_selection(self):
        here = self.selectable_here()
        chosen_here = sum(1 for n in here if n in self.selected)
        state = "None" if chosen_here == 0 else ("All" if chosen_here == len(here) else "Some")
        self.select_btn.set_label(f"Select: {state}")
        self.select_btn.set_sensitive(bool(here))
        chosen = spacelens.effective_selection(self.selected)
        if chosen:
            n = len(chosen)
            self.sel_label.set_label(f"{n} item{'s' if n != 1 else ''} selected  ·  "
                                     f"{fmt(sum(c.size for c in chosen))}")
        else:
            self.sel_label.set_label("No items selected")
        self.review_btn.set_sensitive(bool(chosen))

    # ------------------------------------------------------------ removing

    def review(self):
        chosen = spacelens.effective_selection(self.selected)
        if not chosen:
            return
        total = sum(n.size for n in chosen)
        rows = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE)
        for n in chosen[:200]:
            r = Adw.ActionRow(title=GLib.markup_escape_text(n.name),
                              subtitle=GLib.markup_escape_text(folder_label(os.path.dirname(n.path))))
            r.add_prefix(Gtk.Image(icon_name="folder" if n.is_dir else "text-x-generic"))
            r.add_suffix(Gtk.Label(label=fmt(n.size), css_classes=["dim-label", "numeric"]))
            rows.append(r)
        scroller = Gtk.ScrolledWindow(child=rows, propagate_natural_height=True, max_content_height=280,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)
        n = len(chosen)
        body = (f"It takes {fmt(total)}. It stays in the Trash, where you can restore it, until you empty it."
                if n == 1 else
                f"Together they take {fmt(total)}. They stay in the Trash, where you can restore them, "
                "until you empty it.")
        alert(self, f"Move {n} item{'s' if n != 1 else ''} to the Trash?", body, "Move to Trash",
              on_confirm=lambda: self._remove(chosen), extra=scroller)

    def _remove(self, chosen):
        self.review_btn.set_sensitive(False)
        in_thread(lambda: files.move_to_trash([n.path for n in chosen]),
                  lambda result: self._removed(chosen, result))

    def _removed(self, chosen, result):
        gone = [n for n in chosen if not os.path.lexists(n.path)]
        spacelens.remove_from_tree(gone)
        gone_paths = [n.path for n in gone]
        self.selected = {s for s in self.selected
                         if not any(s.path == p or s.path.startswith(p + os.sep) for p in gone_paths)}
        if isinstance(result, Exception):
            alert(self, "Could not move items to the Trash", str(result))
        else:
            _moved, errors = result
            if errors:
                alert(self, f"{len(errors)} item{'s were' if len(errors) != 1 else ' was'} not moved",
                      "\n".join(errors[:15]))
        if gone:
            self.toasts.add_toast(Adw.Toast(
                title=f"Moved {len(gone)} item{'s' if len(gone) != 1 else ''} to the Trash · "
                      f"{fmt(sum(n.size for n in gone))}"))
        # if the folder on screen was inside something removed, step out of it
        node = self.current
        while node is not None and node.parent is not None and node not in node.parent.children:
            node = node.parent
        self.back = [b for b in self.back if not any(b.path == p or b.path.startswith(p + os.sep) for p in gone_paths)]
        self.forward.clear()
        self._update_drive()
        self.current = None
        self.show_node(node or self.root, record=False)
