"""Tablet as a screen over USB: finding the tablet, keeping internet on Wi-Fi, what to connect to.
Uses a fake /sys tree and a stand-in for nmcli, so the real network is never touched."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from spruce import tablet


def fake_sys(root: Path, links: dict[str, tuple[str, bool]]) -> Path:
    """links: name -> (driver, on USB). Returns the fake /sys/class/net."""
    net = root / "class/net"
    net.mkdir(parents=True)
    for i, (name, (driver, usb)) in enumerate(links.items()):
        drv = root / "bus/drivers" / driver
        drv.mkdir(parents=True, exist_ok=True)
        dev = root / "devices/pci0000:00" / (f"usb1/1-{i}/1-{i}:1.0" if usb else f"0000:0{i}:00.0")
        dev.mkdir(parents=True)
        os.symlink(drv, dev / "driver")
        (net / name).mkdir()
        os.symlink(dev, net / name / "device")
    (net / "lo").mkdir()                     # no device link at all
    return net


class TestFinding(unittest.TestCase):
    def test_only_usb_tethering_links_count(self):
        with tempfile.TemporaryDirectory() as d:
            net = fake_sys(Path(d), {"enx0a1b2c3d4e5f": ("rndis_host", True),
                                     "enx112233445566": ("cdc_ncm", True),
                                     "wlp6s0": ("iwlwifi", False),
                                     "enp0s31f6": ("e1000e", False),
                                     "enx998877665544": ("r8152", True)})     # a USB Ethernet adapter
            found = {(l.iface, l.driver) for l in tablet.usb_links(net)}
        self.assertEqual(found, {("enx0a1b2c3d4e5f", "rndis_host"), ("enx112233445566", "cdc_ncm")})

    def test_address_from_ip_json(self):
        out = json.dumps([{"ifname": "enx0a", "addr_info": [
            {"family": "inet6", "local": "fe80::1"}, {"family": "inet", "local": "192.168.42.129"}]}])
        with mock.patch.object(tablet, "_run", return_value=subprocess.CompletedProcess([], 0, out, "")):
            self.assertEqual(tablet.ipv4("enx0a"), "192.168.42.129")
        with mock.patch.object(tablet, "_run", return_value=subprocess.CompletedProcess([], 1, "", "no such")):
            self.assertIsNone(tablet.ipv4("enx0a"))


class TestProfile(unittest.TestCase):
    def test_profile_keeps_the_link_local(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            listing = "1b2c3d4e-0000-0000-0000-000000000001:Home_Ext\n" if "show" in cmd else ""
            return subprocess.CompletedProcess(cmd, 0, listing, "")
        with mock.patch.object(tablet, "_run", run):
            tablet.add_profile()
        add = next(c for c in calls if "add" in c)
        args = dict(zip(add[3::2], add[4::2]))
        self.assertEqual(args["con-name"], tablet.PROFILE)
        self.assertEqual(args["match.driver"], "rndis_host cdc_ncm cdc_ether cdc_eem")
        for key in ("ipv4.never-default", "ipv6.never-default", "ipv4.ignore-auto-dns", "ipv6.ignore-auto-dns"):
            self.assertEqual(args[key], "yes", key)

    def test_not_added_twice_and_errors_reported(self):
        listing = subprocess.CompletedProcess(
            [], 0, f"1b2c3d4e-0000-0000-0000-000000000001:Home_Ext\n7eb9b531-1257-455b-bc2c-96fff6fa1f24:{tablet.PROFILE}\n", "")
        with mock.patch.object(tablet, "_run", return_value=listing) as run:
            tablet.add_profile()
            self.assertEqual(run.call_count, 1, "only the listing")

        def refuse(cmd, **kw):
            if "show" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 4, "", "Insufficient privileges")
        with mock.patch.object(tablet, "_run", refuse), self.assertRaises(RuntimeError):
            tablet.add_profile()


class TestRemoving(unittest.TestCase):
    def test_every_copy_is_removed_by_uuid(self):
        calls = []
        listing = ("aaaaaaaa-0000-0000-0000-000000000001:Home_Ext\n"
                   f"bbbbbbbb-0000-0000-0000-000000000002:{tablet.PROFILE}\n"
                   f"cccccccc-0000-0000-0000-000000000003:{tablet.PROFILE}\n")

        def run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, listing if "show" in cmd else "", "")
        with mock.patch.object(tablet, "_run", run):
            tablet.remove_profile()
        deleted = [c[-1] for c in calls if "delete" in c]
        self.assertEqual(deleted, ["bbbbbbbb-0000-0000-0000-000000000002", "cccccccc-0000-0000-0000-000000000003"])


class TestConnecting(unittest.TestCase):
    def test_address_shows_the_port_only_when_unusual(self):
        link = tablet.Link("enx0a", "rndis_host", "192.168.42.129")
        self.assertEqual(tablet.connect_address(link, 3389), "192.168.42.129")
        self.assertEqual(tablet.connect_address(link, 3390), "192.168.42.129:3390")

    def test_firewall(self):
        with tempfile.TemporaryDirectory() as d:
            conf = Path(d) / "ufw.conf"
            conf.write_text("# comment\nENABLED=no\n")
            self.assertFalse(tablet.firewall_on(conf))
            conf.write_text("ENABLED=yes\nLOGLEVEL=low\n")
            self.assertTrue(tablet.firewall_on(conf))
            self.assertFalse(tablet.firewall_on(Path(d) / "missing"))
        self.assertEqual(tablet.firewall_command(3389), "sudo ufw allow in on enx+ to any port 3389 proto tcp")

    def test_hidden_in_the_flatpak_edition(self):
        from spruce import edition
        with mock.patch.object(edition, "SANDBOXED", True):
            self.assertFalse(tablet.available())


if __name__ == "__main__":
    unittest.main()
