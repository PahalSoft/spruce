"""Applications engine: list installed apps, plan safe uninstalls, find leftovers.

Covers apt (.deb), Snap and Flatpak apps that have a launcher. Uninstalling runs
through the admin helper; leftover settings/cache folders go to the Trash.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .engine import parse_size, size_of

HOME = Path.home()
LEFTOVER_ROOTS = [".config", ".local/share", ".cache", ".local/state"]
VALID_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,127}$")   # keep in sync with helper.py

# Never offered for removal: Ubuntu needs these. Keep in sync with helper.py.
PROTECTED_APT = {
    "ubuntu-desktop", "ubuntu-desktop-minimal", "ubuntu-minimal", "ubuntu-standard", "gnome-shell",
    "gdm3", "nautilus", "gnome-control-center", "gnome-settings-daemon", "gnome-session",
    "snapd", "apt", "dpkg", "sudo", "systemd", "network-manager", "pipewire", "wireplumber",
    "xdg-desktop-portal", "xdg-desktop-portal-gnome", "software-properties-gtk", "update-manager",
    "ptyxis", "gnome-terminal", "yelp", "gnome-shell-extension-prefs", "policykit-1", "polkitd",
    "python3", "python3-gi", "libadwaita-1-0", "libgtk-4-1", "bluez", "cups", "plymouth",
}
PROTECTED_PREFIXES = ("linux-image", "linux-generic", "linux-modules", "ubuntu-desktop", "gnome-shell",
                      "libc6", "systemd", "grub", "shim")
PROTECTED_SNAPS = {"snapd", "snap-store", "firmware-updater", "desktop-security-center",
                   "prompting-client", "bare", "snapd-desktop-integration"}
HIDDEN_SNAP_PREFIXES = ("core", "gnome-", "gtk-common-themes", "mesa-", "kf5-", "kf6-", "wine-platform")

# Folder names in ~/.config etc. that belong to the desktop itself, never "leftovers".
SYSTEM_DIRS = {
    "autostart", "dconf", "enchant", "evolution", "fontconfig", "goa10", "gtk20", "gtk30", "gtk40",
    "ibus", "mimeappslist", "monitorsxml", "nautilus", "pulse", "systemd", "userdirsdirs",
    "userdirslocale", "procps", "gnomeinitialsetup", "gnomeinitialsetupdone", "updatenotifier",
    "tilingassistant", "ubuntuinsights", "configstore", "trash", "applications", "backgrounds",
    "fonts", "icons", "sounds", "themes", "keyrings", "recentlyusedxbel", "gvfsmetadata",
    "gnomeshell", "gnomesettingsdaemon", "gnomeremotedesktop", "icc", "pki",
    "usersessionmigration", "flatpak", "containers", "tracker3", "thumbnails", "mesashadercache",
    "gstreamer10", "kio", "kservices5", "mozilla", "pip", "npm", "fontconfig", "wireplumber",
    "xdgdesktopportal", "gnomecontrolcenter", "orggnomesettingsdaemon", "spruce", "mime",
    "nvidia", "nvidiasettings", "gnometextediter", "keyringsdir", "session", "ubuntuadvantage",
    "motd", "vlc", "abrt", "gnomeboxes", "pipewire", "speechdispatcher", "ibustable",
}


@dataclass
class App:
    source: str                 # "apt", "snap" or "flatpak"
    package: str
    name: str
    version: str = ""
    size: int = 0
    icon: str = ""              # Gio.Icon string
    desktop_ids: list[str] = field(default_factory=list)
    wm_classes: list[str] = field(default_factory=list)
    protected: bool = False
    flatpak_user: bool = False

    @property
    def key(self) -> str:
        return f"{self.source}:{self.package}"

    @property
    def source_label(self) -> str:
        return {"apt": "Ubuntu package", "snap": "Snap", "flatpak": "Flatpak"}[self.source]


@dataclass
class UninstallPlan:
    app: App
    removes: list[str] = field(default_factory=list)   # packages that will be removed
    blocked: str = ""
    leftovers: list[tuple[Path, int]] = field(default_factory=list)


@dataclass
class Orphan:
    path: Path
    size: int
    last_change: float


def _run(cmd, timeout=60) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "LANG": "C"}).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def is_protected_apt(pkg: str) -> bool:
    return pkg in PROTECTED_APT or pkg.startswith(PROTECTED_PREFIXES)


# ------------------------------------------------------------------ listing

def _desktop_info(path: str):
    from gi.repository import Gio
    try:
        info = Gio.DesktopAppInfo.new_from_filename(path)
    except TypeError:
        return None
    if info is None or info.get_nodisplay() or info.get_is_hidden():
        return None
    icon = info.get_icon()
    return {
        "id": os.path.basename(path)[:-len(".desktop")],
        "name": info.get_display_name() or info.get_name(),
        "icon": icon.to_string() if icon else "",
        "wm": info.get_startup_wm_class() or "",
    }


def list_apt_apps() -> list[App]:
    files = sorted(str(p) for p in Path("/usr/share/applications").glob("*.desktop"))
    if not files:
        return []
    owners: dict[str, str] = {}
    for line in _run(["dpkg", "-S", *files]).splitlines():
        pkgs, _, path = line.partition(": ")
        if path in files:
            owners[path] = pkgs.split(",")[0].split(":")[0].strip()
    meta = {}
    for line in _run(["dpkg-query", "-W", "-f=${Package}\t${Installed-Size}\t${Version}\t${Priority}\n"]).splitlines():
        p = line.split("\t")
        if len(p) == 4:
            meta[p[0]] = (int(p[1] or 0) * 1024, p[2], p[3])
    apps: dict[str, App] = {}
    for f in files:
        pkg = owners.get(f)
        info = _desktop_info(f)
        if not pkg or not info:
            continue
        size, version, priority = meta.get(pkg, (0, "", ""))
        app = apps.get(pkg)
        if not app:
            app = apps[pkg] = App("apt", pkg, info["name"], version, size, info["icon"],
                                  protected=is_protected_apt(pkg) or priority in ("required", "important"))
        app.desktop_ids.append(info["id"])
        if info["wm"]:
            app.wm_classes.append(info["wm"])
    return list(apps.values())


def list_snap_apps() -> list[App]:
    apps = []
    desktop_dir = Path("/var/lib/snapd/desktop/applications")
    for line in _run(["snap", "list"]).splitlines()[1:]:
        c = line.split()
        if len(c) < 6:
            continue
        name, version, rev, notes = c[0], c[1], c[2], c[-1]
        if any(n in notes for n in ("base", "core", "snapd", "gadget", "kernel")) or name.startswith(HIDDEN_SNAP_PREFIXES):
            continue
        app = App("snap", name, name, version, size_of(Path(f"/var/lib/snapd/snaps/{name}_{rev}.snap")),
                  "application-x-executable", protected=name in PROTECTED_SNAPS)
        for f in sorted(desktop_dir.glob(f"{name}_*.desktop")):
            info = _desktop_info(str(f))
            if info:
                if not app.desktop_ids:
                    app.name, app.icon = info["name"], info["icon"] or app.icon
                app.desktop_ids.append(info["id"])
                if info["wm"]:
                    app.wm_classes.append(info["wm"])
        apps.append(app)
    return apps


def list_flatpak_apps() -> list[App]:
    if not shutil.which("flatpak"):
        return []
    apps = []
    out = _run(["flatpak", "list", "--app", "--columns=application,name,version,size,installation"])
    for line in out.splitlines():
        c = line.split("\t")
        if len(c) >= 5:
            apps.append(App("flatpak", c[0], c[1] or c[0], c[2], parse_size(c[3].replace(" ", ""), base=1000),
                            c[0], desktop_ids=[c[0]], flatpak_user=c[4].strip() == "user"))
    return apps


def list_apps() -> list[App]:
    apps = list_apt_apps() + list_snap_apps() + list_flatpak_apps()
    apps.sort(key=lambda a: a.size, reverse=True)
    return apps


# ------------------------------------------------------------------ leftovers

def app_keys(app: App) -> set[str]:
    """Normalised names an app's settings folders are likely to use."""
    raw = {app.package, app.name, *app.wm_classes}
    for d in app.desktop_ids:
        raw.add(d)
        raw.add(d.split("_")[-1])          # snap: firefox_firefox -> firefox
        raw.add(d.split(".")[-1])          # org.gnome.Ptyxis -> Ptyxis
    for suffix in ("-stable", "-beta", "-desktop", "-ce", "-bin", "-browser"):
        raw |= {r[: -len(suffix)] for r in list(raw) if r.lower().endswith(suffix)}
    return {k for k in (norm(r) for r in raw) if len(k) >= 3}


