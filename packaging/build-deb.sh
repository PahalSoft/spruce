#!/bin/bash
# Build the Spruce .deb package.
#
#   packaging/build-deb.sh [output-dir]     (default output: build/)
#
# Needs only dpkg-deb (always on Ubuntu). No sudo: files are marked root-owned
# inside the package with --root-owner-group.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT=$(realpath -m "${1:-$ROOT/build}")
VERSION=$(python3 -c "import sys; sys.path.insert(0, '$ROOT'); import spruce; print(spruce.__version__)")
NAME="spruce_${VERSION}_all"
STAGE="$OUT/$NAME"

rm -rf "$STAGE"
mkdir -p "$STAGE"
cd "$STAGE"

install_file() {   # mode source destination
    install -D -m "$1" "$2" "$STAGE/$3"
}

# ---- the app (Python package) and its command
for f in "$ROOT"/spruce/*.py "$ROOT"/spruce/rules.toml; do
    install_file 0644 "$f" "usr/share/spruce/spruce/$(basename "$f")"
done
mkdir -p usr/bin
cat > usr/bin/spruce <<'EOF'
#!/usr/bin/python3
import sys

sys.path.insert(0, "/usr/share/spruce")
from spruce.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
EOF
chmod 0755 usr/bin/spruce

# ---- admin helper: root-owned, run by pkexec under its own polkit action.
# Isolated mode (-I) ignores PYTHON* variables and the user's site-packages.
install -d usr/libexec/spruce
sed '1s|^#!.*|#!/usr/bin/python3 -I|' "$ROOT/spruce/helper.py" > usr/libexec/spruce/spruce-helper
chmod 0755 usr/libexec/spruce/spruce-helper
install_file 0644 "$ROOT/data/app.spruce.Spruce.policy" usr/share/polkit-1/actions/app.spruce.Spruce.policy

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

# ---- desktop integration
install_file 0644 "$ROOT/data/app.spruce.Spruce.desktop" usr/share/applications/app.spruce.Spruce.desktop
install_file 0644 "$ROOT/data/app.spruce.Spruce.metainfo.xml" usr/share/metainfo/app.spruce.Spruce.metainfo.xml
install_file 0644 "$ROOT/data/icons/app.spruce.Spruce.svg" usr/share/icons/hicolor/scalable/apps/app.spruce.Spruce.svg
install_file 0644 "$ROOT/data/icons/app.spruce.Spruce-symbolic.svg" \
    usr/share/icons/hicolor/symbolic/apps/app.spruce.Spruce-symbolic.svg

# ---- documentation
install_file 0644 "$ROOT/README.md" usr/share/doc/spruce/README.md
cat > usr/share/doc/spruce/copyright <<EOF
Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/
Upstream-Name: Spruce
Source: https://github.com/PahalSoft/spruce

Files: *
Copyright: 2026 lokeshpahal
License: GPL-3.0+
 This program is free software: you can redistribute it and/or modify it under
 the terms of the GNU General Public License as published by the Free Software
 Foundation, either version 3 of the License, or (at your option) any later
 version.
 .
 On Debian and Ubuntu systems, the full text of the GNU General Public License
 version 3 can be found in /usr/share/common-licenses/GPL-3.
EOF
chmod 0644 usr/share/doc/spruce/copyright

# ---- package metadata
mkdir -p DEBIAN
INSTALLED_SIZE=$(du -sk --exclude=DEBIAN . | cut -f1)
cat > DEBIAN/control <<EOF
Package: spruce
Version: $VERSION
Architecture: all
Section: utils
Priority: optional
Maintainer: lokeshpahal <lokeshpahal@users.noreply.github.com>
Installed-Size: $INSTALLED_SIZE
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-4.0 (>= 4.10), gir1.2-adw-1 (>= 1.6), gir1.2-gdkpixbuf-2.0, pkexec, libglib2.0-bin, systemd
Recommends: fwupd, ufw, libnotify-bin, gnome-shell
Suggests: clamav, clamav-freshclam, rclone
Replaces: spruce-pro
Breaks: spruce-pro
Homepage: https://pahalsoft.com/apps/spruce
Description: Keep Ubuntu clean, fast and safe
 Spruce finds and removes junk (caches, logs, old Snap versions, leftover
 packages), shows what fills your drive, finds large and forgotten files,
 uninstalls apps completely, installs all updates in one place, checks security
 settings and scans for viruses with ClamAV. Nothing is deleted without
 confirmation, and your own files always go to the Trash.
 .
 It also finds duplicate files and similar photos, shows what uses memory and
 slows startup, reports what fills Google Drive or OneDrive, runs an optional
 weekly check and can show free space in the top bar. Free and open source.
EOF

cat > DEBIAN/postinst <<'EOF'
#!/bin/sh
set -e
if [ "$1" = "configure" ]; then
    python3 -m compileall -q /usr/share/spruce >/dev/null 2>&1 || true
fi
EOF
cat > DEBIAN/prerm <<'EOF'
#!/bin/sh
set -e
find /usr/share/spruce -type d -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
EOF
chmod 0755 DEBIAN/postinst DEBIAN/prerm

find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums
chmod 0644 DEBIAN/control DEBIAN/md5sums

# ---- build
cd "$OUT"
dpkg-deb --root-owner-group -Zxz --build "$NAME" "$NAME.deb" >/dev/null
echo "$OUT/$NAME.deb"
