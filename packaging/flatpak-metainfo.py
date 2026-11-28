"""Add the Flatpak edition's note to an installed copy of the AppStream metadata.

    python3 packaging/flatpak-metainfo.py PATH/com.pahalsoft.Spruce.metainfo.xml
"""
import sys

NOTE = """    <p>
      This Flatpak edition works on your home folder: cleanup of your own caches and Trash,
      Space Map, large and old files, duplicates, similar photos and cloud drives. The sandbox
      doesn't allow system cleanup, uninstalling apps, updates, or the performance and security
      tools. For those, install the full Spruce for Ubuntu from pahalsoft.com/apps/spruce.
    </p>
"""

# The Flatpak edition runs on any distribution, so its summary doesn't name Ubuntu.
SUMMARY = ("<summary>Keep Ubuntu clean, fast and safe</summary>",
           "<summary>Clear junk and map your disk</summary>")

path = sys.argv[1]
text = open(path).read()
assert text.count(SUMMARY[0]) == 1, "expected the Ubuntu summary"
text = text.replace(*SUMMARY)
assert text.count("\n  </description>") == 1, "expected one top-level </description>"
open(path, "w").write(text.replace("\n  </description>", "\n" + NOTE + "  </description>"))
