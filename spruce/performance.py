"""Performance engine: running apps, startup apps, boot time and maintenance.

No GTK here. Process data comes straight from /proc.
"""
from __future__ import annotations

import configparser
import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

HOME = Path.home()
CLK_TCK = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
MY_UID = os.getuid()
USER_AUTOSTART = HOME / ".config/autostart"
SYSTEM_AUTOSTART = Path("/etc/xdg/autostart")

# Desktop session processes that must never be offered for quitting.
SESSION_PROCESSES = {
    "gnome-shell", "Xwayland", "systemd", "dbus-daemon", "dbus-broker", "pipewire", "pipewire-pulse",
    "wireplumber", "gnome-session-binary", "gnome-session-service", "gnome-session-ctl", "gdm-wayland-session",
    "gdm-x-session", "Xorg", "ibus-daemon", "at-spi-bus-launcher", "at-spi2-registryd", "gvfsd",
    "xdg-desktop-portal", "xdg-desktop-portal-gnome", "xdg-desktop-portal-gtk", "xdg-document-portal",
    "xdg-permission-store", "gnome-keyring-daemon", "evolution-data-server", "evolution-source-registry",
    "goa-daemon", "localsearch-3", "tracker-miner-fs-3", "mutter-x11-frames", "snapd-desktop-integration",
    "gjs", "dconf-service", "polkit-gnome-authentication-agent-1", "sd_espeak-ng", "speech-dispatcher",
}
SESSION_PREFIXES = ("gsd-", "gvfs", "ibus-", "evolution-", "xdg-", "gnome-shell", "at-spi")

# Autostart entries that are part of the desktop: shown read-only.
SYSTEM_AUTOSTART_IDS = {
    "at-spi-dbus-bus", "gnome-keyring-pkcs11", "gnome-keyring-secrets", "gnome-keyring-ssh", "im-launch",
    "localsearch-3", "orca-autostart", "pulseaudio", "snap-userd-autostart", "spice-vdagent",
    "user-dirs-update-gtk", "xdg-user-dirs", "geoclue-demo-agent", "update-notifier",
    "ubuntu-advantage-notification", "ubuntu-report-on-upgrade",
}
SYSTEM_AUTOSTART_PREFIXES = ("org.gnome.SettingsDaemon", "gnome-", "org.gnome.Shell", "tracker-")

# Boot services Spruce can switch off, with why it's safe. Keep in sync with helper.py.
OPTIONAL_SERVICES = {
    "NetworkManager-wait-online.service":
        "Makes startup wait until the network is fully up. Desktops rarely need this.",
    "docker.service":
        "Starts Docker at boot. Docker still starts automatically the first time you use it.",
    "ModemManager.service":
        "Manages mobile-broadband (SIM) modems. Not needed without one.",
    "cups-browsed.service":
        "Looks for network printers at startup. Printers you've added keep working.",
}


# ------------------------------------------------------------------ running apps

@dataclass
class AppUsage:
    name: str
    pids: list[int] = field(default_factory=list)
    cpu: float = 0.0          # percent of one CPU core (like top)
    memory: int = 0           # bytes (resident)
    own: bool = True          # all processes belong to you
    session: bool = False     # part of the desktop, never quit


def _read_proc(pid: str):
    try:
        with open(f"/proc/{pid}/stat") as f:
            stat = f.read()
        rest = stat[stat.rindex(")") + 2:].split()
        ticks = int(rest[11]) + int(rest[12])                      # utime + stime
        rss = int(rest[21]) * PAGE
        uid = os.stat(f"/proc/{pid}").st_uid
        comm = stat[stat.index("(") + 1: stat.rindex(")")]
        try:
            exe = os.path.basename(os.readlink(f"/proc/{pid}/exe"))
        except OSError:
            exe = ""
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            argv0 = f.read().split(b"\0", 1)[0].decode(errors="replace")
        return ticks, rss, uid, comm, exe, os.path.basename(argv0)
    except (OSError, ValueError, IndexError):
        return None


