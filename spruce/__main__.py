import sys


def main() -> int:
    if "--scan" in sys.argv:
        from .engine import cli_scan
        cli_scan()
        return 0
    if "--reopen-apps" in sys.argv:              # at log in, from the login item
        from .reopen import reopen
        started = reopen()
        print(f"spruce: reopened {len(started)} app(s)", flush=True)
        return 0
    if "--background-scan" in sys.argv:          # the weekly check, run by a systemd user timer
        from .schedule import background_scan
        background_scan()
        return 0
    from .app import run
    return run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
