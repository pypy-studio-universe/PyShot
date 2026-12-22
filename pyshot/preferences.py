"""Preferences: General · Wallpaper · Shortcuts · Quick Access · Recording · Annotate · Cloud · Advanced · About."""
from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSlider, QSpinBox,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from . import __version__, cloud, icons
from .capture import GRADIENTS, backdrop
from .config import ACTIONS, CAPTURES_DIR, DEFAULTS, make_filename, save_folder, settings
from .drive_ui import DriveAccountRow
from .hotkeys import KEY_LABELS, describe, qt_to_carbon_mods
from .recorder import audio_devices, have_ffmpeg

PAGES = [("General", "settings"), ("Wallpaper", "spotlight"), ("Shortcuts", "text"), ("Quick Access", "copy"),
         ("Recording", "record"), ("Annotate", "edit"), ("Cloud", "cloud"), ("Advanced", "select"),
         ("About", "tray")]
LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / "app.pyshot.plist"


def set_launch_at_login(on: bool) -> None:
    if not on:
        LAUNCH_AGENT.unlink(missing_ok=True)
        return
    bundle = os.environ.get("PYSHOT_APP_BUNDLE")
    if bundle:
        args = ["/usr/bin/open", bundle]
        env = {}
    else:
        args = [sys.executable, "-m", "pyshot"]
        env = {"PYTHONPATH": str(Path(__file__).resolve().parent.parent)}
    LAUNCH_AGENT.parent.mkdir(parents=True, exist_ok=True)
    with LAUNCH_AGENT.open("wb") as fh:
        plistlib.dump({"Label": "app.pyshot", "ProgramArguments": args, "RunAtLoad": True,
                       "EnvironmentVariables": env}, fh)


class ShortcutEdit(QPushButton):
    """Click, then press the new combination (needs ⌘ or ⌃). ⌫ clears, Esc cancels."""

    def __init__(self, key: str):
        super().__init__()
        self.key = key
        self.recording = False
        self.setFixedWidth(150)
        self.clicked.connect(self._begin)
        self._refresh()

    def _refresh(self):
        txt = describe(settings().get(self.key))
        self.setText("Type shortcut…" if self.recording else (txt or "Record Shortcut"))

    def _begin(self):
        self.recording = True
        self._refresh()
        self.grabKeyboard()

    def _end(self):
        self.recording = False
        self.releaseKeyboard()
        self._refresh()

    def keyPressEvent(self, e):
        if not self.recording:
            return super().keyPressEvent(e)
        if e.key() == Qt.Key_Escape:
            self._end()
            return
        if e.key() in (Qt.Key_Backspace, Qt.Key_Delete) and not e.modifiers():
            settings().set(self.key, "")
            self._end()
            return
        if e.key() in (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta):
            return
        mods = qt_to_carbon_mods(e.nativeModifiers())
        code = e.nativeVirtualKey()
        if not mods & (0x0100 | 0x1000):  # macOS requires ⌘ or ⌃ for global hotkeys
            self.setText("Add ⌘ or ⌃")
            return
        label = KEY_LABELS.get(code, (e.text() or "?").upper())
        settings().set(self.key, f"{mods}:{code}:{label}")
        self._end()

    def focusOutEvent(self, e):
        if self.recording:
            self._end()
        super().focusOutEvent(e)


def _row(*widgets, stretch=True):
    w = QWidget()
    lay = QHBoxLayout(w)
    lay.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        lay.addWidget(x)
    if stretch:
        lay.addStretch(1)
    return w


def _note(text):
    lab = QLabel(text)
    lab.setWordWrap(True)
    lab.setStyleSheet("color: palette(placeholder-text); font-size: 11px;")
    lab.setFixedWidth(420)
    lab.setMinimumHeight(lab.heightForWidth(420))
    return lab