def is_cache_like(path: Path) -> bool:
    """Leftovers that are only cache/state (safe to tick by default), not settings or data."""
    rel = str(path.relative_to(HOME)) if HOME in path.parents else str(path)
    return rel.startswith((".cache/", ".local/state/"))


def find_leftovers(app: App) -> list[tuple[Path, int]]:
    keys = app_keys(app)
    found = []
    for root in LEFTOVER_ROOTS:
        base = HOME / root
        try:
            entries = list(base.iterdir())
        except OSError:
            continue
        for p in entries:
            n = norm(p.name)
            if n in SYSTEM_DIRS:
                continue
            # exact match, or the folder name starts with the app's name (BraveSoftware -> brave)
            if n in keys or any(len(k) >= 5 and n.startswith(k) for k in keys):
                found.append(p)
    if app.source == "snap":
        found.append(HOME / "snap" / app.package)
    if app.source == "flatpak":
        found.append(HOME / ".var/app" / app.package)
    return [(p, size_of(p)) for p in found if p.exists()]


def _path_binaries() -> set[str]:
    names = set()
    for d in os.environ.get("PATH", "").split(":"):
        try:
            names |= {norm(n) for n in os.listdir(d)}
        except OSError:
            pass
    return names


def find_orphans(apps: list[App], min_age_days: int = 30, min_size: int = 1 << 20) -> list[Orphan]:
    """Folders in ~/.config, ~/.local/share, ~/.cache, ~/.local/state and ~/snap that no
    installed app, package or command matches, and that haven't changed in `min_age_days`."""
    known = set(SYSTEM_DIRS) | _path_binaries()
    for a in apps:
        known |= app_keys(a)
    known |= {norm(p) for p in _run(["dpkg-query", "-W", "-f=${Package}\n"]).split()}
    known |= {norm(line.split()[0]) for line in _run(["snap", "list"]).splitlines()[1:] if line.split()}
    cutoff = time.time() - min_age_days * 86400
    orphans = []
    roots = [HOME / r for r in LEFTOVER_ROOTS] + [HOME / "snap"]
    for base in roots:
        try:
            entries = [p for p in base.iterdir() if p.is_dir() and not p.is_symlink()]
        except OSError:
            continue
        for p in entries:
            n = norm(p.name)
            if n in known or p.name.startswith(".") or _prefix_known(n, known):
                continue
            changed = _last_change(p)
            if changed > cutoff:
                continue
            size = size_of(p)
            if size >= min_size:
                orphans.append(Orphan(p, size, changed))
    orphans.sort(key=lambda o: o.size, reverse=True)
    return orphans


