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

"$ROOT/packaging/install-tree.sh" "$STAGE"

# ---- documentation
install -D -m 0644 "$ROOT/README.md" usr/share/doc/spruce/README.md
install -m 0644 "$ROOT/debian/copyright" usr/share/doc/spruce/copyright

# ---- package metadata
mkdir -p DEBIAN
INSTALLED_SIZE=$(du -sk --exclude=DEBIAN . | cut -f1)
python3 - "$ROOT/debian/control" "$VERSION" "$INSTALLED_SIZE" > DEBIAN/control <<'PY'
import re, sys
src, version, size = sys.argv[1:]
source, binary = open(src).read().strip().split("\n\n")
field = lambda text, name: re.search(rf"^{name}: (.*(?:\n .*)*)", text, re.M).group(1)
depends = field(binary, "Depends").replace(", ${misc:Depends}", "")
print(f"Package: spruce\nVersion: {version}\nArchitecture: all")
for name in ("Section", "Priority", "Maintainer"):
    print(f"{name}: {field(source, name)}")
print(f"Installed-Size: {size}\nDepends: {depends}")
for name in ("Recommends", "Suggests", "Replaces", "Breaks"):
    print(f"{name}: {field(binary, name)}")
print(f"Homepage: {field(source, 'Homepage')}")
print(f"Description: {field(binary, 'Description')}")
PY

for script in postinst prerm; do
    grep -v '^#DEBHELPER#' "$ROOT/debian/spruce.$script" > "DEBIAN/$script"
done
chmod 0755 DEBIAN/postinst DEBIAN/prerm

find usr -type f -print0 | sort -z | xargs -0 md5sum > DEBIAN/md5sums
chmod 0644 DEBIAN/control DEBIAN/md5sums

# ---- build
cd "$OUT"
dpkg-deb --root-owner-group -Zxz --build "$NAME" "$NAME.deb" >/dev/null
echo "$OUT/$NAME.deb"
