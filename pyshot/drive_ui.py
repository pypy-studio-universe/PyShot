"""Google Drive windows: the library of shared captures, and the account rows in Preferences → Cloud."""
from __future__ import annotations

from datetime import datetime

from PySide6.QtCore import QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFileDialog, QHBoxLayout, QInputDialog, QLabel,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from . import gdrive, icons, macos
from .config import human_size

HELP_URL = "https://github.com/pypy-studio-universe/PyShot/blob/main/docs/google-drive.md"
TILE = QSize(196, 126)
FILE = Qt.UserRole


def human_date(when: datetime | None) -> str:
    if when is None:
        return ""
    days = (datetime.now().astimezone().date() - when.date()).days
    if days <= 0:
        return f"Today {when:%H:%M}"
    if days == 1:
        return f"Yesterday {when:%H:%M}"
    return f"{when.day} {when:%b}" + ("" if when.year == datetime.now().year else f" {when.year}")


def tile_pixmap(img: QImage | None, mime: str, dpr: float = 2.0) -> QPixmap:
    """A rounded thumbnail; until the image arrives, a plain tile with an icon."""
    pm = QPixmap(TILE * dpr)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    r = QRectF(0, 0, TILE.width(), TILE.height())
    path = QPainterPath()
    path.addRoundedRect(r, 8, 8)
    p.setClipPath(path)
    p.fillRect(r, QColor(127, 127, 127, 46))
    if img is not None and not img.isNull():
        scale = max(r.width() / img.width(), r.height() / img.height())
        w, h = img.width() * scale, img.height() * scale
        p.drawImage(QRectF((r.width() - w) / 2, 0 if h > r.height() else (r.height() - h) / 2, w, h), img)
    if img is None or mime.startswith("video/"):
        name = "play" if mime.startswith("video/") else "cloud"
        p.drawPixmap(int(r.center().x() - 14), int(r.center().y() - 14), icons.pixmap(name, "#FFFFFF", 28))
    p.end()
    return pm


