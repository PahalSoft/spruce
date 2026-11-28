"""Spruce cleanup engine: loads the rules, measures them and cleans them.

No GTK here, so it can be tested and used from the command line.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import edition

PKG_DIR = Path(__file__).resolve().parent
RULES_FILE = PKG_DIR / "rules.toml"
HELPER = PKG_DIR / "helper.py"
INSTALLED_HELPER = Path("/usr/libexec/spruce/spruce-helper")   # root-owned copy from the .deb


def is_installed() -> bool:
    """True when running from the installed package rather than a source checkout."""
    return str(PKG_DIR).startswith("/usr/")


def helper_command() -> list[str]:
    """The installed helper has its own polkit policy (clear prompt, root-owned file).
    A source checkout runs helper.py from the checkout instead."""
    if is_installed() and INSTALLED_HELPER.exists():
        return ["pkexec", str(INSTALLED_HELPER)]
    return ["pkexec", sys.executable, str(HELPER)]
HOME = Path.home()
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "spruce"

JOURNAL_KEEP = 200 * 1024 * 1024
LOG_PATTERN = re.compile(r"(\.gz|\.old|\.\d+(\.gz)?)$")   # keep in sync with helper.py
SYSTEM_KINDS = {"apt_cache", "journal", "rotated_logs", "crash_reports", "old_snaps", "autoremove"}
USER_KINDS = {"paths", "older", "trash", "docker_images"}


# ------------------------------------------------------------------ rules

@dataclass
class Rule:
    id: str
    title: str
    group: str
    kind: str
    description: str
    paths: list[str] = field(default_factory=list)
    days: int = 0
    recommended: bool = False
    close_apps: list[str] = field(default_factory=list)
    close_label: str = ""

    @property
    def needs_admin(self) -> bool:
        return self.group == "system"

    def expanded(self) -> list[Path]:
        return [Path(os.path.expanduser(p)) for p in self.paths]


@dataclass
class ScanResult:
    rule: Rule
    size: int = 0
    detail: str = ""        # extra info, e.g. "7 old versions"
    blocked: str = ""       # why it can't be cleaned right now
    unknown_size: bool = False

    @property
    def cleanable(self) -> bool:
        return (self.size > 0 or self.unknown_size) and not self.blocked


def load_rules(path: Path = RULES_FILE) -> list[Rule]:
    rules = [Rule(**r) for r in tomllib.loads(path.read_text())["rule"]]
    for r in rules:
        valid = SYSTEM_KINDS if r.needs_admin else USER_KINDS
        if r.kind not in valid:
            raise ValueError(f"rule {r.id}: kind {r.kind!r} not valid for group {r.group!r}")
    return [r for r in rules if edition.rule_allowed(r)]


# ------------------------------------------------------------------ helpers

def format_size(n: int) -> str:
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return ""


def parse_size(text: str, base: int = 1024) -> int:
    """'1.9G' (journalctl, base 1024) or '1.486GB' (docker, base 1000) -> bytes."""
    m = re.match(r"\s*([\d.]+)\s*([kKMGTP]?)", text)
    if not m:
        return 0
    unit = m.group(2).upper()
    return int(float(m.group(1)) * (base ** ("KMGTP".index(unit) + 1) if unit else 1))


def size_of(path: Path) -> int:
    """Disk space used by a file or folder tree (like du), without following links."""
    try:
        st = path.lstat()
    except OSError:
        return 0
    if path.is_symlink() or not path.is_dir():
        return st.st_blocks * 512
    total, stack = 0, [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_blocks * 512
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def old_files(roots: list[Path], days: int, exclude: set[Path] = frozenset()):
    """Yield (path, size) of files whose last use and change are older than `days`."""
    cutoff = time.time() - days * 86400
    exclude = {str(p) for p in exclude}
    for root in roots:
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if os.path.join(dirpath, d) not in exclude]
            for f in files:
                p = os.path.join(dirpath, f)
                try:
                    st = os.lstat(p)
                except OSError:
                    continue
                if max(st.st_mtime, st.st_atime) < cutoff:
                    yield p, st.st_blocks * 512


def running_apps(patterns: list[str]) -> list[str]:
    """Which of the patterns match a running process (name, or 'cmd:' + command-line text)."""
    found = set()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        for p in patterns:
            if (p.startswith("cmd:") and p[4:] in cmd) or comm == p:
                found.add(p)
    return sorted(found)


def _run(cmd: list[str], timeout: int = 30) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def rotated_logs():
    for dirpath, _, files in os.walk("/var/log"):
        for f in files:
            if LOG_PATTERN.search(f):
                p = os.path.join(dirpath, f)
                try:
                    yield p, os.lstat(p).st_blocks * 512
                except OSError:
                    pass


def disabled_snaps() -> list[tuple[str, str]]:
    out = _run(["snap", "list", "--all"])
    return [(c[0], c[2]) for c in (line.split() for line in out.splitlines()[1:])
            if len(c) >= 4 and "disabled" in c[-1]]


def autoremove_packages() -> list[str]:
    out = _run(["apt-get", "-s", "autoremove", "--purge"], timeout=60)
    return re.findall(r"^(?:Remv|Purg) (\S+)", out, re.M)


def docker_reclaimable() -> int:
    if not shutil.which("docker"):
        return 0
    out = _run(["docker", "system", "df", "--format", "{{.Type}}\t{{.Reclaimable}}"], timeout=15)
    for line in out.splitlines():
        kind, _, value = line.partition("\t")
        if kind == "Images":
            return parse_size(value, base=1000)
    return 0


def disk_usage(path: str | None = None) -> tuple[int, int, int]:
    u = shutil.disk_usage(path or edition.DISK_PATH)
    return u.total, u.used, u.free


# ------------------------------------------------------------------ scan

def _excludes(rules: list[Rule], rule: Rule) -> set[Path]:
    return {p for r in rules if r is not rule and r.kind == "paths" for p in r.expanded()}


def measure(rule: Rule, rules: list[Rule]) -> ScanResult:
    r = ScanResult(rule)
    k = rule.kind
    if k == "paths":
        r.size = sum(size_of(p) for p in rule.expanded())
    elif k == "older":
        r.size = sum(s for _, s in old_files(rule.expanded(), rule.days, _excludes(rules, rule)))
    elif k == "trash":
        r.size = size_of(HOME / ".local/share/Trash")
    elif k == "docker_images":
        r.size = docker_reclaimable()
    elif k == "apt_cache":
        r.size = sum(size_of(p) for p in Path("/var/cache/apt/archives").rglob("*.deb"))
    elif k == "journal":
        m = re.search(r"take up ([\d.]+\s*[KMGT]?)", _run(["journalctl", "--disk-usage"]))
        r.size = max(0, parse_size(m.group(1)) - JOURNAL_KEEP) if m else 0
    elif k == "rotated_logs":
        r.size = sum(s for _, s in rotated_logs())
    elif k == "crash_reports":
        r.size = sum(size_of(p) for p in Path("/var/crash").glob("*"))
    elif k == "old_snaps":
        snaps = disabled_snaps()
        r.size = sum(size_of(Path(f"/var/lib/snapd/snaps/{n}_{rev}.snap")) for n, rev in snaps)
        if snaps:
            r.detail = f"{len(snaps)} old versions: " + ", ".join(sorted({n for n, _ in snaps}))
    elif k == "autoremove":
        pkgs = autoremove_packages()
        r.unknown_size = bool(pkgs)
        if pkgs:
            r.detail = f"{len(pkgs)} packages: " + ", ".join(pkgs[:8]) + (" …" if len(pkgs) > 8 else "")
    if rule.close_apps and (r.size or r.unknown_size):
        if running_apps(rule.close_apps):
            r.blocked = f"Close {rule.close_label or 'the app'} first, then scan again."
    return r


def scan(rules: list[Rule], progress=None) -> list[ScanResult]:
    results = []
    for i, rule in enumerate(rules):
        if progress:
            progress(i, len(rules), rule.title)
        results.append(measure(rule, rules))
    return results


# ------------------------------------------------------------------ clean

def _inside_home(p: Path) -> bool:
    """True only for paths strictly inside the home folder (never home itself)."""
    real = Path(os.path.realpath(p.parent)) / p.name
    return real != HOME and HOME in real.parents


def clean_user(result: ScanResult, rules: list[Rule]) -> str:
    rule = result.rule
    if result.blocked:
        raise RuntimeError(result.blocked)
    if rule.kind == "paths":
        for p in rule.expanded():
            if not (p.exists() or p.is_symlink()):
                continue
            if not _inside_home(p):
                raise RuntimeError(f"Refusing to delete {p}: outside your home folder")
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
        return "Cleaned"
    if rule.kind == "older":
        n = 0
        for path, _ in list(old_files(rule.expanded(), rule.days, _excludes(rules, rule))):
            if _inside_home(Path(path)):
                try:
                    os.unlink(path)
                    n += 1
                except OSError:
                    pass
        return f"Removed {n} files"
    if rule.kind == "trash":
        subprocess.run(["gio", "trash", "--empty"], check=True, capture_output=True)
        return "Trash emptied"
    if rule.kind == "docker_images":
        subprocess.run(["docker", "image", "prune", "-a", "-f"], check=True, capture_output=True, timeout=600)
        return "Unused images removed"
    raise ValueError(rule.kind)


def run_helper(kinds: list[str]) -> dict[str, tuple[bool, str]]:
    """Run system actions through pkexec (one password prompt). Returns kind -> (ok, message)."""
    proc = subprocess.run([*helper_command(), *kinds], capture_output=True, text=True)
    if proc.returncode in (126, 127) and not proc.stdout.strip():
        raise PermissionError("The admin password was cancelled or not accepted.")
    out = {}
    for line in proc.stdout.splitlines():
        try:
            d = json.loads(line)
            out[d["id"]] = (bool(d["ok"]), d["message"])
        except (ValueError, KeyError):
            pass
    return out


def clean(results: list[ScanResult], rules: list[Rule]):
    """Clean the given items. Returns ([(rule, ok, message)], bytes freed on /)."""
    free_before = shutil.disk_usage(edition.DISK_PATH).free
    outcomes = []
    for r in results:
        if not r.rule.needs_admin:
            try:
                outcomes.append((r.rule, True, clean_user(r, rules)))
            except Exception as e:  # noqa: BLE001 - report every failure to the user
                outcomes.append((r.rule, False, str(e)))
    system = [r for r in results if r.rule.needs_admin]
    if system:
        try:
            answers = run_helper([r.rule.kind for r in system])
            for r in system:
                ok, msg = answers.get(r.rule.kind, (False, "No answer from the admin helper"))
                outcomes.append((r.rule, ok, msg))
        except PermissionError as e:
            outcomes += [(r.rule, False, str(e)) for r in system]
    freed = max(0, shutil.disk_usage(edition.DISK_PATH).free - free_before)
    _log_history(outcomes, freed)
    return outcomes, freed


def _log_history(outcomes, freed: int) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(STATE_DIR / "history.jsonl", "a") as f:
            f.write(json.dumps({
                "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "freed": freed,
                "items": [{"id": r.id, "ok": ok, "message": m} for r, ok, m in outcomes],
            }) + "\n")
    except OSError:
        pass


# ------------------------------------------------------------------ CLI

def cli_scan() -> None:
    rules = load_rules()
    total, used, free = disk_usage()
    print(f"{edition.DRIVE_LABEL}: {format_size(used)} used of {format_size(total)}, {format_size(free)} free\n")
    grand = 0
    for r in scan(rules):
        size = "varies" if r.unknown_size else format_size(r.size)
        flag = "*" if r.rule.recommended else " "
        print(f" {flag} {r.rule.title:<44} {size:>10}  {r.detail or r.blocked}")
        grand += r.size
    print(f"\nCould free about {format_size(grand)}  (* = recommended)")
