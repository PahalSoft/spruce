#!/bin/bash
# Install Spruce's files under DESTDIR, laid out as on an installed system.
#
#   packaging/install-tree.sh DESTDIR [--prefix /usr] [--flatpak]
#
# Used by packaging/build-deb.sh (the .deb on GitHub), debian/rules (the PPA) and
# the Flatpak manifest (--prefix /app --flatpak), so every package has the same app.
# --flatpak leaves out what the sandbox can't use: the admin helper and its polkit
# policy, the top-bar extension and the weekly-check systemd units.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
STAGE=$(realpath -m "$1"); shift
PREFIX=/usr
FLATPAK=0
while [ $# -gt 0 ]; do
    case "$1" in
        --prefix) PREFIX=$2; shift 2 ;;
        --flatpak) FLATPAK=1; shift ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done
P=${PREFIX#/}                 # the prefix as a path inside DESTDIR
mkdir -p "$STAGE"
cd "$STAGE"

install_file() {   # mode source destination
    install -D -m "$1" "$2" "$STAGE/$3"
}

# ---- the app (Python package) and its command
for f in "$ROOT"/spruce/*.py "$ROOT"/spruce/rules.toml; do
    install_file 0644 "$f" "$P/share/spruce/spruce/$(basename "$f")"
done
mkdir -p "$P/bin"
cat > "$P/bin/spruce" <<EOF
#!/usr/bin/python3
import sys

sys.path.insert(0, "$PREFIX/share/spruce")
from spruce.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
EOF
chmod 0755 "$P/bin/spruce"

if [ $FLATPAK = 0 ]; then

# ---- admin helper: root-owned, run by pkexec under its own polkit action.
# Isolated mode (-I) ignores PYTHON* variables and the user's site-packages.
install -d usr/libexec/spruce
sed '1s|^#!.*|#!/usr/bin/python3 -I|' "$ROOT/spruce/helper.py" > usr/libexec/spruce/spruce-helper
chmod 0755 usr/libexec/spruce/spruce-helper
install_file 0644 "$ROOT/data/com.pahalsoft.Spruce.policy" usr/share/polkit-1/actions/com.pahalsoft.Spruce.policy

# ---- top-bar extension (system-wide; each user switches it on in Preferences)
UUID="spruce-monitor@spruce.app"
for f in "$ROOT/data/extension/$UUID"/*; do
    install_file 0644 "$f" "usr/share/gnome-shell/extensions/$UUID/$(basename "$f")"
done

# ---- weekly check: systemd *user* units (each user switches it on in Preferences)
install -d usr/lib/systemd/user
python3 - "$ROOT" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
from spruce import schedule
open("usr/lib/systemd/user/spruce-scan.service", "w").write(schedule.service_text(packaged=True))
open("usr/lib/systemd/user/spruce-scan.timer", "w").write(schedule.timer_text())
PY
chmod 0644 usr/lib/systemd/user/*
fi

# ---- desktop integration
install_file 0644 "$ROOT/data/com.pahalsoft.Spruce.desktop" "$P/share/applications/com.pahalsoft.Spruce.desktop"
install_file 0644 "$ROOT/data/com.pahalsoft.Spruce.metainfo.xml" "$P/share/metainfo/com.pahalsoft.Spruce.metainfo.xml"
install_file 0644 "$ROOT/data/icons/com.pahalsoft.Spruce.svg" "$P/share/icons/hicolor/scalable/apps/com.pahalsoft.Spruce.svg"
install_file 0644 "$ROOT/data/icons/com.pahalsoft.Spruce-symbolic.svg" \
    "$P/share/icons/hicolor/symbolic/apps/com.pahalsoft.Spruce-symbolic.svg"

# The Flatpak edition's store listing says what it leaves out.
if [ $FLATPAK = 1 ]; then
    python3 "$ROOT/packaging/flatpak-metainfo.py" "$P/share/metainfo/com.pahalsoft.Spruce.metainfo.xml"
fi