class DriveLibrary(QWidget):
    """Every capture PyShot has uploaded: copy the link, edit, rename, turn the link off, delete."""

    edit_requested = Signal(object, bytes)   # DriveFile, image data

    def __init__(self, app=None):
        super().__init__(None)
        self.app = app
        self.account = gdrive.account()
        self.setWindowTitle("PyShot — Google Drive")
        self.setAttribute(Qt.WA_DeleteOnClose)
        self._round = 0                      # replies to an older reload are ignored
        self._next = ""
        self._loading = False
        self._slow = QTimer(self, singleShot=True, interval=8000, timeout=self._still_loading)
        self._items: dict[str, QListWidgetItem] = {}
        self._thumbs: dict[str, QImage] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)
        top = QHBoxLayout()
        self.title = QLabel()
        top.addWidget(self.title)
        top.addStretch(1)
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.reload)
        top.addWidget(self.refresh_btn)
        root.addLayout(top)

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setIconSize(TILE)
        self.grid.setGridSize(QSize(TILE.width() + 20, TILE.height() + 52))
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setWordWrap(True)
        self.grid.setTextElideMode(Qt.ElideMiddle)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.grid.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.setFrameShape(QListWidget.NoFrame)
        self.grid.setStyleSheet("QListWidget { background: transparent; } QListWidget::item { border-radius: 8px; "
                                "padding-top: 4px; } QListWidget::item:selected { background: rgba(79,124,255,0.55); "
                                "color: palette(text); }")
        self.grid.itemSelectionChanged.connect(self._sync)
        self.grid.itemDoubleClicked.connect(lambda _i: self.open_selected())
        self.grid.customContextMenuRequested.connect(self._context_menu)
        self.grid.verticalScrollBar().valueChanged.connect(self._near_end)

        empty = QWidget()
        el = QVBoxLayout(empty)
        el.addStretch(1)
        self.message = QLabel()
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setWordWrap(True)
        el.addWidget(self.message)
        self.message_btn = QPushButton()
        self.message_btn.clicked.connect(self._message_action)
        el.addWidget(self.message_btn, 0, Qt.AlignCenter)
        el.addStretch(1)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.grid)
        self.pages.addWidget(empty)
        root.addWidget(self.pages, 1)

        bottom = QHBoxLayout()
        self.status = QLabel()
        self.status.setStyleSheet("color: palette(placeholder-text);")
        bottom.addWidget(self.status)
        bottom.addStretch(1)
        self.copy_btn, self.edit_btn, self.rename_btn, self.delete_btn = (
            QPushButton(t) for t in ("Copy Link", "Edit", "Rename…", "Delete…"))
        for b, fn in ((self.copy_btn, self.copy_links), (self.edit_btn, self.edit), (self.rename_btn, self.rename),
                      (self.delete_btn, self.delete)):
            b.clicked.connect(fn)
            bottom.addWidget(b)
        root.addLayout(bottom)
        for keys, fn in ((QKeySequence.Copy, self.copy_links), (QKeySequence.Refresh, self.reload),
                         (QKeySequence.Close, self.close), (QKeySequence(Qt.Key_Backspace), self.delete),
                         (QKeySequence(Qt.Key_Delete), self.delete)):
            QShortcut(QKeySequence(keys), self, fn)
        self.resize(920, 620)
        self.account.changed.connect(self.reload)
        self.reload()

    # ------------------------------------------------------------ loading
    def reload(self):
        self._round += 1
        self._next, self._loading = "", False
        self.grid.clear()
        self._items.clear()
        self.status.clear()
        self.title.setText(f"<b>Google Drive</b> · {self.account.email}" if self.account.connected
                           else "<b>Google Drive</b>")
        self.refresh_btn.setEnabled(self.account.connected)
        self._sync()
        if not self.account.connected:
            self._say("Sign in with Google to share captures with a link.",
                      "Sign In with Google" if self.account.can_sign_in else "Open Preferences")
            return
        self._say("Loading your captures…")
        self._load_page()
        self._slow.start()

    def _still_loading(self):
        if self._loading and not self._items:
            self._say("Still loading. Your connection is slow.")

    def _load_page(self):
        rnd, page = self._round, self._next
        self._loading = True
        self._run(lambda d, _t: d.list(page), lambda res: self._loaded(rnd, *res),
                  lambda msg: self._load_failed(rnd, msg))

    def _loaded(self, rnd: int, files: list, nxt: str):
        if rnd != self._round:
            return
        self._loading, self._next = False, nxt
        for f in files:
            self._put(f)
        if self._items:
            self.pages.setCurrentIndex(0)
        elif not nxt:
            self._say("Nothing here yet. Click the cloud on a capture to upload it and copy its link.")
        self._count()
        if nxt:
            self._near_end()

    def _load_failed(self, rnd: int, msg: str):
        if rnd != self._round:
            return
        self._loading = False
        if not self.account.connected:       # the account already moved the window to "not connected"
            return
        if self._items:
            self.status.setText(msg)
        else:
            self._say(msg, "Try Again")

    def _near_end(self, *_):
        bar = self.grid.verticalScrollBar()
        if self._next and not self._loading and bar.value() >= bar.maximum() - 300:
            self._load_page()

    def _run(self, fn, done, failed=None):
        """Background Drive work whose replies are dropped if this window has been closed."""
        t = self.account.task(fn)

        def alive(cb):
            def call(arg):
                try:
                    self.isVisible()
                except RuntimeError:         # the window is gone
                    return
                cb(arg)
            return call
        t.done.connect(alive(done))
        t.failed.connect(alive(failed or self._error))
        t.start()

    # ------------------------------------------------------------ tiles
    def _put(self, f: gdrive.DriveFile):
        """Add a file, or refresh the tile it already has."""
        item = self._items.get(f.id)
        fresh = item is None
        if fresh:
            item = QListWidgetItem()
            item.setTextAlignment(Qt.AlignHCenter | Qt.AlignTop)
            item.setSizeHint(QSize(TILE.width() + 16, TILE.height() + 46))
            self._items[f.id] = item
        old = item.data(FILE)
        item.setData(FILE, f)
        name = f.name if len(f.name) <= 28 else f.name[:14] + "…" + f.name[-12:]
        bits = [human_date(f.created), human_size(f.size), "" if f.public else "Link off"]
        item.setText(f"{name}\n{' · '.join(b for b in bits if b)}")
        item.setToolTip(f.name)
        img = self._thumbs.get(f.id)
        item.setIcon(QIcon(tile_pixmap(img, f.mime)))
        if fresh:
            self.grid.addItem(item)
        if img is None or (old is not None and old.modified != f.modified):
            self._run(lambda d, _t: d.thumbnail(f), lambda data: self._thumb(f, data), lambda _msg: None)

    def _thumb(self, f: gdrive.DriveFile, data: bytes):
        img = QImage.fromData(data)
        if img.isNull():
            return
        self._thumbs[f.id] = img
        item = self._items.get(f.id)
        if item is not None:
            item.setIcon(QIcon(tile_pixmap(img, f.mime)))

    def file_replaced(self, f: gdrive.DriveFile, img: QImage):
        """An edit was saved: show the new picture at once (Google's own thumbnail lags behind)."""
        self._thumbs[f.id] = img.scaled(TILE * 2, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        item = self._items.get(f.id)
        if item is not None:
            item.setData(FILE, f)
            self._put(f)

    # ------------------------------------------------------------ state
    def selected(self) -> list[gdrive.DriveFile]:
        return [i.data(FILE) for i in self.grid.selectedItems()]

    def _sync(self):
        sel = self.selected()
        self.copy_btn.setEnabled(bool(sel))
        self.delete_btn.setEnabled(bool(sel))
        self.rename_btn.setEnabled(len(sel) == 1)
        self.edit_btn.setEnabled(len(sel) == 1 and sel[0].is_image)

    def _count(self):
        n = len(self._items)
        self.status.setText(f"{n}{'+' if self._next else ''} capture{'' if n == 1 else 's'}" if n else "")

    def _say(self, text: str, button: str = ""):
        self.message.setText(text)
        self.message_btn.setText(button)
        self.message_btn.setVisible(bool(button))
        self.pages.setCurrentIndex(1)

    def _message_action(self):
        if self.account.connected:
            self.reload()
        elif self.app and self.account.can_sign_in:
            self.app.sign_in()
        elif self.app:
            self.app.open_preferences(page="Cloud")

    def _error(self, msg: str):
        self._count()
        QMessageBox.warning(self, "PyShot — Google Drive", msg)

    # ------------------------------------------------------------ actions
    def copy_links(self):
        sel = self.selected()
        if not sel:
            return
        QApplication.clipboard().setText("\n".join(f.link for f in sel))
        off = sum(not f.public for f in sel)
        self.status.setText("Link copied. Only you can open it until you turn the link on." if off and len(sel) == 1
                            else f"Links copied. {off} of them are turned off." if off
                            else "Link copied" if len(sel) == 1 else f"{len(sel)} links copied")

    def open_selected(self):
        sel = self.selected()
        if len(sel) == 1:
            self.edit() if sel[0].is_image else self.open_in_browser()

    def open_in_browser(self):
        for f in self.selected()[:1]:
            QDesktopServices.openUrl(QUrl(f.link))

    def edit(self):
        sel = self.selected()
        if len(sel) != 1 or not sel[0].is_image:
            return
        f = sel[0]
        self.status.setText(f"Opening {f.name}…")

        def opened(data):
            self._count()
            self.edit_requested.emit(f, data)
        self._run(lambda d, _t: d.download(f.id), opened)

    def rename(self):
        sel = self.selected()
        if len(sel) != 1:
            return
        f = sel[0]
        stem, dot, ext = f.name.rpartition(".")
        if not dot:
            stem, ext = f.name, ""
        text, ok = QInputDialog.getText(self, "Rename", "Name in Google Drive:", text=stem)
        text = text.strip()
        if ok and text and text != stem:
            self._run(lambda d, _t: d.rename(f.id, text + dot + ext), self._put)

    def set_link(self, on: bool):
        files = [f for f in self.selected() if f.public != on]

        def work(d, _t):
            for f in files:
                d.set_public(f.id, on)

        def done(_):
            for f in files:
                f.public = on
                self._put(f)
            self.status.setText("Anyone with the link can view" if on else "Link turned off. Only you can open it.")
        if files:
            self._run(work, done, lambda msg: (self._error(msg), self.reload()))

    def delete(self):
        sel = self.selected()
        if not sel:
            return
        what = f"“{sel[0].name}”" if len(sel) == 1 else f"{len(sel)} captures"
        box = QMessageBox(QMessageBox.Warning, "PyShot", f"Delete {what} from Google Drive?", parent=self)
        box.setInformativeText(("The link stops" if len(sel) == 1 else "The links stop") + " working for everyone, and "
                               + ("the file moves" if len(sel) == 1 else "the files move")
                               + " to the trash in your Google Drive.")
        go = box.addButton("Delete", QMessageBox.DestructiveRole)
        box.setDefaultButton(box.addButton(QMessageBox.Cancel))
        box.exec()
        if box.clickedButton() is go:
            self.delete_files(sel)

    def delete_files(self, files: list):
        self.status.setText("Deleting…")

        def work(d, _t):
            for f in files:
                d.trash(f.id)

        def done(_):
            for f in files:
                item = self._items.pop(f.id, None)
                self._thumbs.pop(f.id, None)
                if item is not None:
                    self.grid.takeItem(self.grid.row(item))
            self._count()
            if not self._items:
                self.reload()
        self._run(work, done, lambda msg: (self._error(msg), self.reload()))

    def _context_menu(self, pos):
        if self.selected():
            self.file_menu().exec(self.grid.mapToGlobal(pos))

    def file_menu(self) -> QMenu:
        sel = self.selected()
        m = QMenu(self)
        m.addAction("Copy Link", self.copy_links)
        if len(sel) == 1:
            m.addAction("Open in Browser", self.open_in_browser)
            if sel[0].is_image:
                m.addAction("Edit", self.edit)
            m.addAction("Rename…", self.rename)
        m.addSeparator()
        if any(f.public for f in sel):
            m.addAction("Turn Link Off", lambda: self.set_link(False))
        if any(not f.public for f in sel):
            m.addAction("Turn Link On", lambda: self.set_link(True))
        m.addSeparator()
        m.addAction("Delete…", self.delete)
        return m

    def open(self):
        self.show()
        self.raise_()
        macos.activate_app()
        self.activateWindow()


class DriveAccountRow(QWidget):
    """Preferences → Cloud: pick the Google client file, then connect or disconnect."""

    def __init__(self, app=None):
        super().__init__()
        self.app = app
        self.account = gdrive.account()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setFixedWidth(320)
        lay.addWidget(self.state)
        self.main_btn = QPushButton()
        self.main_btn.clicked.connect(self._main)
        self.show_btn = QPushButton("Show Uploads")
        self.show_btn.clicked.connect(lambda: self.app and self.app.open_drive())
        lay.addLayout(self._line(self.main_btn, self.show_btn))
        self.file_btn = QPushButton()
        self.file_btn.clicked.connect(self._choose)
        self.help_btn = QPushButton("How to Get One")
        self.help_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(HELP_URL)))
        lay.addLayout(self._line(self.file_btn, self.help_btn))
        self.account.changed.connect(self.refresh)
        if app is None:                      # otherwise the app shows sign-in problems
            self.account.failed.connect(self._failed)
        self.account.connected_now.connect(self._connected)
        self.refresh()

    @staticmethod
    def _line(*widgets):
        row = QHBoxLayout()
        for w in widgets:
            row.addWidget(w)
        row.addStretch(1)
        return row

    def refresh(self):
        a = self.account
        ready = a.can_sign_in
        self.state.setText("Finish signing in to Google in your browser…" if a.connecting
                           else f"Signed in as <b>{a.email}</b>" if a.connected
                           else "Not signed in" if ready
                           else "Not signed in. First choose your Google client file.")
        self.main_btn.setText("Cancel" if a.connecting else "Sign Out…" if a.connected else "Sign In with Google…")
        self.main_btn.setEnabled(ready)
        self.show_btn.setVisible(a.connected)
        self.file_btn.setText("Use My Own Client File…" if a.bundled else "Change Client File…" if ready
                              else "Choose Client File…")
        self.file_btn.setEnabled(not a.connecting)

    def _main(self):
        a = self.account
        if a.connecting:
            a.cancel_connect()
        elif a.connected:
            box = QMessageBox(QMessageBox.Question, "PyShot", "Sign out of Google?", parent=self)
            box.setInformativeText("Your uploads stay in Google Drive and their links keep working. Other Macs "
                                   "that use the same client file are signed out too.")
            go = box.addButton("Sign Out", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is go:
                a.disconnect_account()
        else:
            a.connect_account(lambda url: QDesktopServices.openUrl(QUrl(url)))

    def _choose(self):
        name, _ = QFileDialog.getOpenFileName(self, "Choose the Google client file", "", "Google client (*.json)")
        if name:
            try:
                self.account.use_client_file(name)
            except Exception as exc:
                self._failed(str(exc))

    def _failed(self, msg: str):
        QMessageBox.warning(self, "PyShot — Google Drive", msg)

    def _connected(self):
        macos.activate_app()
        self.window().raise_()