def app_name(comm: str, exe: str, argv0: str) -> str:
    """Group key: the program, not the process (Chrome's many processes are one app)."""
    for name in (exe, argv0, comm):
        name = re.sub(r"\.(bin|real|AppImage)$", "", name or "")
        if name and name not in ("python3", "python", "node", "java", "bash", "sh", "electron"):
            return name
    # interpreters: use the script/jar name when that's all we have
    return argv0 or comm


def is_session(name: str) -> bool:
    return name in SESSION_PROCESSES or name.startswith(SESSION_PREFIXES)


def sample_apps(interval: float = 1.0) -> list[AppUsage]:
    """CPU and memory per app, measured over `interval` seconds."""
    def snapshot():
        return {pid: info for pid in os.listdir("/proc") if pid.isdigit() and (info := _read_proc(pid))}
    first = snapshot()
    t0 = time.monotonic()
    time.sleep(interval)
    second = snapshot()
    elapsed = time.monotonic() - t0
    apps: dict[str, AppUsage] = {}
    for pid, (ticks, rss, uid, comm, exe, argv0) in second.items():
        name = app_name(comm, exe, argv0)
        a = apps.setdefault(name, AppUsage(name))
        a.pids.append(int(pid))
        a.memory += rss
        if pid in first:
            a.cpu += max(0, ticks - first[pid][0]) / CLK_TCK / elapsed * 100
        a.own = a.own and uid == MY_UID
        a.session = a.session or is_session(name) or is_session(comm)
    me = os.getpid()
    for a in apps.values():
        if me in a.pids:
            a.session = True            # never offer to quit Spruce itself
    return sorted((a for a in apps.values() if a.memory > 0), key=lambda a: a.memory, reverse=True)


def can_quit(app: AppUsage) -> bool:
    return app.own and not app.session


def quit_app(app: AppUsage, force: bool = False) -> int:
    """Ask (or force) all of an app's processes to stop. Returns how many were signalled."""
    if not can_quit(app):
        raise PermissionError(f"{app.name} can't be quit from Spruce")
    sig = signal.SIGKILL if force else signal.SIGTERM
    n = 0
    for pid in app.pids:
        try:
            if os.stat(f"/proc/{pid}").st_uid == MY_UID:
                os.kill(pid, sig)
                n += 1
        except OSError:
            pass
    return n


@dataclass
class MemoryInfo:
    total: int
    available: int
    swap_total: int
    swap_free: int

    @property
    def used(self) -> int:
        return self.total - self.available

    @property
    def swap_used(self) -> int:
        return self.swap_total - self.swap_free


def memory_info() -> MemoryInfo:
    vals = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            vals[k] = int(v.split()[0]) * 1024
    return MemoryInfo(vals["MemTotal"], vals["MemAvailable"], vals.get("SwapTotal", 0), vals.get("SwapFree", 0))


def cpu_load() -> tuple[float, int]:
    return os.getloadavg()[0], os.cpu_count() or 1


# ------------------------------------------------------------------ startup apps

@dataclass
class StartupApp:
    id: str
    name: str
    comment: str
    enabled: bool
    system: bool              # part of the desktop: shown, not toggled
    source: Path              # the file that defines it
    icon: str = ""


def _read_desktop(path: Path) -> configparser.SectionProxy | None:
    cp = configparser.ConfigParser(interpolation=None, strict=False)
    cp.optionxform = str
    try:
        cp.read(path, encoding="utf-8")
        return cp["Desktop Entry"]
    except (configparser.Error, KeyError, OSError, UnicodeDecodeError):
        return None


def _shows_in_gnome(e) -> bool:
    only = e.get("OnlyShowIn", "")
    not_in = e.get("NotShowIn", "")
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "ubuntu:GNOME").split(":")
    if only and not any(d in only.split(";") for d in desktops):
        return False
    return not any(d in not_in.split(";") for d in desktops if d)


def _is_enabled(e) -> bool:
    return (e.get("Hidden", "false").lower() != "true"
            and e.get("X-GNOME-Autostart-enabled", "true").lower() != "false")


def is_system_autostart(sid: str) -> bool:
    return sid in SYSTEM_AUTOSTART_IDS or sid.startswith(SYSTEM_AUTOSTART_PREFIXES)


