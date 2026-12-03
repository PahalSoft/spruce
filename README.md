# Spruce

**Keep Ubuntu clean, fast and safe.** Spruce is a native GNOME app that finds and
removes junk, shows what fills your drive, uninstalls apps without leaving a
trace, keeps every kind of software up to date and checks your security
settings — and never deletes anything you haven't seen and confirmed.

**Free and open source** (GPL-3.0) · no account · no ads · no tracking

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/smart-scan-dark.png">
  <img src="docs/screenshots/smart-scan.png" alt="Spruce Smart Scan: 12.3 GB can be freed, with buttons to scan again, clean recommended items or review them">
</picture>

## Download

Spruce runs on **Ubuntu 24.04 or newer** with GNOME.

**Recommended: install from the PPA**, so Spruce updates with the rest of Ubuntu
(Ubuntu 24.04 LTS and 26.04 LTS):

```bash
sudo add-apt-repository ppa:pahalsoft/spruce
sudo apt install spruce
```

**Or install the `.deb`** (any Ubuntu 24.04 or newer; you update it yourself):

```bash
wget https://github.com/PahalSoft/spruce/releases/latest/download/spruce_all.deb
sudo apt install ./spruce_all.deb
```

You can also download the `.deb` from the
[latest release](https://github.com/PahalSoft/spruce/releases/latest) page.

**Other Linux distributions: the Flatpak edition.** It has the tools that work on
your home folder: cleanup of your own caches and Trash, Space Map, Large & Old,
Duplicates, Similar Photos and Cloud. Flatpak's sandbox doesn't allow the system
cleanup, uninstaller, updates, performance or security tools.

```bash
wget https://github.com/PahalSoft/spruce/releases/latest/download/spruce.flatpak
flatpak install --user spruce.flatpak
```

Flatpak downloads the GNOME runtime it needs from Flathub the first time. The
Flatpak edition doesn't update itself; install a newer `spruce.flatpak` the same way.

Then open **Spruce** from the app grid, or run `spruce`. To remove it:
`sudo apt remove spruce`.

## What it does

- **Smart Scan** — one button measures junk, available updates and security
  issues; *Clean recommended* touches only items that are always safe.
- **Cleanup** — caches, thumbnails, developer downloads, logs, crash reports, old
  Snap versions, unused Docker images and leftover packages, each with its size
  and a plain-English explanation. Browser caches stay locked until the browser
  is closed.
- **Space Map** — your home folder, the whole drive or any folder as bubbles sized by
  how much space each item takes (or as tiles). Click to look inside, go back and
  forward, tick what you don't need and move it to the Trash after a review.
  Standard folders, app settings and keys can't be ticked.
- **Large & Old files** — big files, and files you haven't opened in months.
- **Applications** — uninstall apt, Snap and Flatpak apps completely, and find
  folders left behind by apps that are already gone.
- **Updates** — Ubuntu packages, Snaps, Flatpaks and firmware in one list.
- **Duplicates & Similar Photos** — exact copies found by content, and resized or
  re-saved photos; one copy of each is always kept.
- **Performance** — what uses memory and processor, startup apps, and why
  startup is slow.
- **Protection** — eleven security checks with safe one-click fixes, and ClamAV
  virus scanning with a locked quarantine.
- **Cloud** — what fills your Google Drive or OneDrive, and which files you also
  keep on this computer.
- **Weekly check & top-bar monitor** — optional: a weekly scan that tells you when
  something needs a look, and free space in the top bar.
- **Reopen your apps** — optional, like on a Mac: the apps you had open when you
  shut down or logged out open again when you log in.
- **Desktop sharing mode** — when a tablet or another computer connects with GNOME
  Remote Desktop (RDP), choose whether it mirrors this screen or becomes a second
  screen of its own. **Tablet as a screen** walks you through connecting an Android
  tablet by USB cable (faster than Wi-Fi) and keeps your internet on Wi-Fi meanwhile.

<table>
<tr>
<td>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/cleanup-dark.png">
  <img src="docs/screenshots/cleanup.png" alt="Cleanup: every item with its size and an explanation">
</picture>

</td>
<td>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/space-map-dark.png">
  <img src="docs/screenshots/space-map.png" alt="Space Map: a treemap of the home folder">
</picture>

</td>
</tr>
<tr>
<td colspan="2" align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/screenshots/duplicates-dark.png">
  <img src="docs/screenshots/duplicates.png" alt="Duplicates: sets of identical files, with the copy to keep marked">
</picture>

</td>
</tr>
</table>

### Careful by design

- Nothing is cleaned, uninstalled or updated until you have seen what will
  happen and confirmed it.
- Your own files go to the Trash, never straight to deletion.
- Parts of Ubuntu the system needs can't be uninstalled, and an uninstall that
  would drag one along is refused.
- System work runs in a small root-owned helper with a fixed list of actions,
  behind its own polkit password prompt. It never takes paths or commands from
  the app.
- No account, no analytics, no tracking. Spruce sends nothing to anyone.

## Support Spruce

Spruce is free, with no ads, no tracking and nothing locked. If it saved you
some time or space, you can
[buy the developer a coffee](https://buymeacoffee.com/lokeshpahal). ☕

## Build and run from source

```bash
python3 -m spruce                    # run the app from this folder
python3 -m spruce --scan             # print a scan in the terminal; deletes nothing
packaging/build-deb.sh               # build build/spruce_<version>_all.deb
python3 -m unittest discover -s tests -t .
```

Needs Python 3.11+, GTK 4.12+, libadwaita 1.5+ and PyGObject — all part of a
standard Ubuntu desktop.

| Path | What it is |
|---|---|
| `spruce/rules.toml` | Every cleanup item, as data: paths, explanation, recommended or not, apps that must be closed. |
| `spruce/engine.py` | Measures and cleans the items (no GTK; usable from the terminal). |
| `spruce/helper.py` | The admin helper: a fixed list of system actions, run through `pkexec`. |
| `spruce/files.py`, `apps.py`, `updates.py`, `protection.py` | Large files, apps and leftovers, updates, security checks and quarantine. |
| `spruce/spacemap.py` | The Space Map scanner and squarified treemap. |
| `spruce/duplicates.py`, `photos.py`, `performance.py`, `cloud.py` | Duplicates, similar photos, performance and the cloud report. |
| `spruce/schedule.py`, `monitor.py` | The weekly check (systemd user timer) and the top-bar extension in `data/extension/`. |
| `spruce/app.py`, `ui_*.py` | The GTK 4 / libadwaita interface. |
| `data/` | Icon, launcher, AppStream metadata and polkit policy. |
| `packaging/build-deb.sh` | Builds the `.deb` with plain `dpkg-deb`. |

Bug reports and ideas are welcome in [Issues](https://github.com/PahalSoft/spruce/issues).

## Licence

Copyright © 2026 lokeshpahal.

Spruce is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version. It is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
PARTICULAR PURPOSE. See [LICENSE](LICENSE) for the full text.
