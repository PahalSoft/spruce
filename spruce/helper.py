#!/usr/bin/env python3
"""Spruce admin helper.

Started by the app through pkexec with a list of action ids, e.g.
    pkexec /usr/bin/python3 helper.py apt_cache journal

It only runs the fixed actions below: it never takes paths or commands from
the caller. It prints one JSON line per action:
    {"id": "apt_cache", "ok": true, "message": "..."}

This file is deliberately standalone (no imports from the spruce package), so
when packaged it can be installed root-owned in /usr/lib/spruce/.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

JOURNAL_KEEP = "200M"
LOG_PATTERN = re.compile(r"(\.gz|\.old|\.\d+(\.gz)?)$")   # keep in sync with engine.py
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"}


def run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, env=ENV, capture_output=True, text=True)
    if p.returncode != 0:
        lines = (p.stderr or p.stdout).strip().splitlines()
        raise RuntimeError(lines[-1] if lines else f"{cmd[0]} failed ({p.returncode})")
    return p.stdout


def apt_cache() -> str:
    run(["apt-get", "clean"])
    return "Package installers removed"


def journal() -> str:
    run(["journalctl", f"--vacuum-size={JOURNAL_KEEP}"])
    return "System logs trimmed to 200 MB"


def rotated_logs() -> str:
    n = 0
    for dirpath, _, files in os.walk("/var/log"):
        for f in files:
            p = os.path.join(dirpath, f)
            if LOG_PATTERN.search(f) and not os.path.islink(p):
                try:
                    os.unlink(p)
                    n += 1
                except OSError:
                    pass
    return f"Removed {n} old log files"


def crash_reports() -> str:
    n = 0
    for p in Path("/var/crash").iterdir():
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
        n += 1
    return f"Removed {n} crash reports"


def old_snaps() -> str:
    removed = 0
    for line in run(["snap", "list", "--all"]).splitlines()[1:]:
        c = line.split()
        if len(c) >= 4 and "disabled" in c[-1]:
            run(["snap", "remove", c[0], f"--revision={c[2]}"])
            removed += 1
    run(["snap", "set", "system", "refresh.retain=2"])
    return f"Removed {removed} old versions; Snap now keeps 2 versions"


def autoremove() -> str:
    out = run(["apt-get", "-y", "autoremove", "--purge"])
    m = re.search(r"(\d+) to remove", out)
    return f"Removed {m.group(1) if m else 'the'} unneeded packages"


# ---------------------------------------------------------------- updates (phase 2)

def apt_refresh() -> str:
    run(["apt-get", "update"])
    return "Package lists refreshed"


def apt_upgrade() -> str:
    out = run(["apt-get", "-y", "--with-new-pkgs",
               "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold", "upgrade"])
    m = re.search(r"(\d+) upgraded", out)
    return f"{m.group(1) if m else 'All'} packages updated"


def snap_refresh() -> str:
    run(["snap", "refresh"])
    return "Snap apps updated"


def flatpak_update() -> str:
    run(["flatpak", "update", "-y", "--system"])
    return "Flatpak apps updated"


# ---------------------------------------------------------------- uninstall (phase 2)
# These take a package name. The name is validated, and anything Ubuntu needs is
# refused here even if the app asked for it. Keep the lists in sync with apps.py.

VALID_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9+._-]{0,127}$")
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


def _protected(pkg: str) -> bool:
    return pkg in PROTECTED_APT or pkg.startswith(PROTECTED_PREFIXES)


def remove_apt(pkg: str) -> str:
    if _protected(pkg):
        raise RuntimeError(f"{pkg} is needed by Ubuntu; refusing to remove it")
    sim = run(["apt-get", "-s", "remove", "--purge", pkg])
    removes = re.findall(r"^(?:Purg|Remv) (\S+)", sim, re.M)
    risky = [p for p in removes if _protected(p)]
    if risky:
        raise RuntimeError("Removing it would also remove " + ", ".join(risky[:5]) + "; refusing")
    run(["apt-get", "-y", "remove", "--purge", pkg])
    return f"Removed {', '.join(removes) or pkg}"


def remove_snap(name: str) -> str:
    if name in PROTECTED_SNAPS:
        raise RuntimeError(f"{name} is needed by Ubuntu; refusing to remove it")
    run(["snap", "remove", "--purge", name])
    return f"Removed {name}"


def remove_flatpak(app_id: str) -> str:
    run(["flatpak", "uninstall", "--system", "-y", "--delete-data", app_id])
    return f"Removed {app_id}"


# ---------------------------------------------------------------- protection (phase 3)

def enable_firewall() -> str:
    ssh = subprocess.run(["systemctl", "is-active", "ssh", "ssh.socket"], env=ENV,
                         capture_output=True, text=True).stdout
    kept = ""
    if "active" in ssh.split():
        run(["ufw", "allow", "OpenSSH"])          # never lock out remote login
        kept = " Remote login (SSH) is still allowed."
    run(["ufw", "default", "deny", "incoming"])
    run(["ufw", "default", "allow", "outgoing"])
    run(["ufw", "--force", "enable"])
    return "Firewall turned on." + kept


AUTO_UPGRADES = 'APT::Periodic::Update-Package-Lists "1";\nAPT::Periodic::Unattended-Upgrade "1";\n'


def enable_auto_updates() -> str:
    if subprocess.run(["dpkg-query", "-W", "-f=${Status}", "unattended-upgrades"], env=ENV,
                      capture_output=True, text=True).stdout.strip() != "install ok installed":
        run(["apt-get", "-y", "install", "unattended-upgrades"])
    Path("/etc/apt/apt.conf.d/20auto-upgrades").write_text(AUTO_UPGRADES)
    return "Automatic security updates turned on"


def install_clamav() -> str:
    run(["apt-get", "-y", "install", "clamav", "clamav-freshclam"])
    return "ClamAV installed; virus definitions are downloading"


def update_virus_db() -> str:
    active = subprocess.run(["systemctl", "is-active", "clamav-freshclam"], env=ENV,
                            capture_output=True, text=True).stdout.strip() == "active"
    if active:
        run(["systemctl", "restart", "clamav-freshclam"])       # the service updates when it starts
    else:
        run(["freshclam"])
    return "Virus definitions updating"


def run_trim() -> str:
    out = run(["fstrim", "--all", "--verbose"])
    return out.strip().splitlines()[-1] if out.strip() else "TRIM finished"


# ---------------------------------------------------------------- boot services (phase 3)
# Only these services can be switched; keep in sync with performance.OPTIONAL_SERVICES.
OPTIONAL_SERVICES = {"NetworkManager-wait-online.service", "docker.service", "ModemManager.service",
                     "cups-browsed.service"}


def disable_service(name: str) -> str:
    if name not in OPTIONAL_SERVICES:
        raise RuntimeError(f"{name} is not on Spruce's list of optional services")
    run(["systemctl", "disable", name])
    return f"{name} won't start at boot"


def enable_service(name: str) -> str:
    if name not in OPTIONAL_SERVICES:
        raise RuntimeError(f"{name} is not on Spruce's list of optional services")
    run(["systemctl", "enable", name])
    return f"{name} starts at boot again"


ACTIONS = {f.__name__: f for f in (apt_cache, journal, rotated_logs, crash_reports, old_snaps, autoremove,
                                   apt_refresh, apt_upgrade, snap_refresh, flatpak_update,
                                   enable_firewall, enable_auto_updates, install_clamav, update_virus_db,
                                   run_trim)}
ARG_ACTIONS = {f.__name__: f for f in (remove_apt, remove_snap, remove_flatpak, disable_service,
                                       enable_service)}


def emit(aid: str, ok: bool, message: str) -> None:
    print(json.dumps({"id": aid, "ok": ok, "message": message}), flush=True)


def main() -> int:
    if os.geteuid() != 0:
        for aid in sys.argv[1:]:
            emit(aid, False, "The helper must run as root (through pkexec)")
        return 1
    for aid in sys.argv[1:]:
        name, _, arg = aid.partition(":")
        try:
            if arg:
                action = ARG_ACTIONS.get(name)
                if action is None or not VALID_NAME.match(arg):
                    emit(aid, False, "Unknown action or invalid name")
                    continue
                emit(aid, True, action(arg))
            else:
                action = ACTIONS.get(name)
                if action is None:
                    emit(aid, False, "Unknown action")
                    continue
                emit(aid, True, action())
        except Exception as e:  # noqa: BLE001 - report every failure to the app
            emit(aid, False, str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
