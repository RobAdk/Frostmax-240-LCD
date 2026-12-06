#!/usr/bin/env python3
"""Settings window for the Frostmax 240 LCD driver.

It edits ~/.config/frostmax-lcd/config.toml and shows a live preview of the screen.
The background service (frostmax-lcd) does the actual drawing; closing this
window doesn't stop the screen.

Run:  frostmax-lcd-settings   (or "Frostmax 240 LCD" in the app menu)
"""
import copy
import glob
import json
import os
import subprocess
import sys
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from . import config
from .sensors import STATS

SERVICE = "frostmax-lcd"
MODE_NAMES = {"stats": "Stats", "gallery": "Gallery (slideshow)", "clock": "Clock & calendar", "note": "Note"}
MEDIA_FILTER = ("Pictures and videos (*.png *.jpg *.jpeg *.bmp *.webp *.gif *.mp4 *.mkv *.webm *.mov *.avi *.m4v);;"
                "All files (*)")


def detected_fans():
    """Fan sensors Linux currently exposes, as config keys like 'fan:it87:2'."""
    keys = []
    for d in sorted(glob.glob("/sys/class/hwmon/hwmon*")):
        try:
            name = open(os.path.join(d, "name")).read().strip()
        except OSError:
            continue
        for f in sorted(glob.glob(os.path.join(d, "fan*_input"))):
            n = os.path.basename(f)[3:-6]
            keys.append(f"fan:{name}:{n}")
    return keys


