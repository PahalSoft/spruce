// Spruce's part of GNOME Shell. Two features, each switched in Spruce's Preferences
// (stored in ~/.config/spruce/shell.json, which this watches):
//  - monitor: free disk space in the top bar, memory and processor in its menu, and a
//    warning once per session when the system drive passes 90% full;
//  - reopen_apps: remembers which apps are open, so Spruce can reopen them at log in.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const APP_ID = 'com.pahalsoft.Spruce.desktop';
const INTERVAL_SECONDS = 5;
const DISK_WARN = 0.9;
const decoder = new TextDecoder();
const encoder = new TextEncoder();

const CONFIG = GLib.build_filenamev([GLib.get_user_config_dir(), 'spruce', 'shell.json']);
const OPEN_APPS = GLib.build_filenamev([GLib.get_user_state_dir(), 'spruce', 'open-apps.json']);
// The list of open apps is only saved once it has stayed the same this long. While the
// computer shuts down, apps close one after another within a few seconds, so that never
// replaces the list you actually had open.
const SETTLE_SECONDS = 15;
// Right after log in, wait longer, so Spruce has reopened your apps before anything is saved.
const FIRST_SAVE_SECONDS = 60;

function features() {
    try {
        const saved = JSON.parse(readText(CONFIG));
        return {monitor: saved.monitor !== false, reopen_apps: saved.reopen_apps === true};
    } catch (e) {
        return {monitor: true, reopen_apps: false};     // before 0.9: the extension was only the monitor
    }
}

function readText(path) {
    const [, bytes] = GLib.file_get_contents(path);
    return decoder.decode(bytes);
}

function memory() {
    const values = {};
    for (const line of readText('/proc/meminfo').split('\n')) {
        const m = line.match(/^(\w+):\s+(\d+)/);
        if (m)
            values[m[1]] = Number(m[2]) * 1024;
    }
    const total = values.MemTotal ?? 0;
    const used = total - (values.MemAvailable ?? 0);
    return {total, used};
}

function cpuTimes() {
    const parts = readText('/proc/stat').split('\n')[0].trim().split(/\s+/).slice(1).map(Number);
    const idle = parts[3] + (parts[4] ?? 0);
    const total = parts.reduce((a, b) => a + b, 0);
    return {idle, total};
}

function disk() {
    const info = Gio.File.new_for_path('/').query_filesystem_info('filesystem::size,filesystem::free', null);
    const size = info.get_attribute_uint64('filesystem::size');
    const free = info.get_attribute_uint64('filesystem::free');
    return {size, free, used: size - free};
}

function launchSpruce(action = null) {
    const app = Gio.DesktopAppInfo.new(APP_ID);
    if (!app) {
        Main.notify('Spruce', 'Spruce is not installed for this user.');
        return;
    }
    if (action && app.list_actions().includes(action))
        app.launch_action(action, global.create_app_launch_context(0, -1));
    else
        app.launch([], global.create_app_launch_context(0, -1));
}

