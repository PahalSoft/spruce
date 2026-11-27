"""Spruce Pro licences: checked offline, with nothing sent anywhere.

A licence is a short block of text the shop emails to the buyer:

    -----BEGIN SPRUCE LICENCE-----
    <base64url(JSON details)>.<base64url(Ed25519 signature of those details)>
    -----END SPRUCE LICENCE-----

PahalSoft signs the details with a private key that never leaves PahalSoft.
Spruce checks the signature with the matching public key below. There is no
activation server and no "phone home": a licence works offline, forever, for
every Spruce release made before its `updates_until` date.

A 14-day trial is recorded locally. It is easy to reset, and that is fine.
"""
from __future__ import annotations

import base64
import binascii
import datetime as dt
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

from . import __release_date__

# The public half of PahalSoft's licence-signing key. Safe to publish.
PUBLIC_KEY_B64 = "6eGF/k0H7awpPz4v67XoYle+JArm7mCx6eyAxBRTTj0="

PRODUCT = "spruce-pro"
FORMAT_VERSION = 1
TRIAL_DAYS = 14
BUY_URL = "https://pahalsoft.com/apps/spruce#pro"

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "spruce"
BEGIN, END = "-----BEGIN SPRUCE LICENCE-----", "-----END SPRUCE LICENCE-----"


class LicenceError(ValueError):
    """A licence that cannot be used; the message is written for the user."""


@dataclass
class Licence:
    id: str
    licensee: str
    email: str
    edition: str
    issued: dt.date
    updates_until: dt.date | None     # None: updates for life

    def covers(self, release: dt.date) -> bool:
        return self.updates_until is None or release <= self.updates_until


@dataclass
class Status:
    state: str                         # licensed | trial | trial_over | not_covered | free
    message: str
    licence: Licence | None = None
    trial_days_left: int = 0

    @property
    def active(self) -> bool:
        """Pro features are unlocked."""
        return self.state in ("licensed", "trial")


# ------------------------------------------------------------------ encoding

def _b64e(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def public_key(b64: str = None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    return Ed25519PublicKey.from_public_bytes(base64.b64decode(b64 or PUBLIC_KEY_B64))


def encode(details: dict, private_key) -> str:
    """Sign licence details (used by tools/spruce-licence and the tests, never by the app)."""
    body = json.dumps(details, separators=(",", ":"), sort_keys=True).encode()
    token = f"{_b64e(body)}.{_b64e(private_key.sign(body))}"
    lines = [token[i:i + 64] for i in range(0, len(token), 64)]
    return "\n".join([BEGIN, *lines, END]) + "\n"


def _date(value) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def parse(text: str, key=None) -> Licence:
    """Check a licence and return its details, or raise LicenceError."""
    m = re.search(re.escape(BEGIN) + r"(.*?)" + re.escape(END), text or "", re.S)
    token = re.sub(r"\s+", "", m.group(1) if m else (text or ""))
    if token.count(".") != 1:
        raise LicenceError("That doesn’t look like a Spruce licence. Paste the whole block, "
                           "including the BEGIN and END lines.")
    body_b64, sig_b64 = token.split(".")
    try:
        body, sig = _b64d(body_b64), _b64d(sig_b64)
    except (binascii.Error, ValueError):
        raise LicenceError("This licence is damaged. Copy it again from your email.") from None
    from cryptography.exceptions import InvalidSignature
    try:
        (key or public_key()).verify(sig, body)
    except (InvalidSignature, ValueError):
        raise LicenceError("This licence wasn’t issued by PahalSoft, or it has been changed.") from None
    try:
        d = json.loads(body)
        if d.get("product") != PRODUCT:
            raise LicenceError("This licence is for a different product.")
        if d.get("v") != FORMAT_VERSION:
            raise LicenceError("This licence needs a newer version of Spruce.")
        return Licence(d["id"], d["licensee"], d.get("email", ""), d.get("edition", "pro"),
                       _date(d["issued"]), _date(d.get("updates_until")))
    except (KeyError, TypeError, ValueError) as e:
        if isinstance(e, LicenceError):
            raise
        raise LicenceError("This licence is damaged. Copy it again from your email.") from None


# ------------------------------------------------------------------ status on this computer

def _licence_file() -> Path:
    return CONFIG_DIR / "licence.key"


def _trial_file() -> Path:
    return CONFIG_DIR / "trial.json"


def release_date() -> dt.date:
    return dt.date.fromisoformat(__release_date__)


def status(now: float | None = None, key=None) -> Status:
    now = time.time() if now is None else now
    release = release_date()
    try:
        text = _licence_file().read_text()
    except OSError:
        text = None
    if text:
        try:
            lic = parse(text, key)
        except LicenceError as e:
            return Status("free", f"Your saved licence can’t be used: {e}")
        if lic.covers(release):
            return Status("licensed", f"Spruce Pro — licensed to {lic.licensee}", lic)
        return Status("not_covered",
                      f"Your licence includes updates released until {lic.updates_until:%d %B %Y}. "
                      f"This version came out on {release:%d %B %Y}, so Pro is locked in it. Keep using "
                      "an earlier version, or renew to unlock this one.", lic)
    try:
        started = json.loads(_trial_file().read_text())["started"]
    except (OSError, ValueError, KeyError, TypeError):
        return Status("free", "Spruce Free")
    left = TRIAL_DAYS - int((now - started) // 86400)
    if left > 0:
        return Status("trial", f"Spruce Pro trial — {left} day{'s' if left != 1 else ''} left",
                      trial_days_left=left)
    return Status("trial_over", "Your Spruce Pro trial has ended")


def can_start_trial() -> bool:
    return not _trial_file().exists()


def start_trial(now: float | None = None) -> Status:
    if not can_start_trial():
        raise LicenceError("The free trial has already been used on this computer.")
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    _trial_file().write_text(json.dumps({"started": time.time() if now is None else now}))
    return status(now)


def install(text: str, key=None) -> Licence:
    """Check a licence and save it for this user. Raises LicenceError if it can't be used."""
    lic = parse(text, key)
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    path = _licence_file()
    path.write_text(text.strip() + "\n")
    os.chmod(path, 0o600)
    return lic


def remove() -> None:
    _licence_file().unlink(missing_ok=True)
