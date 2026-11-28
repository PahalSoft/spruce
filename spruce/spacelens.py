"""Space Map logic without GTK: which items to list, which may be removed, what is
selected, and where the bubbles go."""
from __future__ import annotations

import math
import os
from pathlib import Path

from .sizescan import Node

TOP_ITEMS = 7          # items listed (and drawn as bubbles) before "Other items"

HOME = Path.home()

# Folders in your home that Spruce never removes as a whole: you open them and pick
# what's inside. Standard folders are also found under their translated names.
STANDARD = {"Desktop", "Documents", "Downloads", "Music", "Pictures", "Public", "Templates", "Videos"}
SETTINGS = {".config", ".local", ".var", "snap", ".mozilla", ".thunderbird", ".pki"}
# Never offered for removal at any depth: keys, passwords and the Trash itself.
SECRETS = (".ssh", ".gnupg", ".password-store", ".local/share/keyrings")
TRASH = ".local/share/Trash"


def standard_folders() -> set[str]:
    """Full paths of your standard folders (Documents and so on), in your language."""
    out = {str(HOME / n) for n in STANDARD}
    try:
        from gi.repository import GLib
        for i in range(GLib.UserDirectory.N_DIRECTORIES):
            d = GLib.get_user_special_dir(GLib.UserDirectory(i))
            if d:
                out.add(os.path.normpath(d))
    except (ImportError, ValueError, AttributeError):
        pass
    out.discard(str(HOME))
    return out


_STANDARD_CACHE: set[str] | None = None


def protected_reason(node: Node, home: Path = HOME, standard: set[str] | None = None) -> str | None:
    """Why `node` can't be selected for removal, or None if it can."""
    global _STANDARD_CACHE
    if node.group:
        return "These small files are counted together. Open the folder in Files to remove some of them."
    path = os.path.normpath(node.path)
    home_s = str(home)
    if path == home_s or not path.startswith(home_s + os.sep):
        return "Spruce only removes things inside your home folder."
    rel = path[len(home_s) + 1:]
    for secret in SECRETS:
        if rel == secret or rel.startswith(secret + os.sep):
            return "This holds keys or passwords, so Spruce never removes it."
    if rel == TRASH or rel.startswith(TRASH + os.sep):
        return "This is already in the Trash. Empty the Trash in Cleanup."
    if standard is None:
        if _STANDARD_CACHE is None:
            _STANDARD_CACHE = standard_folders() if home == HOME else set()
        standard = _STANDARD_CACHE if home == HOME else {str(home / n) for n in STANDARD}
    if path in standard:
        return "This is one of your standard folders. Open it to choose what to remove inside."
    if os.sep not in rel and rel in SETTINGS:
        return "This holds your apps' settings and data. Open it to choose what to remove inside."
    return None


def split_items(node: Node, top: int = TOP_ITEMS) -> tuple[list[Node], list[Node]]:
    """The biggest items in `node`, and the rest ("Other items"). Empty items are left out."""
    kids = [c for c in node.children if c.size > 0]
    return kids[:top], kids[top:]


def effective_selection(selected) -> list[Node]:
    """The selected nodes that aren't inside another selected node, biggest first."""
    chosen = set(map(id, selected))
    out = []
    for n in selected:
        p = n.parent
        while p is not None and id(p) not in chosen:
            p = p.parent
        if p is None:
            out.append(n)
    return sorted(out, key=lambda n: n.size, reverse=True)


def remove_from_tree(nodes) -> None:
    """Take removed items out of the tree, so every folder above them shrinks to match."""
    for n in nodes:
        parent = n.parent
        if parent is None or n not in parent.children:
            continue
        parent.children.remove(n)
        p = parent
        while p is not None:
            p.size -= n.size
            p.items -= n.items
            p.children.sort(key=lambda c: c.size, reverse=True)
            p = p.parent


def bubble_radii(sizes: list[float], smallest: float = 0.22) -> list[float]:
    """Radius per bubble: area follows size, but no bubble is smaller than `smallest`
    of the biggest, so every label stays readable."""
    if not sizes:
        return []
    big = math.sqrt(max(max(sizes), 1))
    return [max(math.sqrt(max(s, 0)), big * smallest) for s in sizes]


def pack_circles(radii: list[float], gap: float = 0.06, aspect: float = 1.0) -> list[tuple[float, float, float]]:
    """Place circles (biggest first) touching each other, as close to the middle as they
    fit; `aspect` > 1 spreads them sideways to fill a wide area. Returns (x, y, r) each.
    `gap` is the space between circles, as a share of the biggest radius."""
    if not radii:
        return []
    space = gap * max(radii)
    placed: list[tuple[float, float, float]] = []
    for r in radii:
        if not placed:
            placed.append((0.0, 0.0, r))
            continue
        best = None
        for px, py, pr in placed:
            d = pr + r + space
            for k in range(96):
                a = 2 * math.pi * k / 96
                x, y = px + d * math.cos(a), py + d * math.sin(a)
                if all(math.hypot(x - qx, y - qy) >= qr + r + space - 1e-6 for qx, qy, qr in placed):
                    score = math.hypot(x / aspect, y)
                    if best is None or score < best[0]:
                        best = (score, x, y)
        placed.append((best[1], best[2], r))
    return placed


def fit_circles(circles, width: float, height: float, margin: float = 12.0):
    """Scale and move packed circles to fill a width x height area, centred."""
    if not circles or width <= 2 * margin or height <= 2 * margin:
        return []
    left = min(x - r for x, y, r in circles)
    right = max(x + r for x, y, r in circles)
    top = min(y - r for x, y, r in circles)
    bottom = max(y + r for x, y, r in circles)
    scale = min((width - 2 * margin) / (right - left), (height - 2 * margin) / (bottom - top))
    ox = (width - (right - left) * scale) / 2 - left * scale
    oy = (height - (bottom - top) * scale) / 2 - top * scale
    return [(x * scale + ox, y * scale + oy, r * scale) for x, y, r in circles]
