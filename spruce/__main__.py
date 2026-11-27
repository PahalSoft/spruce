import sys


def main() -> int:
    if "--scan" in sys.argv:
        from .engine import cli_scan
        cli_scan()
        return 0
    if any(a.startswith("--") and a not in ("--smart-scan",) for a in sys.argv[1:]):
        from . import pro
        handled = pro.run_cli(sys.argv)          # e.g. --background-scan, from Spruce Pro
        if handled is not None:
            return handled
    from .app import run
    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
