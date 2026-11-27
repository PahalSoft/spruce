// Spruce Monitor: free disk space in the top bar; memory and processor in its menu.
// Warns once per session when the system drive passes 90% full.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const APP_ID = 'com.pahalsoft.Spruce.desktop';
const INTERVAL_SECONDS = 5;
const DISK_WARN = 0.9;
const decoder = new TextDecoder();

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

export default class SpruceMonitor extends Extension {
    enable() {
        this._indicator = new Indicator();
        Main.panel.addToStatusArea(this.uuid, this._indicator);
        this._indicator.update();
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, INTERVAL_SECONDS, () => {
            this._indicator.update();
            return GLib.SOURCE_CONTINUE;
        });
    }

    disable() {
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = null;
        }
        this._indicator?.destroy();
        this._indicator = null;
    }
}
