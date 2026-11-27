"""Similar photos: find near-identical pictures (resized, re-saved, burst shots).

Each photo gets a 64-bit "difference hash" from a tiny 9x8 grayscale copy:
photos that look alike get hashes that differ in only a few bits. Images are
decoded with GdkPixbuf (part of GTK), so no extra packages are needed.
Hashes are cached so later scans only look at new or changed photos.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import files

HOME = Path.home()
EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif", ".avif", ".bmp", ".gif", ".tif", ".tiff"}
DEFAULT_FOLDERS = ["Pictures", "Downloads", "Desktop"]     # Documents is mostly project assets
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or HOME / ".cache") / "spruce/photo-hashes.json"
THRESHOLDS = {"Nearly identical": 4, "Very similar": 8, "Similar": 12}
MIN_SIZE = 20 * 1000                     # skip icons and tiny graphics


@dataclass
class Photo:
    path: str
    size: int
    mtime: float
    width: int = 0
    height: int = 0
    hash: int = 0

    @property
    def pixels(self) -> int:
        return self.width * self.height

    @property
    def name(self) -> str:
        return os.path.basename(self.path)


@dataclass
class PhotoGroup:
    photos: list[Photo] = field(default_factory=list)     # photos[0] is the suggested one to keep

    @property
    def wasted(self) -> int:
        return sum(p.size for p in self.photos[1:])


def dhash(path: str) -> tuple[int, int, int] | None:
    """(hash, width, height) of an image, or None if it can't be read."""
    import gi
    gi.require_version("GdkPixbuf", "2.0")
    from gi.repository import GdkPixbuf, GLib
    try:
        _fmt, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
        if not width:
            return None
        pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, 9, 8, False)
    except (GLib.Error, TypeError):
        return None
    if pb.get_width() != 9 or pb.get_height() != 8:
        pb = pb.scale_simple(9, 8, GdkPixbuf.InterpType.BILINEAR)
    data = pb.read_pixel_bytes().get_data()
    stride, channels = pb.get_rowstride(), pb.get_n_channels()
    bits = 0
    for y in range(8):
        row = y * stride
        gray = [(data[row + x * channels] * 299 + data[row + x * channels + 1] * 587
                 + data[row + x * channels + 2] * 114) for x in range(9)]
        for x in range(8):
            bits = (bits << 1) | (gray[x] > gray[x + 1])
    return bits, width, height


def distance(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def find_photos(folders: list[Path], cancelled=None) -> list[Photo]:
    out = []
    for folder in folders:
        if not folder.is_dir():
            continue
        for p, st in files.walk_files(folder, cancelled=cancelled):
            if os.path.splitext(p)[1].lower() in EXTENSIONS and st.st_size >= MIN_SIZE:
                out.append(Photo(p, st.st_size, st.st_mtime))
    return out


def _load_cache() -> dict:
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def _save_cache(cache: dict) -> None:
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache))
    except OSError:
        pass


def hash_photos(photos: list[Photo], progress=None, cancelled=None) -> list[Photo]:
    """Fill in hashes (from cache where possible). Returns photos that could be read."""
    cache = _load_cache()
    done, last = [], 0.0
    for i, ph in enumerate(photos):
        if cancelled and cancelled():
            break
        hit = cache.get(ph.path)
        if hit and hit[0] == ph.size and hit[1] == ph.mtime:
            ph.hash, ph.width, ph.height = hit[2], hit[3], hit[4]
        else:
            r = dhash(ph.path)
            if r is None:
                continue
            ph.hash, ph.width, ph.height = r
            cache[ph.path] = [ph.size, ph.mtime, ph.hash, ph.width, ph.height]
        done.append(ph)
        if progress and time.monotonic() - last > 0.25:
            last = time.monotonic()
            progress(i + 1, len(photos))
    live = {p.path for p in photos}
    _save_cache({k: v for k, v in cache.items() if k in live or os.path.exists(k)})
    return done


def _keep_score(p: Photo):
    """Lower is better to keep: highest resolution, then biggest file, then not in Downloads."""
    return (-p.pixels, -p.size, "/downloads/" in p.path.lower(), p.mtime)


def same_shape(a: Photo, b: Photo, tolerance: float = 0.06) -> bool:
    """Resized copies keep their shape; a portrait and a landscape shot are never "similar"."""
    if not (a.width and a.height and b.width and b.height):
        return True
    ra, rb = a.width / a.height, b.width / b.height
    return abs(ra - rb) / max(ra, rb) <= tolerance


def group_similar(photos: list[Photo], threshold: int = 8) -> list[PhotoGroup]:
    """Groups of look-alike photos.

    Each group is built around one photo (the best one to keep): a photo joins only if it is
    within `threshold` bits of *that* photo and has the same shape. Comparing with the group's
    anchor, not with any member, stops chains (A looks like B, B like C) from merging unrelated
    pictures into one huge group.
    """
    # Flat images (all-same hash) match each other by accident: leave them out.
    usable = [p for p in photos if p.hash not in (0, (1 << 64) - 1)]
    usable.sort(key=_keep_score)
    taken = [False] * len(usable)
    groups = []
    for i, anchor in enumerate(usable):
        if taken[i]:
            continue
        members = [anchor]
        for j in range(i + 1, len(usable)):
            if not taken[j] and (anchor.hash ^ usable[j].hash).bit_count() <= threshold \
                    and same_shape(anchor, usable[j]):
                taken[j] = True
                members.append(usable[j])
        if len(members) > 1:
            taken[i] = True
            groups.append(PhotoGroup(members))
    groups.sort(key=lambda g: g.wasted, reverse=True)
    return groups


def find_similar(folders: list[Path] | None = None, threshold: int = 8, progress=None, cancelled=None):
    folders = folders or [HOME / f for f in DEFAULT_FOLDERS]
    photos = find_photos(folders, cancelled)
    photos = hash_photos(photos, progress, cancelled)
    return group_similar(photos, threshold), len(photos)
