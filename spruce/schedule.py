"""Weekly background check: a systemd user timer runs `python3 -m spruce --background-scan`.

The background scan only measures (junk, updates, security, disk space) and
sends one notification when something is worth a look. It never deletes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import engine

HOME = Path.home()
UNIT_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "systemd/user"
SYSTEM_UNIT_DIR = Path("/usr/lib/systemd/user")        # where the .deb puts the units
SERVICE = "spruce-scan.service"
TIMER = "spruce-scan.timer"
# Where `python3 -m spruce` runs from in a source checkout.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
LAST_SCAN = engine.STATE_DIR / "last-scan.json"
WHEN = "Mon *-*-* 10:00:00"
NOTIFY_JUNK = 1_000_000_000          # mention junk from 1 GB
DISK_WARN = 0.85


def spruce_command() -> list[str]:
    """How to start Spruce: the installed `spruce` command, or this source checkout."""
    if engine.is_installed() and Path("/usr/bin/spruce").exists():
        return ["/usr/bin/spruce"]
    return [sys.executable, "-m", "spruce"]


def service_text(packaged: bool = False) -> str:
    """The service unit. `packaged` gives the version shipped in the .deb."""
    if packaged:
        where, cmd = "", "/usr/bin/spruce"
    else:
        where = f"WorkingDirectory={PROJECT_ROOT}\nEnvironment=PYTHONPATH={PROJECT_ROOT}\n"
        cmd = f"{sys.executable} -m spruce"
    return (
        "[Unit]\n"
        "Description=Spruce weekly check (measures only, never deletes)\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"{where}"
        f"ExecStart={cmd} --background-scan\n"
        "Nice=10\n"
        "IOSchedulingClass=idle\n"
    )


def packaged_units() -> bool:
    return engine.is_installed() and (SYSTEM_UNIT_DIR / TIMER).exists()


def timer_text() -> str:
    return (
        "[Unit]\n"
        "Description=Run the Spruce check every week\n\n"
        "[Timer]\n"
        f"OnCalendar={WHEN}\n"
        "Persistent=true\n"
        "RandomizedDelaySec=30min\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def _systemctl(*args) -> tuple[int, str]:
    p = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def is_enabled() -> bool:
    return _systemctl("is-enabled", TIMER)[1] == "enabled"


def next_run() -> str:
    code, out = _systemctl("show", TIMER, "-p", "NextElapseUSecRealtime", "--value")
    return out if code == 0 and out and out != "n/a" else ""


def enable() -> None:
    if not packaged_units():                 # source checkout: write our own user units
        UNIT_DIR.mkdir(parents=True, exist_ok=True)
        (UNIT_DIR / SERVICE).write_text(service_text())
        (UNIT_DIR / TIMER).write_text(timer_text())
    _systemctl("daemon-reload")
    code, out = _systemctl("enable", "--now", TIMER)
    if code != 0:
        raise RuntimeError(out or "systemctl could not enable the timer")


def disable() -> None:
    _systemctl("disable", "--now", TIMER)
    for name in (SERVICE, TIMER):
        (UNIT_DIR / name).unlink(missing_ok=True)
    _systemctl("daemon-reload")


# ------------------------------------------------------------------ the check itself

def summarize(junk: int, recommended: int, updates_count: int, security_warnings: list[str],
              disk_used: float) -> tuple[str, list[str]]:
    """Title and body lines for the notification; empty title means nothing worth saying."""
    lines = []
    if disk_used >= DISK_WARN:
        lines.append(f"Your Ubuntu drive is {disk_used:.0%} full.")
    if recommended >= NOTIFY_JUNK or junk >= 3 * NOTIFY_JUNK:
        lines.append(f"{engine.format_size(junk)} of junk can be cleaned.")
    if security_warnings:
        lines.append(f"{len(security_warnings)} security issue{'s' if len(security_warnings) > 1 else ''}: "
                     + ", ".join(security_warnings[:3]) + ".")
    if updates_count:
        lines.append(f"{updates_count} updates are available.")
    if not lines:
        return "", []
    return "Spruce weekly check", lines


def background_scan(notify: bool = True) -> dict:
    from . import protection, updates
    rules = engine.load_rules()
    results = engine.scan(rules)
    junk = sum(r.size for r in results if r.cleanable)
    recommended = sum(r.size for r in results if r.cleanable and r.rule.recommended)
    try:
        n_updates = len(updates.check().updates)
    except Exception:  # noqa: BLE001 - a failed check shouldn't stop the summary
        n_updates = 0
    warns = [c.title for c in protection.run_checks() if c.status == protection.WARN]
    total, used, _free = engine.disk_usage("/")
    summary = {"time": time.time(), "junk": junk, "recommended": recommended, "updates": n_updates,
               "security": warns, "disk_used": used / total}
    try:
        LAST_SCAN.parent.mkdir(parents=True, exist_ok=True)
        LAST_SCAN.write_text(json.dumps(summary))
    except OSError:
        pass
    title, lines = summarize(junk, recommended, n_updates, warns, used / total)
    if notify and title:
        send_notification(title, "\n".join(lines))
    return summary


def last_scan() -> dict | None:
    try:
        return json.loads(LAST_SCAN.read_text())
    except (OSError, ValueError):
        return None


def send_notification(title: str, body: str, wait_hours: float = 8) -> None:
    """Show a notification with an 'Open Spruce' button; open Spruce if it's clicked."""
    if not shutil.which("notify-send"):
        return
    try:
        p = subprocess.run(["notify-send", "--app-name=Spruce", "--icon=edit-clear-all",
                            "--action=open=Open Spruce", "--wait", title, body],
                           capture_output=True, text=True, timeout=wait_hours * 3600)
    except subprocess.TimeoutExpired:
        return
    if p.stdout.strip() == "open":
        subprocess.Popen([*spruce_command(), "--smart-scan"], cwd=PROJECT_ROOT, start_new_session=True)