def systemctl(*args):
    r = subprocess.run(["systemctl", "--user", *args, SERVICE], capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip()


# ---------- small reusable widgets ----------

class FileField(QWidget):
    """Text box + Browse + Clear, for a file (or a folder if folder=True)."""

    def __init__(self, folder=False, on_change=None):
        super().__init__()
        self.folder = folder
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("(none)" if not folder else "")
        browse, clear = QPushButton("Browse…"), QPushButton("Clear")
        browse.clicked.connect(self.browse)
        clear.clicked.connect(lambda: self.edit.setText(""))
        if on_change:
            self.edit.textChanged.connect(on_change)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(browse)
        if not folder:
            lay.addWidget(clear)

    def browse(self):
        start = config.expand(self.edit.text()) or os.path.expanduser("~")
        if self.folder:
            path = QFileDialog.getExistingDirectory(self, "Choose folder", start)
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Choose picture or video", start, MEDIA_FILTER)
        if path:
            home = os.path.expanduser("~")
            self.edit.setText("~" + path[len(home):] if path.startswith(home + "/") else path)

    def value(self):
        return self.edit.text().strip()

    def set_value(self, v):
        self.edit.setText(v)


class ColorButton(QPushButton):
    def __init__(self, on_change=None):
        super().__init__()
        self.on_change = on_change
        self.clicked.connect(self.pick)
        self.set_value("#ffffff")

    def pick(self):
        c = QColorDialog.getColor(QColor(self.colour), self, "Choose colour")
        if c.isValid():
            self.set_value(c.name())
            if self.on_change:
                self.on_change()

    def set_value(self, v):
        self.colour = v
        self.setText(v)
        self.setStyleSheet(f"background:{v}; color:{'#000' if QColor(v).lightness() > 128 else '#fff'};")

    def value(self):
        return self.colour


def slider(lo, hi, on_change):
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    lbl = QLabel()
    s.valueChanged.connect(lambda v: lbl.setText(f"{v}%"))
    s.valueChanged.connect(on_change)
    row = QWidget()
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.addWidget(s, 1)
    lbl.setMinimumWidth(40)
    lay.addWidget(lbl)
    return s, row


def form_page():
    """A tab page whose form rows stay at the top instead of spreading out."""
    w, f = QWidget(), QFormLayout()
    outer = QVBoxLayout(w)
    outer.addLayout(f)
    outer.addStretch(1)
    return w, f


# ---------- main window ----------

class SettingsWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Frostmax 240 LCD")
        self.loading = False
        self.dirty = False
        self.preview_mtime = None
        self.config_mtime = None

        # left: preview + service status
        self.preview = QLabel("waiting for the service…")
        self.preview.setFixedSize(480, 360)
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("background:#000; color:#888; border:1px solid #444;")
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.btn_start, self.btn_stop, self.btn_restart = QPushButton("Start"), QPushButton("Stop"), QPushButton("Restart")
        self.btn_start.clicked.connect(lambda: self.service("start"))
        self.btn_stop.clicked.connect(lambda: self.service("stop"))
        self.btn_restart.clicked.connect(lambda: self.service("restart"))
        left = QVBoxLayout()
        left.addWidget(QLabel("<b>Screen preview</b>"))
        left.addWidget(self.preview)
        left.addWidget(self.status)
        svc = QHBoxLayout()
        for b in (self.btn_start, self.btn_stop, self.btn_restart):
            svc.addWidget(b)
        left.addLayout(svc)
        left.addStretch(1)

        # right: settings tabs
        self.tabs = QTabWidget()
        self.tabs.addTab(self._general_tab(), "General")
        self.tabs.addTab(self._stats_tab(), "Stats")
        self.tabs.addTab(self._gallery_tab(), "Gallery")
        self.tabs.addTab(self._clock_tab(), "Clock")
        self.tabs.addTab(self._note_tab(), "Note")
        self.btn_apply, self.btn_revert = QPushButton("Apply"), QPushButton("Revert")
        self.btn_apply.setDefault(True)
        self.btn_apply.clicked.connect(self.apply)
        self.btn_revert.clicked.connect(self.load)
        self.msg = QLabel()
        bottom = QHBoxLayout()
        bottom.addWidget(self.msg, 1)
        bottom.addWidget(self.btn_revert)
        bottom.addWidget(self.btn_apply)
        right = QVBoxLayout()
        right.addWidget(self.tabs, 1)
        right.addLayout(bottom)

        root = QHBoxLayout(self)
        root.addLayout(left)
        root.addLayout(right, 1)

        self.load()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(500)
        self.refresh()

    # ----- tabs -----

    def _general_tab(self):
        w, f = form_page()
        self.modes = QListWidget()
        self.modes.setDragDropMode(QAbstractItemView.InternalMove)   # drag to reorder
        self.modes.setMaximumHeight(110)
        self.modes.itemChanged.connect(self.changed)
        self.modes.model().rowsMoved.connect(self.changed)
        f.addRow("Show (tick one or more;\ndrag to set the order):", self.modes)
        self.switch = QSpinBox(minimum=5, maximum=3600, suffix=" s")
        self.switch.valueChanged.connect(self.changed)
        f.addRow("Switch modes every:", self.switch)
        self.bright, row = slider(0, 100, self.changed)
        f.addRow("Brightness:", row)
        self.rotation = QComboBox()
        self.rotation.addItems(["Normal", "Upside down (180°)"])
        self.rotation.currentIndexChanged.connect(self.changed)
        f.addRow("Rotation:", self.rotation)
        self.fps = QSpinBox(minimum=5, maximum=25, suffix=" fps")
        self.fps.valueChanged.connect(self.changed)
        f.addRow("Video / GIF frame rate:", self.fps)
        f.addRow(QLabel("<small>Brightness and rotation are stored in the screen itself "
                        "when you press Apply.</small>"))
        return w

    def _stats_tab(self):
        w, f = form_page()
        choices = [("(empty)", "")] + [(f"{lbl} ({unit})", k) for k, (lbl, unit, *_) in STATS.items()]
        choices += [(f"Fan {k.split(':')[1]} #{k.split(':')[2]} (RPM)", k) for k in detected_fans()]
        self.tile_boxes = []
        for i in range(6):
            cb = QComboBox()
            for text, key in choices:
                cb.addItem(text, key)
            cb.currentIndexChanged.connect(self.changed)
            self.tile_boxes.append(cb)
            f.addRow(f"Tile {i + 1}:", cb)
        self.interval = QDoubleSpinBox(minimum=0.5, maximum=60, singleStep=0.5, suffix=" s")
        self.interval.valueChanged.connect(self.changed)
        f.addRow("Update every:", self.interval)
        self.stats_bg_source = QComboBox()
        self.stats_bg_source.addItem("None (plain dark)", "none")
        self.stats_bg_source.addItem("A picture, GIF or video", "file")
        self.stats_bg_source.addItem("Same as the Gallery tab (slideshow or single file)", "gallery")
        self.stats_bg_source.currentIndexChanged.connect(self.changed)
        self.stats_bg_source.currentIndexChanged.connect(self._stats_bg_changed)
        f.addRow("Background:", self.stats_bg_source)
        self.stats_bg = FileField(on_change=self.changed)
        f.addRow("Background file:", self.stats_bg)
        self.stats_bg_note = QLabel("<small>Uses the file or folder, timing and sizing set on the "
                                    "Gallery tab. Gallery doesn't need to be ticked on General.</small>")
        self.stats_bg_note.setWordWrap(True)
        f.addRow("", self.stats_bg_note)
        self.opacity, row = slider(0, 100, self.changed)
        f.addRow("Tile opacity:", row)
        self.stats_form = f
        if not detected_fans():
            f.addRow(QLabel("<small>No fan sensors found. See README, \"Fan and pump speed\".</small>"))
        return w

    def _gallery_tab(self):
        w, f = form_page()
        self.gal_source = QComboBox()
        self.gal_source.addItem("Slideshow of a folder", "slideshow")
        self.gal_source.addItem("A single picture, GIF or video", "single")
        self.gal_source.currentIndexChanged.connect(self.changed)
        self.gal_source.currentIndexChanged.connect(self._gallery_source_changed)
        f.addRow("Show:", self.gal_source)
        self.gal_file = FileField(on_change=self.changed)
        f.addRow("File:", self.gal_file)
        self.gal_folder = FileField(folder=True, on_change=self.changed)
        f.addRow("Folder:", self.gal_folder)
        self.gal_secs = QSpinBox(minimum=1, maximum=3600, suffix=" s")
        self.gal_secs.valueChanged.connect(self.changed)
        f.addRow("Show each photo/GIF for:", self.gal_secs)
        self.gal_shuffle = QCheckBox("Random order")
        self.gal_shuffle.toggled.connect(self.changed)
        f.addRow("", self.gal_shuffle)
        self.gal_form = f
        self.gal_fit = QComboBox()
        self.gal_fit.addItem("Fill the screen (crop edges)", "fill")
        self.gal_fit.addItem("Show whole picture (black bars)", "fit")
        self.gal_fit.currentIndexChanged.connect(self.changed)
        f.addRow("Sizing:", self.gal_fit)
        f.addRow(QLabel("<small>Slideshow: photos (jpg, png, webp…), GIFs and videos (mp4, mkv, webm…) "
                        "in the folder, in name order; videos play to the end and new files are "
                        "picked up on the next round.<br>Single: the file stays on screen; GIFs and "
                        "videos loop.</small>"))
        return w

    def _stats_bg_changed(self, *_):
        src = self.stats_bg_source.currentData()
        self.stats_form.setRowVisible(self.stats_bg, src == "file")
        self.stats_form.setRowVisible(self.stats_bg_note, src == "gallery")

    def _gallery_source_changed(self, *_):
        """Show only the fields that matter for the chosen gallery source."""
        single = self.gal_source.currentData() == "single"
        for widget, show in ((self.gal_file, single), (self.gal_folder, not single),
                             (self.gal_secs, not single), (self.gal_shuffle, not single)):
            self.gal_form.setRowVisible(widget, show)

    def _clock_tab(self):
        w, f = form_page()
        self.clk_24 = QCheckBox("24-hour clock")
        self.clk_sec = QCheckBox("Show seconds")
        self.clk_cal = QCheckBox("Show month calendar")
        for cb in (self.clk_24, self.clk_sec, self.clk_cal):
            cb.toggled.connect(self.changed)
            f.addRow("", cb)
        self.clk_bg = FileField(on_change=self.changed)
        f.addRow("Background:", self.clk_bg)
        return w

    def _note_tab(self):
        w, f = form_page()
        self.note_text = QPlainTextEdit()
        self.note_text.textChanged.connect(self.changed)
        f.addRow("Text:", self.note_text)
        self.note_size = QSpinBox(minimum=10, maximum=120, suffix=" px")
        self.note_size.valueChanged.connect(self.changed)
        f.addRow("Text size (shrinks to fit):", self.note_size)
        self.note_color, self.note_bgcolor = ColorButton(self.changed), ColorButton(self.changed)
        f.addRow("Text colour:", self.note_color)
        f.addRow("Background colour:", self.note_bgcolor)
        self.note_bg = FileField(on_change=self.changed)
        f.addRow("Background picture:", self.note_bg)
        return w

    # ----- config <-> form -----

    def changed(self, *_):
        if not self.loading:
            self.dirty = True
            self.msg.setText("Unsaved changes")

    def load(self):
        """Fill the form from the config file."""
        try:
            cfg = config.load()
        except Exception as e:
            QMessageBox.warning(self, "Config problem", f"{e}\n\nShowing default settings.")
            cfg = config.load("/nonexistent")
        self.cfg = cfg
        self.config_mtime = self._config_stamp()
        self.loading = True

        self.modes.clear()
        for m in list(dict.fromkeys(cfg["modes"] + config.MODES)):
            it = QListWidgetItem(MODE_NAMES[m])
            it.setData(Qt.UserRole, m)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsDragEnabled)
            it.setCheckState(Qt.Checked if m in cfg["modes"] else Qt.Unchecked)
            self.modes.addItem(it)
        self.switch.setValue(int(cfg["switch_seconds"]))
        self.bright.setValue(int(cfg["brightness"]))
        self.rotation.setCurrentIndex(0 if cfg["rotation"] == "normal" else 1)
        self.fps.setValue(int(cfg["video_fps"]))

        s = cfg["stats"]
        for i, cb in enumerate(self.tile_boxes):
            key = s["tiles"][i] if i < len(s["tiles"]) else ""
            if cb.findData(key) < 0:                      # e.g. a fan that isn't detected right now
                cb.addItem(key, key)
            cb.setCurrentIndex(cb.findData(key))
        self.interval.setValue(float(s["interval"]))
        self.stats_bg_source.setCurrentIndex(self.stats_bg_source.findData(s["background_source"]))
        self._stats_bg_changed()
        self.stats_bg.set_value(s["background"])
        self.opacity.setValue(int(s["tile_opacity"]))

        g = cfg["gallery"]
        self.gal_source.setCurrentIndex(self.gal_source.findData(g["source"]))
        self._gallery_source_changed()
        self.gal_file.set_value(g["file"])
        self.gal_folder.set_value(g["folder"])
        self.gal_secs.setValue(int(g["seconds"]))
        self.gal_shuffle.setChecked(bool(g["shuffle"]))
        self.gal_fit.setCurrentIndex(self.gal_fit.findData(g["fit"]))

        c = cfg["clock"]
        self.clk_24.setChecked(bool(c["hour24"]))
        self.clk_sec.setChecked(bool(c["show_seconds"]))
        self.clk_cal.setChecked(bool(c["show_calendar"]))
        self.clk_bg.set_value(c["background"])

        n = cfg["note"]
        self.note_text.setPlainText(n["text"])
        self.note_size.setValue(int(n["size"]))
        self.note_color.set_value(n["color"])
        self.note_bgcolor.set_value(n["bg_color"])
        self.note_bg.set_value(n["background"])

        self.loading = False
        self.dirty = False
        self.msg.setText("")

    def form_to_config(self):
        cfg = copy.deepcopy(self.cfg)
        modes = [self.modes.item(i) for i in range(self.modes.count())]
        cfg["modes"] = [it.data(Qt.UserRole) for it in modes if it.checkState() == Qt.Checked]
        cfg["switch_seconds"] = self.switch.value()
        cfg["brightness"] = self.bright.value()
        cfg["rotation"] = "normal" if self.rotation.currentIndex() == 0 else "180"
        cfg["video_fps"] = self.fps.value()
        cfg["stats"].update(
            tiles=[k for k in (cb.currentData() for cb in self.tile_boxes) if k],
            interval=self.interval.value(), background=self.stats_bg.value(),
            background_source=self.stats_bg_source.currentData(),
            tile_opacity=self.opacity.value())
        cfg["gallery"].update(source=self.gal_source.currentData(), file=self.gal_file.value(),
                              folder=self.gal_folder.value(), seconds=self.gal_secs.value(),
                              shuffle=self.gal_shuffle.isChecked(), fit=self.gal_fit.currentData())
        cfg["clock"].update(hour24=self.clk_24.isChecked(), show_seconds=self.clk_sec.isChecked(),
                            show_calendar=self.clk_cal.isChecked(), background=self.clk_bg.value())
        cfg["note"].update(text=self.note_text.toPlainText(), size=self.note_size.value(),
                           color=self.note_color.value(), bg_color=self.note_bgcolor.value(),
                           background=self.note_bg.value())
        return cfg

    def apply(self):
        cfg = self.form_to_config()
        problems = config.validate(cfg)
        for key in ("stats", "clock", "note"):                  # warn about missing background files
            if key == "stats" and cfg["stats"]["background_source"] != "file":
                continue
            bg = config.expand(cfg[key]["background"])
            if bg and not os.path.isfile(bg):
                problems.append(f"{key} background not found: {bg}")
        g = cfg["gallery"]
        uses_gallery = "gallery" in cfg["modes"] or (
            "stats" in cfg["modes"] and cfg["stats"]["background_source"] == "gallery")
        if uses_gallery and g["source"] == "single":
            if not g["file"]:
                problems.append("choose a file on the Gallery tab")
            elif not os.path.isfile(config.expand(g["file"])):
                problems.append(f"gallery file not found: {g['file']}")
        if g["source"] == "slideshow" and g["folder"] and not os.path.isdir(config.expand(g["folder"])):
            problems.append(f"gallery folder not found: {g['folder']}")
        if not cfg["modes"]:
            problems.append("tick at least one mode on the General tab")
        if problems:
            QMessageBox.warning(self, "Can't apply", "\n".join(dict.fromkeys(problems)))
            return
        config.save(cfg)
        self.cfg = cfg
        self.config_mtime = self._config_stamp()
        self.dirty = False
        self.msg.setText("Applied ✓")

    # ----- live status -----

    @staticmethod
    def _config_stamp():
        try:
            return os.stat(config.CONFIG_PATH).st_mtime_ns
        except FileNotFoundError:
            return None

    def service(self, action):
        out = systemctl(action)
        if out:
            QMessageBox.information(self, "Service", out)
        self.refresh()

    def refresh(self):
        # preview picture written by the service
        try:
            m = os.stat(config.PREVIEW_PATH).st_mtime_ns
            if m != self.preview_mtime:
                pix = QPixmap(config.PREVIEW_PATH)
                if not pix.isNull():
                    self.preview.setPixmap(pix.scaled(480, 360, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    self.preview_mtime = m
        except FileNotFoundError:
            pass

        # service state + what it last reported
        active = systemctl("is-active")
        try:
            st = json.load(open(config.STATUS_PATH))
        except (OSError, ValueError):
            st = {}
        if active != "active":
            text = f"Service: <b>{active}</b>. The screen isn't being driven; press Start."
            self.preview.setStyleSheet("background:#000; color:#888; border:2px solid #a33;")
        elif st.get("state") == "connected" and time.time() - st.get("updated", 0) < 5:
            text = (f"Service: <b>running</b>, screen connected on {st.get('port')} "
                    f"(showing: {MODE_NAMES.get(st.get('mode'), st.get('mode'))})")
            self.preview.setStyleSheet("background:#000; border:2px solid #3a3;")
        else:
            text = f"Service: <b>running</b>, {st.get('message') or 'connecting…'}"
            self.preview.setStyleSheet("background:#000; color:#888; border:2px solid #aa3;")
        self.status.setText(text)
        self.btn_start.setEnabled(active != "active")
        self.btn_stop.setEnabled(active == "active")

        # config edited elsewhere (by hand) while we have no unsaved changes: reload the form
        if not self.dirty and self._config_stamp() != self.config_mtime:
            self.load()

    def closeEvent(self, e):
        if self.dirty and QMessageBox.question(
                self, "Unsaved changes", "Close without applying your changes?") != QMessageBox.Yes:
            e.ignore()
            return
        e.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Frostmax 240 LCD")
    app.setDesktopFileName("frostmax-lcd")      # links the window to its menu entry/icon
    win = SettingsWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
