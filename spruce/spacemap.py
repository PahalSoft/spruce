"""Space Map: scan a folder tree and show it as a clickable treemap."""
from __future__ import annotations

import os
import stat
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
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Graphene, Gtk, Pango  # noqa: E402

fmt = GLib.format_size
SMALL_FILE = 1 << 20          # files under 1 MiB are grouped per folder
MAX_TILES = 60                # tiles drawn per level; the rest become "smaller items"
PALETTE = [(0x62, 0xa0, 0xea), (0x57, 0xe3, 0x89), (0xf8, 0xe4, 0x5c), (0xff, 0xa3, 0x48),
           (0xf6, 0x61, 0x51), (0xc0, 0x61, 0xcb), (0xcd, 0xab, 0x8f), (0x5b, 0xc8, 0xaf),
           (0x99, 0xc1, 0xf1), (0xdc, 0x8a, 0xdd)]
TEXT = (0x24 / 255, 0x1f / 255, 0x31 / 255)


# ------------------------------------------------------------------ model

class Node:
    __slots__ = ("name", "path", "size", "is_dir", "children", "parent", "group")

    def __init__(self, name, path, size=0, is_dir=False, parent=None, group=False):
        self.name, self.path, self.size, self.is_dir = name, path, size, is_dir
        self.children: list[Node] = []
        self.parent, self.group = parent, group

    def __repr__(self):
        return f"Node({self.name!r}, {self.size})"


def scan_tree(root: str, progress=None, cancelled=lambda: False) -> Node | None:
    """Build a size tree of `root`, staying on its filesystem. Small files are grouped."""
    root = os.path.abspath(root)
    dev = os.lstat(root).st_dev
    top = Node(os.path.basename(root) or root, root, is_dir=True)
    stack, order, last = [top], [], 0.0
    while stack:
        if cancelled():
            return None
        node = stack.pop()
        order.append(node)
        if progress and time.monotonic() - last > 0.2:
            last = time.monotonic()
            progress(len(order), node.path)
        small_size = small_count = 0
        try:
            with os.scandir(node.path) as it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        if st.st_dev == dev:
                            child = Node(e.name, e.path, is_dir=True, parent=node)
                            node.children.append(child)
                            stack.append(child)
                    else:
                        size = st.st_blocks * 512
                        if size >= SMALL_FILE:
                            node.children.append(Node(e.name, e.path, size, parent=node))
                        else:
                            small_size += size
                            small_count += 1
        except OSError:
            pass
        if small_count:
            label = f"{small_count} small file" + ("s" if small_count > 1 else "")
            node.children.append(Node(label, node.path, small_size, parent=node, group=True))
    for node in reversed(order):            # children come after parents in `order`
        if node.is_dir:
            node.size = sum(c.size for c in node.children)
            node.children.sort(key=lambda c: c.size, reverse=True)
    return top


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


# ------------------------------------------------------------------ page

def folder_label(path: str) -> str:
    """Short menu label: ~/Documents/project, or the full path outside your home folder."""
    home = str(Path.home())
    if path == home:
        return "Home folder"
    return "~" + path[len(home):] if path.startswith(home + "/") else path


class SpaceMapPage(Gtk.Box):
    LOCATIONS = [("Home folder", str(Path.home())), ("Whole Ubuntu drive", "/")]
    CHOOSE = "Choose a folder…"
    MAX_RECENT = 5             # folders you picked stay in the menu (newest first)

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

        bar = Gtk.Box(spacing=8, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        self.model = Gtk.StringList.new([n for n, _ in self.locations] + [self.CHOOSE])
        self.location = Gtk.DropDown(model=self.model, tooltip_text="What to map")
        self.location.connect("notify::selected", self._on_location)
        self.scan_btn = Gtk.Button(label="Scan", css_classes=["suggested-action"])
        self.scan_btn.connect("clicked", self.start_scan)
        self.up_btn = Gtk.Button(icon_name="go-up-symbolic", tooltip_text="Up one folder", sensitive=False)
        self.up_btn.connect("clicked", lambda *_: self.current and self.current.parent
                            and self.show_node(self.current.parent))
        self.path_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.MIDDLE,
                                    css_classes=["dim-label"])
        self.open_btn = Gtk.Button(label="Open in Files", sensitive=False)
        self.open_btn.connect("clicked", self._open_in_files)
        for w in (self.location, self.scan_btn, self.up_btn, self.path_label, self.open_btn):
            bar.append(w)
        self.append(bar)

        self.stack = Gtk.Stack(vexpand=True)
        empty = Adw.StatusPage(icon_name="drive-harddisk-symbolic", title="See what fills your drive",
                               description="Choose your home folder, the whole drive or any folder, and press "
                                           "Scan. Big folders show as big tiles; click a tile to look inside.")
        self.stack.add_named(empty, "empty")

        scanning = Adw.StatusPage(title="Scanning…")
        sbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER)
        sbox.append(Adw.Spinner(width_request=32, height_request=32))
        self.progress_label = Gtk.Label(ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=60,
                                        css_classes=["dim-label"])
        sbox.append(self.progress_label)
        stop = Gtk.Button(label="Stop", halign=Gtk.Align.CENTER, css_classes=["pill"])
        stop.connect("clicked", lambda *_: setattr(self, "_cancel", True))
        sbox.append(stop)
        scanning.set_child(sbox)
        self.stack.add_named(scanning, "scanning")

        map_box = Gtk.Box(spacing=0)
        self.treemap = Treemap()
        self.treemap.set_margin_start(12)
        self.treemap.set_margin_bottom(12)
        self.treemap.connect("open-node", lambda _t, n: self.show_node(n))
        map_box.append(self.treemap)
        self.list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.list.connect("row-activated", self._on_row)
        scroller = Gtk.ScrolledWindow(child=self.list, width_request=300,
                                      hscrollbar_policy=Gtk.PolicyType.NEVER)
        map_box.append(scroller)
        self.stack.add_named(map_box, "map")
        self.append(self.stack)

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
        self.root = tree
        if tree.path == "/":
            self.toasts.add_toast(Adw.Toast(
                title="Folders that need admin rights to read are not counted", timeout=5))
        self.stack.set_visible_child_name("map")
        self.show_node(tree)

    # ------------------------------------------------------------ navigation

    def show_node(self, node: Node):
        self.current = node
        self.treemap.set_node(node)
        self.path_label.set_label(f"{node.path}  ·  {fmt(node.size)}")
        self.up_btn.set_sensitive(node.parent is not None)
        self.open_btn.set_sensitive(True)
        while (row := self.list.get_row_at_index(0)) is not None:
            self.list.remove(row)
        for child in [c for c in node.children if c.size > 0][:200]:
            share = child.size / node.size * 100 if node.size else 0
            row = Adw.ActionRow(title=GLib.markup_escape_text(child.name),
                                subtitle=f"{fmt(child.size)} · {share:.1f}%")
            icon = "folder-symbolic" if child.is_dir else (
                "view-more-symbolic" if child.group else "text-x-generic-symbolic")
            row.add_prefix(Gtk.Image(icon_name=icon))
            if child.is_dir and child.children:
                row.set_activatable(True)
                row.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            row.node = child
            self.list.append(row)

    def _on_row(self, _list, row):
        node = getattr(row, "node", None)
        if node and node.is_dir and node.children:
            self.show_node(node)

    def _open_in_files(self, *_):
        if self.current:
            uri = Gio.File.new_for_path(self.current.path).get_uri()
            Gio.AppInfo.launch_default_for_uri(uri, None)