def _prefix_known(name: str, known: set[str]) -> bool:
    """Generous match for orphan detection: when unsure, treat a folder as belonging to an app."""
    if len(name) < 4:
        return True
    return any(len(k) >= 4 and (name.startswith(k) or k.startswith(name)) for k in known)


def _last_change(p: Path) -> float:
    """Newest modification time of the folder and its direct contents."""
    newest = p.stat().st_mtime
    try:
        for e in os.scandir(p):
            try:
                newest = max(newest, e.stat(follow_symlinks=False).st_mtime)
            except OSError:
                pass
    except OSError:
        pass
    return newest


# ------------------------------------------------------------------ uninstall

def plan_uninstall(app: App) -> UninstallPlan:
    plan = UninstallPlan(app)
    if app.protected:
        plan.blocked = f"{app.name} is part of Ubuntu and can't be removed here."
        return plan
    if not VALID_NAME.match(app.package):
        plan.blocked = "Unusual package name; remove it with your package manager instead."
        return plan
    if app.source == "apt":
        out = _run(["apt-get", "-s", "remove", "--purge", app.package])
        plan.removes = re.findall(r"^(?:Purg|Remv) (\S+)", out, re.M)
        risky = [p for p in plan.removes if is_protected_apt(p)]
        if risky:
            plan.blocked = ("Removing this would also remove " + ", ".join(risky[:5]) +
                            ", which Ubuntu needs. Spruce won't do that.")
        elif not plan.removes:
            plan.blocked = "apt could not plan this removal."
    else:
        plan.removes = [app.package]
    plan.leftovers = find_leftovers(app)
    return plan


def helper_action(app: App) -> str | None:
    """Admin-helper action for uninstalling the app, or None if no password is needed."""
    if app.source == "flatpak" and app.flatpak_user:
        return None
    return f"remove_{app.source}:{app.package}"


def uninstall_user_flatpak(app: App) -> tuple[bool, str]:
    p = subprocess.run(["flatpak", "uninstall", "--user", "-y", "--delete-data", app.package],
                       capture_output=True, text=True)
    if p.returncode == 0:
        return True, "Removed"
    lines = (p.stderr or p.stdout).strip().splitlines()
    return False, lines[-1] if lines else "flatpak uninstall failed"
