"""Quick Access overlay: every capture lands as a floating card in a stack on the left side."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QMimeData, QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer,
                            QUrl)
from PySide6.QtGui import QColor, QDrag, QFont, QGuiApplication, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from . import icons, macos
from .config import settings
from .widgets import PillButton, RoundIconButton, active_screen, make_overlay_window

BASE_W = 236
GAP = 12
MARGIN = 20


@dataclass
class Capture:
    path: Path
    kind: str = "image"          # image | video | gif
    created: datetime = field(default_factory=datetime.now)
    saved_path: Path | None = None
    duration: float = 0.0
    dpr: float = 2.0

    @property
    def is_video(self) -> bool:
        return self.kind in ("video", "gif")

    @property
    def current_path(self) -> Path:
        return self.saved_path if self.saved_path and self.saved_path.exists() else self.path


class Card(QWidget):
    def __init__(self, manager: "QuickAccess", capture: Capture):
        super().__init__(None)
        self.manager, self.capture = manager, capture
        make_overlay_window(self)
        self.setMouseTracking(True)
        self._hover = False
        self._status: str | None = None
        self._progress: float | None = None
        self._press: QPoint | None = None
        self._closing = False
        self._error = False
        self.on_cancel = None        # set while an upload can be cancelled
        self.thumb = QPixmap()
        self._anim = None

        self.copy_btn = PillButton("Copy", self)
        self.save_btn = PillButton("Save", self)
        self.close_btn = RoundIconButton("close", "Close", self)
        self.pin_btn = RoundIconButton("pin", "Pin to the screen", self)
        self.edit_btn = RoundIconButton("trim" if capture.is_video else "edit",
                                        "Trim" if capture.is_video else "Annotate", self)
        self.cloud_btn = RoundIconButton("cloud", "Upload & copy link", self)
        self.copy_btn.clicked.connect(lambda: manager.app.copy_capture(self.capture, self))
        self.save_btn.clicked.connect(lambda: manager.app.save_capture(self.capture, self))
        self.close_btn.clicked.connect(lambda: self.on_cancel() if self.on_cancel else self.dismiss())
        self.pin_btn.clicked.connect(lambda: manager.app.pin_capture(self.capture))
        self.edit_btn.clicked.connect(lambda: manager.app.edit_capture(self.capture, self))
        self.cloud_btn.clicked.connect(lambda: manager.app.upload_capture(self.capture, self))
        if capture.is_video:
            self.pin_btn.hide()
        self._buttons = [self.copy_btn, self.save_btn, self.close_btn, self.pin_btn, self.edit_btn, self.cloud_btn]

        self._auto = QTimer(self, singleShot=True, timeout=self._autoclose)
        self.reload()

    # ------------------------------------------------------------ content
    def reload(self):
        if self.capture.is_video:
            from .recorder import video_thumbnail
            img = video_thumbnail(self.capture.path)
        else:
            img = QImage(str(self.capture.path))
        scale = settings().get("quick/size") / 100.0
        w = int(BASE_W * scale)
        if img.isNull():
            h = int(w * 0.62)
        else:
            h = int(max(w * 0.42, min(w * 1.15, w * img.height() / max(1, img.width()))))
        self.setFixedSize(w, h)
        dpr = 2.0
        if not img.isNull():
            self.thumb = QPixmap.fromImage(img.scaled(int(w * dpr), int(h * dpr), Qt.KeepAspectRatioByExpanding,
                                                      Qt.SmoothTransformation))
            self.thumb.setDevicePixelRatio(dpr)
        self._layout_buttons()
        self.update()

    def _layout_buttons(self):
        w, h = self.width(), self.height()
        compact = h < 110
        for b in (self.copy_btn, self.save_btn):
            b.adjustSize()
            b.setFixedWidth(max(78, b.width()))
        if compact:
            total = self.copy_btn.width() + self.save_btn.width() + 8
            x0 = (w - total) // 2
            self.copy_btn.move(x0, (h - self.copy_btn.height()) // 2)
            self.save_btn.move(x0 + self.copy_btn.width() + 8, (h - self.save_btn.height()) // 2)
        else:
            cy = h // 2
            self.copy_btn.move((w - self.copy_btn.width()) // 2, cy - self.copy_btn.height() - 4)
            self.save_btn.move((w - self.save_btn.width()) // 2, cy + 4)
        m = 7
        s = self.close_btn.width()
        self.close_btn.move(m, m)
        self.pin_btn.move(w - s - m, m)
        self.edit_btn.move(m, h - s - m)
        self.cloud_btn.move(w - s - m, h - s - m)
        self._set_buttons_visible(self._hover and self._status is None)

    def _set_buttons_visible(self, on: bool):
        for b in self._buttons:
            if b is self.pin_btn and self.capture.is_video:
                b.hide()
                continue
            b.setVisible(on or (b is self.close_btn and self._hover and self.on_cancel is not None))

    def set_status(self, status: str | None, progress: float | None = None, error: bool = False):
        """status: None | 'uploading' | text. With `progress` it shows a bar, else a check mark (or a warning)."""
        self._status, self._progress, self._error = status, progress, error
        self.close_btn.setToolTip("Cancel" if self.on_cancel else "Close")
        self._set_buttons_visible(self._hover and status is None)
        self.update()

    # ------------------------------------------------------------ painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        clip = QPainterPath()
        clip.addRoundedRect(r, 12, 12)
        p.fillPath(clip, QColor(30, 30, 34, 245))
        p.save()
        p.setClipPath(clip)
        if not self.thumb.isNull():
            tw = self.thumb.width() / self.thumb.devicePixelRatio()
            th = self.thumb.height() / self.thumb.devicePixelRatio()
            p.drawPixmap(QPointF((self.width() - tw) / 2, 0 if th > self.height() else (self.height() - th) / 2),
                         self.thumb)
        if self.capture.is_video and not self._hover:
            self._paint_video_badge(p)
        if self._hover or self._status:
            p.fillRect(self.rect(), QColor(0, 0, 0, 120 if self._status is None else 165))
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 46), 1))
        p.drawPath(clip)
        if self._status:
            self._paint_status(p)

    def _paint_video_badge(self, p: QPainter):
        label = "GIF" if self.capture.kind == "gif" else "VIDEO"
        if self.capture.duration:
            secs = int(round(self.capture.duration))
            label += f"  {secs // 60}:{secs % 60:02d}"
        f = QFont()
        f.setPointSize(10)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        r = QRectF(8, self.height() - 28, p.fontMetrics().horizontalAdvance(label) + 16, 20)
        path = QPainterPath()
        path.addRoundedRect(r, 6, 6)
        p.fillPath(path, QColor(0, 0, 0, 170))
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignCenter, label)
        c = QRectF(self.width() / 2 - 20, self.height() / 2 - 20, 40, 40)
        p.setBrush(QColor(0, 0, 0, 140))
        p.setPen(Qt.NoPen)
        p.drawEllipse(c)
        p.drawPixmap(c.adjusted(9, 9, -7, -9).toRect(), icons.pixmap("play", "#FFFFFF", 22))

    def _paint_status(self, p: QPainter):
        f = QFont()
        f.setPointSize(14)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        while f.pointSize() > 8 and p.fontMetrics().horizontalAdvance(self._status) > self.width() - 16:
            f.setPointSize(f.pointSize() - 1)
            p.setFont(f)
        p.setPen(QColor("white"))
        if self._status == "uploading" or self._progress is not None:
            p.drawText(QRectF(0, self.height() / 2 - 26, self.width(), 24), Qt.AlignCenter,
                       "Uploading…" if self._status == "uploading" else self._status)
            bar = QRectF(24, self.height() / 2 + 8, self.width() - 48, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 60))
            p.drawRoundedRect(bar, 3, 3)
            p.setBrush(QColor("white"))
            frac = self._progress if self._progress is not None else 0.3
            p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(6.0, bar.width() * frac), 6), 3, 3)
        else:
            p.drawPixmap(int(self.width() / 2 - 14), int(self.height() / 2 - 30), icons.pixmap("alert" if self._error else "check",
                                                                                             "#FFFFFF", 28))
            p.drawText(QRectF(0, self.height() / 2 + 2, self.width(), 26), Qt.AlignCenter, self._status)

    # ------------------------------------------------------------ interaction
    def enterEvent(self, _):
        self._hover = True
        self._auto.stop()
        if self._error:                      # seen: bring the buttons back, so the cloud can be clicked again
            self.set_status(None)
        self._set_buttons_visible(self._status is None)
        self.update()

    def leaveEvent(self, _):
        self._hover = False
        self._set_buttons_visible(False)
        self._arm_autoclose()
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
        elif e.button() == Qt.RightButton:
            self._context_menu(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.LeftButton):
            return
        if (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance():
            return
        self._press = None
        self._start_drag()

    def mouseReleaseEvent(self, _):
        self._press = None

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.manager.app.edit_capture(self.capture, self)

    def _start_drag(self):
        path = self.capture.current_path
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        drag = QDrag(self)
        drag.setMimeData(mime)
        if not self.thumb.isNull():
            pm = self.thumb.scaled(QSize(int(self.thumb.width() * 0.5), int(self.thumb.height() * 0.5)),
                                   Qt.KeepAspectRatio, Qt.SmoothTransformation)
            pm.setDevicePixelRatio(self.thumb.devicePixelRatio())
            drag.setPixmap(pm)
        result = drag.exec(Qt.CopyAction | Qt.MoveAction, Qt.CopyAction)
        if result != Qt.IgnoreAction and settings().get("quick/delete_after_drag"):
            self.dismiss()

    def _context_menu(self, pos: QPoint):
        app = self.manager.app
        m = QMenu()
        m.addAction("Copy", lambda: app.copy_capture(self.capture, self))
        m.addAction("Save", lambda: app.save_capture(self.capture, self))
        m.addAction("Save As…", lambda: app.save_capture(self.capture, self, ask=True))
        m.addAction("Show in Finder", lambda: app.reveal(self.capture.current_path))
        m.addSeparator()
        m.addAction("Trim…" if self.capture.is_video else "Annotate…", lambda: app.edit_capture(self.capture, self))
        if not self.capture.is_video:
            m.addAction("Pin to the Screen", lambda: app.pin_capture(self.capture))
        if self.on_cancel:
            m.addAction("Cancel Upload", self.on_cancel)
        else:
            m.addAction("Upload & Copy Link", lambda: app.upload_capture(self.capture, self))
        m.addSeparator()
        m.addAction("Close", self.dismiss)
        m.addAction("Close All", self.manager.close_all)
        m.exec(pos)

    # ------------------------------------------------------------ lifecycle
    def _arm_autoclose(self):
        secs = settings().get("quick/autoclose")
        if secs and not self._hover and self._status is None:
            self._auto.start(secs * 1000)

    def _autoclose(self):
        if self._hover:
            return
        if settings().get("quick/autoclose_action") == "save" and self.capture.saved_path is None:
            self.manager.app.save_capture(self.capture, self)
        else:
            self.dismiss()

    def animate_to(self, target: QPoint, from_offscreen: bool = False):
        if from_offscreen:
            left = settings().get("quick/position") != "right"
            start = QPoint(target.x() - self.width() - 60 if left else target.x() + self.width() + 60, target.y())
            self.move(start)
            self.show()
            macos.float_window(self, "status", exclude_from_capture=True, shadow=True)
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.setEndValue(target)
        self._anim.start()

    def dismiss(self):
        if self._closing:
            return
        self._closing = True
        left = settings().get("quick/position") != "right"
        self._anim = QPropertyAnimation(self, b"pos", self)
        self._anim.setDuration(220)
        self._anim.setEasingCurve(QEasingCurve.InCubic)
        self._anim.setEndValue(QPoint(self.x() - self.width() - 60 if left else self.x() + self.width() + 60,
                                      self.y()))
        self._anim.finished.connect(self._finish_close)
        self._anim.start()

    def _finish_close(self):
        self.manager.remove(self)
        self.close()
        self.deleteLater()


class QuickAccess:
    """Owns the stack of cards and lays them out from the bottom of the chosen screen side."""

    def __init__(self, app):
        self.app = app
        self.cards: list[Card] = []
        self.screen = None

    def add(self, capture: Capture) -> Card:
        if not self.cards:
            self.screen = (QGuiApplication.primaryScreen() if settings().get("quick/display") == "main"
                           else active_screen())
        card = Card(self, capture)
        self.cards.append(card)
        self.relayout(new=card)
        card._arm_autoclose()
        return card

    def card_for(self, capture: Capture) -> Card | None:
        return next((c for c in self.cards if c.capture is capture), None)

    def remove(self, card: Card):
        if card in self.cards:
            self.cards.remove(card)
            self.relayout()

    def close_all(self):
        for c in list(self.cards):
            c.dismiss()

    def relayout(self, new: Card | None = None):
        if not self.cards:
            return
        geo: QRect = (self.screen or active_screen()).availableGeometry()
        left = settings().get("quick/position") != "right"
        bottom = geo.bottom() - MARGIN
        placed: list[tuple[Card, QPoint]] = []
        for card in reversed([c for c in self.cards if not c._closing]):
            y = bottom - card.height()
            if y < geo.top() + MARGIN and placed:
                card.dismiss()  # no room left: the oldest cards leave
                continue
            x = geo.left() + MARGIN if left else geo.right() - card.width() - MARGIN
            placed.append((card, QPoint(x, y)))
            bottom = y - GAP
        for card, pos in placed:
            card.animate_to(pos, from_offscreen=card is new)