const Indicator = GObject.registerClass(
class SpruceIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.0, 'Spruce Monitor');
        const box = new St.BoxLayout({style_class: 'panel-status-menu-box'});
        box.add_child(new St.Icon({icon_name: 'drive-harddisk-symbolic', style_class: 'system-status-icon'}));
        this._label = new St.Label({text: '…', y_align: Clutter.ActorAlign.CENTER, style_class: 'spruce-label'});
        box.add_child(this._label);
        this.add_child(box);

        this._diskItem = new PopupMenu.PopupMenuItem('', {reactive: false});
        this._memItem = new PopupMenu.PopupMenuItem('', {reactive: false});
        this._cpuItem = new PopupMenu.PopupMenuItem('', {reactive: false});
        for (const item of [this._diskItem, this._memItem, this._cpuItem])
            this.menu.addMenuItem(item);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const scan = new PopupMenu.PopupMenuItem('Run Smart Scan');
        scan.connect('activate', () => launchSpruce('smart-scan'));
        const open = new PopupMenu.PopupMenuItem('Open Spruce');
        open.connect('activate', () => launchSpruce());
        this.menu.addMenuItem(scan);
        this.menu.addMenuItem(open);

        this._lastCpu = null;
        this._warned = false;
    }

    update() {
        try {
            const d = disk();
            const fraction = d.size ? d.used / d.size : 0;
            this._label.text = `${GLib.format_size(d.free)} free`;
            this._diskItem.label.text = `Ubuntu drive: ${GLib.format_size(d.used)} used of ${GLib.format_size(d.size)} (${Math.round(fraction * 100)}%)`;
            if (fraction >= DISK_WARN) {
                this._label.add_style_class_name('spruce-warning');
                if (!this._warned) {
                    this._warned = true;
                    Main.notify('Your Ubuntu drive is nearly full',
                        `${Math.round(fraction * 100)}% used. Open Spruce and run a Smart Scan to free space.`);
                }
            } else {
                this._label.remove_style_class_name('spruce-warning');
                this._warned = false;
            }

            const m = memory();
            this._memItem.label.text = `Memory: ${GLib.format_size(m.used)} of ${GLib.format_size(m.total)}`;

            const c = cpuTimes();
            if (this._lastCpu) {
                const total = c.total - this._lastCpu.total;
                const busy = total ? 1 - (c.idle - this._lastCpu.idle) / total : 0;
                this._cpuItem.label.text = `Processor: ${Math.round(busy * 100)}% busy`;
            } else {
                this._cpuItem.label.text = 'Processor: measuring…';
            }
            this._lastCpu = c;
        } catch (e) {
            this._label.text = '?';
            console.error(`Spruce Monitor: ${e}`);
        }
    }
});

class AppTracker {
    constructor() {
        this._apps = Shell.AppSystem.get_default();
        this._changedId = this._apps.connect('app-state-changed', () => this._schedule(SETTLE_SECONDS));
        this._schedule(FIRST_SAVE_SECONDS);
    }

    _schedule(seconds) {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, seconds, () => {
            this._timer = null;
            this._save();
            return GLib.SOURCE_REMOVE;
        });
    }

    _save() {
        try {
            const apps = this._apps.get_running()
                .map(app => app.get_id())
                .filter(id => id && id.endsWith('.desktop') && id !== APP_ID);
            const text = JSON.stringify({saved: Math.floor(Date.now() / 1000), apps}, null, 2);
            GLib.mkdir_with_parents(GLib.path_get_dirname(OPEN_APPS), 0o700);
            GLib.file_set_contents(OPEN_APPS, encoder.encode(text));
        } catch (e) {
            console.error(`Spruce: couldn't remember open apps: ${e}`);
        }
    }

    // Never saves here: this also runs while the session ends, when apps are closing.
    destroy() {
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = null;
        }
        this._apps.disconnect(this._changedId);
    }
}

export default class SpruceMonitor extends Extension {
    enable() {
        this._apply();
        this._config = Gio.File.new_for_path(CONFIG).monitor_file(Gio.FileMonitorFlags.NONE, null);
        this._configId = this._config.connect('changed', () => this._apply());
    }

    _apply() {
        const want = features();
        if (want.monitor && !this._indicator) {
            this._indicator = new Indicator();
            Main.panel.addToStatusArea(this.uuid, this._indicator);
            this._indicator.update();
            this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, INTERVAL_SECONDS, () => {
                this._indicator.update();
                return GLib.SOURCE_CONTINUE;
            });
        } else if (!want.monitor && this._indicator) {
            this._stopMonitor();
        }
        if (want.reopen_apps && !this._tracker)
            this._tracker = new AppTracker();
        else if (!want.reopen_apps && this._tracker)
            this._stopTracker();
    }

    _stopMonitor() {
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = null;
        }
        this._indicator?.destroy();
        this._indicator = null;
    }

    _stopTracker() {
        this._tracker?.destroy();
        this._tracker = null;
    }

    disable() {
        if (this._config) {
            this._config.disconnect(this._configId);
            this._config.cancel();
            this._config = null;
        }
        this._stopMonitor();
        this._stopTracker();
    }
}
