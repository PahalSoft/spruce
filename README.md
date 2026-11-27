# Spruce

**Keep Ubuntu clean, fast and safe.** Spruce is a native GNOME app that finds and
removes junk, shows what fills your drive, uninstalls apps without leaving a
trace, keeps every kind of software up to date and checks your security
settings — and never deletes anything you haven't seen and confirmed.

![Spruce Smart Scan](docs/screenshots/smart-scan.webp)

## Download

Spruce runs on **Ubuntu 24.04 or newer** with GNOME. Download the `.deb` from the
[latest release](https://github.com/PahalSoft/spruce/releases/latest) and install it:

```bash
sudo apt install ./spruce_*_all.deb
```

Then open **Spruce** from the app grid, or run `spruce`. To remove it:
`sudo apt remove spruce`.

## What it does

- **Smart Scan** — one button measures junk, available updates and security
  issues; *Clean recommended* touches only items that are always safe.
- **Cleanup** — caches, thumbnails, developer downloads, logs, crash reports, old
  Snap versions, unused Docker images and leftover packages, each with its size
  and a plain-English explanation. Browser caches stay locked until the browser
  is closed.
- **Space Map** — a clickable treemap of your home folder, the whole drive or any
  folder you choose.
- **Large & Old files** — big files, and files you haven't opened in months.
- **Applications** — uninstall apt, Snap and Flatpak apps completely, and find
  folders left behind by apps that are already gone.
- **Updates** — Ubuntu packages, Snaps, Flatpaks and firmware in one list.
- **Protection** — eleven security checks with safe one-click fixes, and ClamAV
  virus scanning with a locked quarantine.

| | |
|---|---|
| ![Cleanup](docs/screenshots/cleanup.webp) | ![Space Map](docs/screenshots/space-map.webp) |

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

## Spruce Pro

Spruce is open core. This repository is the free app, and it is complete on its
own. [Spruce Pro](https://pahalsoft.com/apps/spruce#pro) is an optional paid
add-on that adds Duplicates, Similar Photos, Performance tools, a Cloud storage
report, a weekly check and a top-bar monitor. The app includes a 14-day free
trial; Pro licences are checked offline on your computer.

## Build and run from source

```bash
python3 -m spruce                    # run the app from this folder
python3 -m spruce --scan             # print a scan in the terminal; deletes nothing
packaging/build-deb.sh               # build build/spruce_<version>_all.deb
python3 -m unittest discover -s tests -t .
```

Needs Python 3.11+, GTK 4, libadwaita 1.6+, PyGObject and `python3-cryptography`
— all part of a standard Ubuntu desktop.

| Path | What it is |
|---|---|
| `spruce/rules.toml` | Every cleanup item, as data: paths, explanation, recommended or not, apps that must be closed. |
| `spruce/engine.py` | Measures and cleans the items (no GTK; usable from the terminal). |
| `spruce/helper.py` | The admin helper: a fixed list of system actions, run through `pkexec`. |
| `spruce/files.py`, `apps.py`, `updates.py`, `protection.py` | Large files, apps and leftovers, updates, security checks and quarantine. |
| `spruce/spacemap.py` | The Space Map scanner and squarified treemap. |
| `spruce/licensing.py`, `pro.py`, `ui_pro.py` | Offline licence checks, finding the optional Pro add-on, and its locked screens. |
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

The Spruce Pro add-on is not part of this repository and is not covered by this
licence.