def list_startup(user_dir: Path = None, system_dir: Path = None) -> list[StartupApp]:
    user_dir = user_dir or USER_AUTOSTART
    system_dir = system_dir or SYSTEM_AUTOSTART
    entries: dict[str, tuple[Path, object]] = {}
    for d in (system_dir, user_dir):           # user files override system ones with the same name
        for p in sorted(d.glob("*.desktop")) if d.is_dir() else []:
            e = _read_desktop(p)
            if e is not None:
                entries[p.stem] = (p, e)
    out = []
    for sid, (path, e) in entries.items():
        if not _shows_in_gnome(e):
            continue
        out.append(StartupApp(sid, e.get("Name", sid), e.get("Comment", ""), _is_enabled(e),
                              is_system_autostart(sid), path, e.get("Icon", "")))
    out.sort(key=lambda s: (s.system, s.name.lower()))
    return out


def set_startup_enabled(app: StartupApp, enabled: bool, user_dir: Path = None) -> None:
    """Turn a startup app on/off for you only, by writing ~/.config/autostart/<id>.desktop."""
    if app.system:
        raise PermissionError(f"{app.name} is part of the desktop")
    user_dir = user_dir or USER_AUTOSTART
    user_dir.mkdir(parents=True, exist_ok=True)
    target = user_dir / f"{app.id}.desktop"
    text = app.source.read_text(encoding="utf-8")
    text = re.sub(r"(?m)^(X-GNOME-Autostart-enabled|Hidden)=.*\n?", "", text)
    if not enabled:
        text = re.sub(r"(?m)^\[Desktop Entry\][ \t]*$", "[Desktop Entry]\nX-GNOME-Autostart-enabled=false",
                      text, count=1)
    target.write_text(text, encoding="utf-8")


# ------------------------------------------------------------------ boot

@dataclass
class BootReport:
    total: float = 0.0
    parts: dict[str, float] = field(default_factory=dict)        # firmware, loader, kernel, initrd, userspace
    slowest: list[tuple[str, float]] = field(default_factory=list)
    optional: dict[str, bool] = field(default_factory=dict)       # optional service -> enabled at boot


def _run(cmd, timeout=30) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, "LANG": "C", "SYSTEMD_PAGER": ""}).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _seconds(text: str) -> float:
    total = 0.0
    for num, unit in re.findall(r"([\d.]+)(min|ms|s)", text):
        total += float(num) * {"min": 60, "s": 1, "ms": 0.001}[unit]
    return total


def parse_analyze(text: str) -> tuple[float, dict[str, float]]:
    parts = {name: _seconds(val) for val, name in re.findall(r"([\d.]+(?:min|ms|s)(?: [\d.]+(?:ms|s))?) \((\w+)\)", text)}
    m = re.search(r"= ([\d.]+(?:min|ms|s)(?: [\d.]+(?:ms|s))?)", text)
    return (_seconds(m.group(1)) if m else sum(parts.values())), parts


def parse_blame(text: str, limit: int = 10) -> list[tuple[str, float]]:
    out = []
    for line in text.splitlines():
        m = re.match(r"\s*((?:[\d.]+(?:min|ms|s)\s*)+)\s+(\S+)$", line)
        if m and m.group(2).endswith(".service"):
            out.append((m.group(2), _seconds(m.group(1))))
    return out[:limit]


def boot_report() -> BootReport:
    r = BootReport()
    r.total, r.parts = parse_analyze(_run(["systemd-analyze"]))
    r.slowest = parse_blame(_run(["systemd-analyze", "blame"]))
    for svc in OPTIONAL_SERVICES:
        state = _run(["systemctl", "is-enabled", svc]).strip()
        if state in ("enabled", "disabled", "masked", "static", "enabled-runtime"):
            r.optional[svc] = state.startswith("enabled")
    return r


def trim_status() -> tuple[bool, str]:
    enabled = _run(["systemctl", "is-enabled", "fstrim.timer"]).strip() == "enabled"
    last = _run(["systemctl", "show", "fstrim.timer", "-p", "LastTriggerUSec", "--value"]).strip()
    return enabled, last