class Preferences(QWidget):
    def __init__(self, app=None):
        super().__init__(None)
        self.app = app
        self.s = settings()
        self.setWindowTitle("PyShot Preferences")
        self.setAttribute(Qt.WA_DeleteOnClose)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        bar = QFrame()
        bar.setObjectName("tabs")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 6, 10, 4)
        bl.setSpacing(2)
        self.stack = QStackedWidget()
        group = QButtonGroup(self)
        builders = [self._general, self._wallpaper, self._shortcuts, self._quick, self._recording, self._annotate,
                    self._cloud, self._advanced, self._about]
        for i, ((title, icon_name), build) in enumerate(zip(PAGES, builders)):
            b = QToolButton()
            b.setText(title)
            b.setIcon(icons.icon(icon_name, icons.ACCENT, 22))
            b.setIconSize(QSize(22, 22))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setMinimumWidth(66)
            b.setStyleSheet("QToolButton { border: none; border-radius: 6px; padding: 4px; font-size: 11px; }"
                            "QToolButton:checked { background: rgba(127,127,127,0.22); }")
            b.clicked.connect(lambda _=False, i=i: self.stack.setCurrentIndex(i))
            group.addButton(b, i)
            bl.addWidget(b)
            page = QWidget()
            outer = QVBoxLayout(page)
            outer.setContentsMargins(0, 0, 0, 0)
            form = QFormLayout()
            outer.addLayout(form)
            outer.addStretch(1)
            form.setContentsMargins(36, 22, 36, 22)
            form.setHorizontalSpacing(14)
            form.setVerticalSpacing(10)
            form.setLabelAlignment(Qt.AlignRight)
            form.setFormAlignment(Qt.AlignHCenter | Qt.AlignTop)
            build(form)
            self.stack.addWidget(page)
            if i == 0:
                b.setChecked(True)
        self.stack.currentChanged.connect(lambda i: group.button(i).setChecked(True))
        root.addWidget(bar)
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setStyleSheet("color: rgba(127,127,127,0.3);")
        root.addWidget(line)
        root.addWidget(self.stack, 1)
        self.resize(720, 520)

    # ------------------------------------------------------------ binding helpers
    def check(self, key, text):
        cb = QCheckBox(text)
        cb.setChecked(self.s.get(key))
        cb.toggled.connect(lambda v: self.s.set(key, bool(v)))
        return cb

    def combo(self, key, options):
        cb = QComboBox()
        for label, value in options:
            cb.addItem(label, value)
        cur = self.s.get(key)
        idx = next((i for i, (_l, v) in enumerate(options) if v == cur), 0)
        cb.setCurrentIndex(idx)
        cb.currentIndexChanged.connect(lambda i: self.s.set(key, cb.itemData(i)))
        return cb

    def slider(self, key, lo, hi, suffix=""):
        sl = QSlider(Qt.Horizontal)
        sl.setRange(lo, hi)
        sl.setValue(self.s.get(key))
        sl.setFixedWidth(200)
        lab = QLabel(f"{self.s.get(key)}{suffix}")
        lab.setMinimumWidth(44)

        def changed(v):
            lab.setText(f"{v}{suffix}")
            self.s.set(key, int(v))
        sl.valueChanged.connect(changed)
        return _row(sl, lab)

    def line(self, key, placeholder=""):
        le = QLineEdit(self.s.get(key))
        le.setPlaceholderText(placeholder)
        le.setMinimumWidth(320)
        le.textChanged.connect(lambda t: self.s.set(key, t))
        return le

    def folder(self, kind):
        """The folder for 'images' or 'videos', with a button to change it."""
        path = QLabel()
        path.setMinimumWidth(240)
        choose = QPushButton("Choose…")

        def show():
            path.setText(str(save_folder(kind)).replace(str(Path.home()), "~", 1))

        def pick():
            d = QFileDialog.getExistingDirectory(self, f"Save {kind} to", str(save_folder(kind)))
            if d:
                self.s.set(f"general/{kind}_dir", d)
                show()
        choose.clicked.connect(pick)
        show()
        return _row(path, choose)

    # ------------------------------------------------------------ pages
    def _general(self, f: QFormLayout):
        f.addRow("Save images to:", self.folder("images"))
        f.addRow("Save videos to:", self.folder("videos"))
        f.addRow("Format:", self.combo("general/format", [("PNG", "png"), ("JPEG", "jpg")]))
        f.addRow("After capture:", self.check("general/after_overlay", "Show Quick Access overlay"))
        f.addRow("", self.check("general/after_copy", "Copy to clipboard"))
        f.addRow("", self.check("general/after_save", "Save to the folders above"))
        f.addRow("", self.check("general/after_annotate", "Open the annotate tool"))
        f.addRow("", self.check("general/after_upload", "Upload and copy link"))
        f.addRow("Sounds:", self.check("general/sound", "Play a shutter sound"))
        login = self.check("general/login", "Launch PyShot at login")
        login.toggled.connect(set_launch_at_login)
        f.addRow("Startup:", login)

    def _wallpaper(self, f: QFormLayout):
        f.addRow(_note("Window captures can be placed on a backdrop, like a product shot."))
        mode = self.combo("wallpaper/mode", [("None (transparent)", "none"), ("Gradient", "gradient"),
                                             ("Desktop wallpaper", "desktop")])
        f.addRow("Background:", mode)
        swatches = QWidget()
        sl = QHBoxLayout(swatches)
        sl.setContentsMargins(0, 0, 0, 0)
        grp = QButtonGroup(swatches)
        for i, (name, c1, c2) in enumerate(GRADIENTS):
            pm = QPixmap(56, 56)
            pm.fill(Qt.transparent)
            p = QPainter(pm)
            p.setRenderHint(QPainter.Antialiasing)
            g = QLinearGradient(0, 0, 56, 56)
            g.setColorAt(0, QColor(c1))
            g.setColorAt(1, QColor(c2))
            p.setBrush(g)
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(4, 4, 48, 48), 10, 10)
            p.end()
            pm.setDevicePixelRatio(2)
            b = QToolButton()
            b.setIcon(QIcon(pm))
            b.setIconSize(QSize(28, 28))
            b.setToolTip(name)
            b.setCheckable(True)
            b.setChecked(self.s.get("wallpaper/gradient") == i)
            b.setStyleSheet("QToolButton { border: 2px solid transparent; border-radius: 8px; }"
                            f"QToolButton:checked {{ border-color: {icons.ACCENT}; }}")
            b.clicked.connect(lambda _=False, i=i: (self.s.set("wallpaper/gradient", i), self._preview()))
            grp.addButton(b)
            sl.addWidget(b)
        sl.addStretch(1)
        f.addRow("Gradient:", swatches)
        f.addRow("Padding:", self.slider("wallpaper/padding", 16, 160, " pt"))
        f.addRow("Shadow:", self.check("wallpaper/shadow", "Add a soft window shadow"))
        self.preview = QLabel()
        self.preview.setFixedSize(300, 190)
        self.preview.setAlignment(Qt.AlignCenter)
        f.addRow("Preview:", self.preview)
        self.s.changed.connect(lambda k: k.startswith("wallpaper/") and self._preview())
        self._preview()

    def _preview(self):
        if not hasattr(self, "preview"):
            return
        win = QImage(360, 230, QImage.Format_ARGB32_Premultiplied)
        win.fill(QColor("#F4F4F6"))
        p = QPainter(win)
        p.fillRect(0, 0, 360, 34, QColor("#E4E4E8"))
        for i, c in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
            p.setBrush(QColor(c))
            p.setPen(Qt.NoPen)
            p.drawEllipse(14 + i * 20, 11, 12, 12)
        p.fillRect(24, 60, 200, 14, QColor("#C9CAD3"))
        p.fillRect(24, 88, 300, 10, QColor("#DDDEE4"))
        p.fillRect(24, 108, 260, 10, QColor("#DDDEE4"))
        p.end()
        s = self.s
        mode = s.get("wallpaper/mode")
        out = backdrop(win, mode if mode != "desktop" else "gradient", s.get("wallpaper/gradient"),
                       s.get("wallpaper/padding"), s.get("wallpaper/shadow"), None, 1.0)
        pm = QPixmap.fromImage(out).scaled(self.preview.size() * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(2)
        self.preview.setPixmap(pm)

    def _shortcuts(self, f: QFormLayout):
        f.addRow(_note("Click a shortcut, then press the new keys. Global shortcuts must include ⌘ or ⌃. "
                       "⌫ removes a shortcut."))
        for action_id, title, _default in ACTIONS:
            f.addRow(f"{title}:", ShortcutEdit(f"shortcuts/{action_id}"))
        reset = QPushButton("Restore Defaults")

        def do_reset():
            self.s.reset("shortcuts/")
            for w in self.findChildren(ShortcutEdit):
                w._refresh()
        reset.clicked.connect(do_reset)
        f.addRow("", reset)
        if self.app and self.app.hotkeys.errors:
            f.addRow(_note("⚠︎ " + "; ".join(self.app.hotkeys.errors)))

    def _quick(self, f: QFormLayout):
        f.addRow("Position on screen:", self.combo("quick/position", [("Left", "left"), ("Right", "right")]))
        f.addRow("Overlay size:", self.slider("quick/size", 70, 160, "%"))
        f.addRow("Auto-close after:", self.combo("quick/autoclose", [("Never", 0), ("5 seconds", 5),
                                                                     ("10 seconds", 10), ("30 seconds", 30),
                                                                     ("1 minute", 60)]))
        f.addRow("When auto-closing:", self.combo("quick/autoclose_action", [("Close", "close"),
                                                                            ("Save, then close", "save")]))
        f.addRow("Multi-display:", self.combo("quick/display", [("Show on active display", "active"),
                                                                ("Show on main display", "main")]))
        f.addRow("Drag && drop:", self.check("quick/delete_after_drag", "Close the card after dragging"))
        f.addRow("Cloud upload:", self.check("quick/delete_after_upload", "Close the card after uploading"))

    def _recording(self, f: QFormLayout):
        if not have_ffmpeg():
            f.addRow(_note("⚠︎ Recording needs ffmpeg — install it with  brew install ffmpeg"))
        f.addRow("Menu bar:", self.check("recording/show_time", "Display recording time"))
        f.addRow("Retina:", self.check("recording/retina_1x", "Scale Retina videos to 1x"))
        f.addRow("Cursor:", self.check("recording/cursor", "Show cursor"))
        f.addRow("", self.check("recording/clicks", "Highlight clicks"))
        f.addRow("Countdown:", self.combo("recording/countdown", [("Off", 0), ("3 seconds", 3), ("5 seconds", 5)]))
        f.addRow("Video FPS:", self.combo("recording/video_fps", [(str(n), n) for n in (15, 24, 30, 60)]))
        mics = [("No microphone", "")] + [(n, n) for n in audio_devices()]
        f.addRow("Microphone:", self.combo("recording/audio", mics))
        f.addRow("GIF FPS:", self.slider("recording/gif_fps", 5, 30))
        f.addRow("GIF quality:", self.slider("recording/gif_quality", 10, 100, "%"))
        f.addRow("", _note("Higher quality keeps more colors but makes bigger files."))
        f.addRow("GIF size:", self.combo("recording/gif_width", [("Original", 0), ("480 × auto", 480),
                                                                 ("640 × auto", 640), ("800 × auto (default)", 800),
                                                                 ("1024 × auto", 1024), ("1280 × auto", 1280)]))

    def _annotate(self, f: QFormLayout):
        btn = QPushButton()
        btn.setFixedWidth(120)

        def paint():
            btn.setText(self.s.get("annotate/color").upper())
            btn.setStyleSheet(f"background: {self.s.get('annotate/color')}; color: white; font-weight: 600;"
                              " border-radius: 6px; padding: 4px;")

        def pick():
            c = QColorDialog.getColor(QColor(self.s.get("annotate/color")), self, "Default color")
            if c.isValid():
                self.s.set("annotate/color", c.name())
                paint()
        btn.clicked.connect(pick)
        paint()
        f.addRow("Default color:", btn)
        f.addRow("Stroke width:", self.combo("annotate/width", [("Thin", 2), ("Regular", 4), ("Bold", 7),
                                                                ("Heavy", 11)]))
        sp = QSpinBox()
        sp.setRange(10, 96)
        sp.setValue(self.s.get("annotate/font_size"))
        sp.setSuffix(" pt")
        sp.valueChanged.connect(lambda v: self.s.set("annotate/font_size", v))
        f.addRow("Text size:", sp)
        f.addRow(_note("Editor keys: V select · K sketch · P draw · L line · A arrow · R rectangle · U rounded · O oval · "
                       "B bubble · M loupe · S highlight area · X pixelate · N counter · T text · H highlighter · "
                       "C crop · ⇧ constrain · ⌫ delete · ⌘Z undo · ⌘Y / ⇧⌘Z redo · ⌘↩ done"))

    def _cloud(self, f: QFormLayout):
        where = QComboBox()
        where.addItem("Google Drive", "gdrive")
        where.addItem("My own server", "server")
        where.setCurrentIndex(where.findData(cloud.provider()))
        f.addRow("Upload to:", where)

        drive = [("Account:", DriveAccountRow(self.app)),
                 ("Who can open links:", self.combo("gdrive/link_access", [("Anyone with the link", "anyone"),
                                                                          ("Only me", "private")])),
                 ("", _note("Uploads go to “py-shot/screenshot” in your Google Drive, in “images” or “videos”. PyShot "
                            "can only reach files it uploaded. Your sign-in is kept in the macOS Keychain."))]
        headers = QPlainTextEdit(self.s.get("cloud/headers"))
        headers.setPlaceholderText("Authorization: Bearer …")
        headers.setFixedHeight(64)
        headers.setMinimumWidth(320)
        headers.textChanged.connect(lambda: self.s.set("cloud/headers", headers.toPlainText()))
        server = [("Upload URL:", self.line("cloud/url", "https://files.example.com/upload")),
                  ("File field:", self.line("cloud/field", "file")),
                  ("Extra headers:", headers),
                  ("Link JSON key:", self.line("cloud/json_key", "url   (dotted path, e.g. data.link)")),
                  ("", _note("PyShot sends the file as multipart/form-data and reads the link from the reply "
                             "(plain text, or a JSON key)."))]
        for label, widget in drive + server:
            f.addRow(label, widget)

        levels = [("Off, upload the original", "off"), ("Same quality, smaller file", "same"),
                  ("Smallest file", "small")]
        f.addRow("Optimize images:", self.combo("optimize/images", levels))
        videos = self.combo("optimize/videos", levels)
        videos.setEnabled(have_ffmpeg())
        f.addRow("Optimize videos:", videos)
        f.addRow("", _note("Only the uploaded copy changes. Images are sent as WebP. “Smallest file” also scales them "
                           "down to 1920 pixels wide." + ("" if have_ffmpeg() else " Videos need ffmpeg: brew install "
                                                                                   "ffmpeg.")))

        def show(_=None):
            on_drive = where.currentData() == "gdrive"
            for _label, w in drive:
                f.setRowVisible(w, on_drive)
            for _label, w in server:
                f.setRowVisible(w, not on_drive)

        def chosen(_i):
            self.s.set("cloud/provider", where.currentData())
            show()
        where.currentIndexChanged.connect(chosen)
        show()

    def _advanced(self, f: QFormLayout):
        name = self.line("advanced/filename", DEFAULTS["advanced/filename"])
        preview = QLabel()

        def upd(_=None):
            preview.setText(make_filename(self.s.get("general/format")))
        name.textChanged.connect(upd)
        upd()
        f.addRow("File name:", name)
        f.addRow("", _note("Use {date}, {time}, {year}, {month}, {day}."))
        f.addRow("", preview)
        f.addRow("", self.check("advanced/ask_name", "Ask for name when saving"))
        f.addRow("Self-timer interval:", self.combo("advanced/timer", [("3 seconds", 3), ("5 seconds", 5),
                                                                      ("10 seconds", 10)]))
        f.addRow("Cursor:", self.check("advanced/cursor", "Show on screenshots"))
        f.addRow("Crosshair:", self.check("advanced/crosshair", "Enable"))
        f.addRow("Magnifier:", self.check("advanced/magnifier", "Show the pixel loupe"))
        f.addRow("Freeze screen:", self.check("advanced/freeze", "Freeze the screen while selecting an area"))
        f.addRow("Retina:", self.check("advanced/retina_1x", "Scale Retina screenshots to 1x"))
        f.addRow("Frame:", self.check("advanced/border", "Add 1px border to all screenshots"))
        f.addRow("Desktop icons:", self.check("desktop/double_click_show", "Double-click to show icons"))

    def _about(self, f: QFormLayout):
        logo = QLabel()
        pm = icons.app_icon_pixmap(256)
        pm.setDevicePixelRatio(2)
        logo.setPixmap(pm)
        f.addRow(logo)
        title = QLabel(f"<b style='font-size:20px'>PyShot</b><br>Version {__version__}")
        f.addRow(title)
        f.addRow(_note("Capture, annotate, record and share — a menu-bar screenshot studio written in Python "
                       "with PySide6. Captures live in Quick Access cards on the side of your screen until you "
                       "save, drag or dismiss them."))
        open_btn = QPushButton("Open Captures Folder")
        open_btn.clicked.connect(lambda: subprocess.run(["open", str(CAPTURES_DIR)]))
        f.addRow(open_btn)

    def open(self):
        from . import macos
        self.show()
        self.raise_()
        macos.activate_app()
        self.activateWindow()
