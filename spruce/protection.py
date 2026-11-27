"""Protection engine: security checks, ClamAV virus scan and quarantine.

No GTK here. Checks only read settings; fixes either change your own settings
(gsettings) or go through the admin helper by action name.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import updates

HOME = Path.home()
QUARANTINE = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share") / "spruce/quarantine"
CLAMAV_DB = Path("/var/lib/clamav")
QUICK_FOLDERS = ["Downloads", "Desktop", "Documents"]
# Folders the virus scan skips: code dependencies and caches, not things you downloaded.
SCAN_EXCLUDE = ["node_modules", ".git", ".cache", ".gradle", ".dart_tool", ".pub-cache", ".npm",
                ".local/share/Trash", ".local/share/spruce/quarantine", "snap"]


# ------------------------------------------------------------------ security checks

OK, WARN, INFO = "ok", "warn", "info"


@dataclass
class Check:
    id: str
    title: str
    status: str               # ok / warn / info
    detail: str
    fix_label: str = ""       # button text when Spruce can fix it
    fix_action: str = ""      # helper action, "gsettings:<what>", or "page:<name>"


def _run(cmd, timeout=30) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env={**os.environ, "LANG": "C"})
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def check_firewall() -> Check:
    enabled = re.search(r"(?m)^ENABLED=yes", _read("/etc/ufw/ufw.conf")) is not None
    if not shutil.which("ufw"):
        return Check("firewall", "Firewall", WARN, "The firewall (ufw) is not installed.")
    if enabled:
        return Check("firewall", "Firewall", OK, "On: other computers can't connect in unless you allow it.")
    ssh = ssh_running()
    return Check("firewall", "Firewall", WARN,
                 "Off: any program listening on the network can be reached by other computers."
                 + (" Remote login (SSH) will stay allowed." if ssh else ""),
                 "Turn on", "enable_firewall")


def check_auto_updates() -> Check:
    conf = _read("/etc/apt/apt.conf.d/20auto-upgrades")
    on = re.search(r'Unattended-Upgrade\s+"1"', conf) and re.search(r'Update-Package-Lists\s+"1"', conf)
    if on:
        return Check("auto_updates", "Automatic security updates", OK, "On: security fixes install by themselves.")
    return Check("auto_updates", "Automatic security updates", WARN,
                 "Off: security fixes only install when you update by hand.", "Turn on", "enable_auto_updates")


def check_security_updates(report: updates.UpdateReport | None = None) -> Check:
    code, out = _run(["apt", "list", "--upgradable"])
    sec = [line.split("/")[0] for line in out.splitlines() if "-security" in line]
    if not sec:
        return Check("security_updates", "Security updates", OK, "No security updates waiting.")
    return Check("security_updates", "Security updates", WARN,
                 f"{len(sec)} security updates are waiting: " + ", ".join(sec[:6]) + (" …" if len(sec) > 6 else ""),
                 "Open Updates", "page:updates")


def check_restart() -> Check:
    if Path("/run/reboot-required").exists() or Path("/var/run/reboot-required").exists():
        pkgs = _read("/run/reboot-required.pkgs").split()
        return Check("restart", "Restart", WARN, "Restart your computer to finish installing updates"
                     + (f" ({', '.join(sorted(set(pkgs))[:4])})." if pkgs else "."))
    return Check("restart", "Restart", OK, "No restart needed.")


def parse_gvariant_uint(text: str) -> int:
    """'uint32 300' or '300' -> 300 (the number at the end, not the type's 32)."""
    m = re.search(r"(\d+)\s*$", text.strip())
    return int(m.group(1)) if m else 0


def _gsettings(schema: str, key: str) -> str:
    return _run(["gsettings", "get", schema, key])[1].strip()


def check_screen_lock() -> Check:
    lock = _gsettings("org.gnome.desktop.screensaver", "lock-enabled") == "true"
    delay = parse_gvariant_uint(_gsettings("org.gnome.desktop.session", "idle-delay"))
    if lock and 0 < delay <= 900:
        mins = max(1, delay // 60)
        return Check("screen_lock", "Screen lock", OK,
                     f"Locks after {mins} minute{'s' if mins > 1 else ''} of inactivity.")
    why = "Screen lock is off." if not lock else "The screen never goes blank, so it never locks."
    return Check("screen_lock", "Screen lock", WARN, why + " Anyone at your desk could use your account.",
                 "Lock after 5 minutes", "gsettings:screen_lock")


def check_autologin() -> Check:
    conf = _read("/etc/gdm3/custom.conf")
    if re.search(r"(?mi)^\s*AutomaticLoginEnable\s*=\s*true", conf):
        return Check("autologin", "Automatic login", WARN,
                     "On: the computer opens your account without a password at startup. "
                     "Turn it off in Settings → System → Users.")
    return Check("autologin", "Automatic login", OK, "Off: a password is needed to log in.")


def ssh_running() -> bool:
    return _run(["systemctl", "is-active", "ssh"])[1].strip() == "active" or \
        _run(["systemctl", "is-active", "ssh.socket"])[1].strip() == "active"


def ssh_password_login() -> bool:
    """True unless sshd config explicitly turns password login off (the default is on)."""
    text = _read("/etc/ssh/sshd_config")
    d = Path("/etc/ssh/sshd_config.d")
    if d.is_dir():
        text = "".join(_read(str(p)) for p in sorted(d.glob("*.conf"))) + text   # first match wins in sshd
    m = re.search(r"(?mi)^\s*PasswordAuthentication\s+(\w+)", text)
    return not (m and m.group(1).lower() == "no")


def check_ssh() -> Check:
    if not ssh_running():
        return Check("ssh", "Remote login (SSH)", OK, "Off: nobody can log in to this computer over the network.")
    if ssh_password_login():
        return Check("ssh", "Remote login (SSH)", WARN,
                     "On, and accepts passwords. If you don't use it, remove it with "
                     "'sudo apt remove openssh-server'; if you do, switch to SSH keys and set "
                     "'PasswordAuthentication no'.")
    return Check("ssh", "Remote login (SSH)", OK, "On, with key-only login.")


def check_encryption() -> Check:
    code, out = _run(["lsblk", "-no", "TYPE,MOUNTPOINTS", "-s", _root_device()])
    if "crypt" in out:
        return Check("encryption", "Disk encryption", OK, "Your system drive is encrypted.")
    return Check("encryption", "Disk encryption", INFO,
                 "Your system drive isn't encrypted, so someone with the computer could read it. "
                 "Encryption can only be turned on by reinstalling Ubuntu.")


def _root_device() -> str:
    code, out = _run(["findmnt", "-no", "SOURCE", "/"])
    return out.strip() or "/"


def check_secure_boot() -> Check:
    code, out = _run(["mokutil", "--sb-state"])
    if "enabled" in out.lower() and "disabled" not in out.lower():
        return Check("secure_boot", "Secure Boot", OK, "On: only signed software can start the computer.")
    if not out:
        return Check("secure_boot", "Secure Boot", INFO, "Couldn't check Secure Boot.")
    return Check("secure_boot", "Secure Boot", INFO,
                 "Off. It protects against malware that loads before Ubuntu. It's turned on in your "
                 "computer's firmware (BIOS) settings; NVIDIA drivers then need to be signed.")


def check_livepatch() -> Check:
    code, out = _run(["pro", "status", "--format", "json"], timeout=30)
    try:
        data = json.loads(out)
    except ValueError:
        return Check("livepatch", "Livepatch", INFO, "Couldn't check Ubuntu Pro status.")
    svc = next((s for s in data.get("services", []) if s.get("name") == "livepatch"), {})
    if svc.get("status") == "enabled":
        return Check("livepatch", "Livepatch", OK, "On: kernel security fixes apply without a restart.")
    return Check("livepatch", "Livepatch", INFO,
                 "Off. With a free Ubuntu Pro account, kernel fixes apply without restarting. "
                 "Turn it on in Software & Updates → Ubuntu Pro.")


def check_virus_scanner() -> Check:
    if not clamav_installed():
        return Check("antivirus", "Virus scanner", INFO, "ClamAV isn't installed. Install it from Virus Scan.",
                     "Open Virus Scan", "page:virus")
    age = definitions_age()
    if age is None or age > 7 * 86400:
        return Check("antivirus", "Virus scanner", WARN, "Virus definitions are out of date.",
                     "Update definitions", "update_virus_db")
    return Check("antivirus", "Virus scanner", OK, "ClamAV is installed and its definitions are current.")


ALL_CHECKS = [check_firewall, check_auto_updates, check_security_updates, check_restart, check_screen_lock,
              check_autologin, check_ssh, check_livepatch, check_virus_scanner, check_encryption,
              check_secure_boot]


def run_checks() -> list[Check]:
    out = []
    for fn in ALL_CHECKS:
        try:
            out.append(fn())
        except Exception as e:  # noqa: BLE001 - one broken check shouldn't hide the rest
            out.append(Check(fn.__name__, fn.__name__.replace("check_", "").title(), INFO, f"Check failed: {e}"))
    order = {WARN: 0, INFO: 1, OK: 2}
    return sorted(out, key=lambda c: order[c.status])


def apply_user_fix(fix: str) -> str:
    """Fixes that change only your own settings (no password)."""
    if fix == "gsettings:screen_lock":
        subprocess.run(["gsettings", "set", "org.gnome.desktop.screensaver", "lock-enabled", "true"], check=True)
        subprocess.run(["gsettings", "set", "org.gnome.desktop.session", "idle-delay", "uint32 300"], check=True)
        subprocess.run(["gsettings", "set", "org.gnome.desktop.screensaver", "lock-delay", "uint32 0"], check=True)
        return "Screen now locks after 5 minutes"
    raise ValueError(fix)


# ------------------------------------------------------------------ virus scan

def clamav_installed() -> bool:
    return shutil.which("clamscan") is not None


def definitions_age() -> float | None:
    newest = 0.0
    for name in ("daily.cld", "daily.cvd", "main.cvd", "main.cld"):
        try:
            newest = max(newest, (CLAMAV_DB / name).stat().st_mtime)
        except OSError:
            pass
    return time.time() - newest if newest else None


@dataclass
class Infection:
    path: str
    threat: str


@dataclass
class ScanResult:
    scanned: int = 0
    infected: list[Infection] = field(default_factory=list)
    errors: int = 0
    cancelled: bool = False


def scan_command(folders: list[str]) -> list[str]:
    cmd = ["clamscan", "--recursive", "--stdout", "--no-summary", "--max-filesize=200M", "--max-scansize=400M"]
    for ex in SCAN_EXCLUDE:
        name = re.escape(ex.split("/")[-1])
        cmd.append(f"--exclude-dir=/{name}$" if "/" not in ex else f"--exclude-dir={re.escape(str(HOME / ex))}")
    return cmd + folders


def parse_scan_line(line: str, result: ScanResult) -> None:
    line = line.rstrip("\n")
    if line.endswith(": OK"):
        result.scanned += 1
    elif line.endswith(" FOUND"):
        path, _, rest = line.rpartition(": ")
        result.infected.append(Infection(path, rest[: -len(" FOUND")]))
        result.scanned += 1
    elif line.endswith(" ERROR") or "Access denied" in line:
        result.errors += 1


def run_scan(folders: list[str], progress=None, cancelled=None) -> ScanResult:
    """Scan folders with clamscan, reporting (files scanned, current file) as it goes."""
    result = ScanResult()
    proc = subprocess.Popen(scan_command([f for f in folders if os.path.exists(f)]),
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace")
    last = 0.0
    for line in proc.stdout:
        parse_scan_line(line, result)
        if progress and time.monotonic() - last > 0.25:
            last = time.monotonic()
            progress(result.scanned, line.rsplit(":", 1)[0])
        if cancelled and cancelled():
            proc.terminate()
            result.cancelled = True
            break
    proc.wait()
    return result


def quick_folders() -> list[str]:
    return [str(HOME / f) for f in QUICK_FOLDERS if (HOME / f).exists()]


# ------------------------------------------------------------------ quarantine

def _index_path() -> Path:
    return QUARANTINE / "index.json"


def _load_index() -> list[dict]:
    try:
        return json.loads(_index_path().read_text())
    except (OSError, ValueError):
        return []


def _save_index(items: list[dict]) -> None:
    QUARANTINE.mkdir(parents=True, exist_ok=True)
    os.chmod(QUARANTINE, 0o700)
    _index_path().write_text(json.dumps(items, indent=1))


def quarantine(path: str, threat: str) -> None:
    """Move a file into the quarantine folder and make it unreadable and unrunnable."""
    src = Path(path)
    real = Path(os.path.realpath(src))
    if HOME not in real.parents:
        raise PermissionError(f"{path} is outside your home folder")
    QUARANTINE.mkdir(parents=True, exist_ok=True)
    os.chmod(QUARANTINE, 0o700)
    dest = QUARANTINE / f"{int(time.time() * 1000)}-{src.name}.quarantined"
    shutil.move(str(src), dest)
    os.chmod(dest, 0o000)
    items = _load_index()
    items.append({"file": dest.name, "original": str(src), "threat": threat, "time": time.time()})
    _save_index(items)


def quarantined() -> list[dict]:
    return [i for i in _load_index() if (QUARANTINE / i["file"]).exists()]


def restore(item: dict) -> None:
    src = QUARANTINE / item["file"]
    dest = Path(item["original"])
    if dest.exists():
        raise FileExistsError(f"{dest} already exists")
    os.chmod(src, 0o600)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), dest)
    _save_index([i for i in _load_index() if i["file"] != item["file"]])


def delete_quarantined(item: dict) -> None:
    src = QUARANTINE / item["file"]
    os.chmod(src, 0o600)
    src.unlink(missing_ok=True)
    _save_index([i for i in _load_index() if i["file"] != item["file"]])
