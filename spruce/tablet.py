"""Use an Android tablet as a screen, over a USB cable.

With USB tethering on, the tablet shows up as a wired network link. A Remote Desktop
(RDP) app on the tablet then connects to this computer over the cable, which is much
faster and steadier than Wi-Fi.

One catch: Ubuntu would happily send its internet traffic through the tablet. Spruce
adds a NetworkManager profile that matches any USB-tethered device by its driver (Android
picks a new random hardware address every time, so a per-device profile wouldn't stick)
and keeps that link local: no default route, no DNS. Your internet stays on Wi-Fi.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

PROFILE = "Spruce tablet over USB"
DRIVERS = ("rndis_host", "cdc_ncm", "cdc_ether", "cdc_eem")      # Android USB tethering
SYS_NET = Path("/sys/class/net")
UFW_CONF = Path("/etc/ufw/ufw.conf")


@dataclass
class Link:
    iface: str
    driver: str
    address: str | None = None          # this computer's IPv4 address on the link


def _run(cmd, **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=15, **kw)


# ------------------------------------------------------------ finding the tablet

def usb_links(sys_net: Path = SYS_NET) -> list[Link]:
    """Network links that are a phone or tablet tethered over USB."""
    out = []
    try:
        entries = sorted(sys_net.iterdir())
    except OSError:
        return out
    for dev in entries:
        try:
            device = (dev / "device").resolve()
            driver = (dev / "device/driver").resolve().name
        except OSError:
            continue
        if driver in DRIVERS and "/usb" in str(device):
            out.append(Link(dev.name, driver))
    return out


def ipv4(iface: str) -> str | None:
    try:
        p = _run(["ip", "-4", "-j", "addr", "show", "dev", iface])
        for entry in json.loads(p.stdout or "[]"):
            for a in entry.get("addr_info", []):
                if a.get("family") == "inet":
                    return a.get("local")
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def tablet() -> Link | None:
    """The connected tablet, with this computer's address on the link once it has one."""
    links = usb_links()
    if not links:
        return None
    link = links[0]
    link.address = ipv4(link.iface)
    return link


# ------------------------------------------------------------ keeping internet on Wi-Fi

def profile_uuids() -> list[str]:
    """Our profile's UUIDs (normally one). Listed by UUID first: in nmcli's terse output a
    name with a colon would be escaped, and a UUID never needs it."""
    try:
        p = _run(["nmcli", "-t", "--escape", "no", "-f", "UUID,NAME", "connection", "show"])
    except (OSError, subprocess.SubprocessError):
        return []
    return [line[:36] for line in p.stdout.splitlines() if line[37:] == PROFILE]


def profile_exists() -> bool:
    return bool(profile_uuids())


def add_profile() -> None:
    """Add the local-only profile for USB-tethered devices (no password for admin users)."""
    if profile_exists():
        return
    p = _run(["nmcli", "connection", "add", "type", "ethernet", "con-name", PROFILE,
              "match.driver", " ".join(DRIVERS),
              "connection.autoconnect", "yes", "connection.autoconnect-priority", "50",
              "ipv4.method", "auto", "ipv4.never-default", "yes", "ipv4.ignore-auto-dns", "yes",
              "ipv6.method", "auto", "ipv6.never-default", "yes", "ipv6.ignore-auto-dns", "yes"])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip() or "NetworkManager refused the change")


def remove_profile() -> None:
    for uuid in profile_uuids():
        p = _run(["nmcli", "connection", "delete", "uuid", uuid])
        if p.returncode != 0:
            raise RuntimeError(p.stderr.strip() or "NetworkManager refused the change")


def use_profile_now(iface: str) -> None:
    """Switch a tablet that's already plugged in over to the local-only profile."""
    uuids = profile_uuids()
    if uuids:
        _run(["nmcli", "connection", "up", "uuid", uuids[0], "ifname", iface])


# ------------------------------------------------------------ what the tablet connects to

def rdp_port() -> int:
    from . import sharing
    s = sharing._settings()
    try:
        return int(s.get_value("port").unpack()) if s else 3389       # stored as a 16-bit number
    except Exception:  # noqa: BLE001
        return 3389


def connect_address(link: Link, port: int) -> str:
    return link.address if port == 3389 else f"{link.address}:{port}"


def firewall_on(conf: Path = UFW_CONF) -> bool:
    """ufw is switched on: it would block the tablet's Remote Desktop connection."""
    try:
        return any(line.strip().upper() == "ENABLED=YES" for line in conf.read_text().splitlines())
    except OSError:
        return False


def firewall_command(port: int) -> str:
    return f"sudo ufw allow in on enx+ to any port {port} proto tcp"


def available() -> bool:
    from . import edition, sharing
    return not edition.SANDBOXED and sharing._settings() is not None and _has_nmcli()


def _has_nmcli() -> bool:
    return any((Path(d) / "nmcli").exists() for d in os.environ.get("PATH", "/usr/bin").split(":"))
