"""Pinned screenshots: always-on-top floating images you can move, zoom, fade and lock."""
from __future__ import annotations

from PySide6.QtCore import QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from . import macos
from .widgets import RoundIconButton, active_screen


class PinWindow(QWidget):
    all_pins: list["PinWindow"] = []

    def __init__(self, image: QImage, dpr: float = 2.0, app=None):
        super().__init__(None)
        self.app = app
        self.image = image
        self.dpr = max(1.0, dpr)
        self.zoom = 1.0
        self.locked = False
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.pix = QPixmap.fromImage(image)
        self.pix.setDevicePixelRatio(self.dpr)
        self._drag: QPoint | None = None
        self.close_btn = RoundIconButton("close", "Close (Esc)", self, 24)
        self.close_btn.clicked.connect(self.close)
        self.close_btn.hide()
        self._apply_size()
        PinWindow.all_pins.append(self)

    def base_size(self) -> QSize:
        return QSize(int(self.image.width() / self.dpr), int(self.image.height() / self.dpr))

    def _apply_size(self):
        b = self.base_size()
        scr = active_screen().availableGeometry()
        fit = min(1.0, (scr.width() * 0.8) / max(1, b.width()), (scr.height() * 0.8) / max(1, b.height()))
        if self.zoom == 1.0 and fit < 1.0:
            self.zoom = fit
        center = self.geometry().center() if self.isVisible() else None
        self.resize(max(40, int(b.width() * self.zoom)), max(30, int(b.height() * self.zoom)))
        if center is not None:
            self.move(center - QPoint(self.width() // 2, self.height() // 2))
        self.close_btn.move(6, 6)

    def show_at_center(self):
        scr = active_screen().availableGeometry()
        self.move(scr.center() - QPoint(self.width() // 2, self.height() // 2))
        self.show()
        macos.float_window(self, "floating", shadow=True)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        p.setClipPath(path)
        p.drawPixmap(self.rect(), self.pix)
        p.setClipping(False)
        p.setPen(QPen(QColor(255, 255, 255, 70) if not self.locked else QColor(255, 69, 58, 160), 1))
        p.drawPath(path)

    # ------------------------------------------------------------ interaction
    def enterEvent(self, _):
        if not self.locked:
            self.close_btn.show()

    def leaveEvent(self, _):
        self.close_btn.hide()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._drag = e.globalPosition().toPoint() - self.pos()
        elif e.button() == Qt.RightButton:
            self._menu(e.globalPosition().toPoint())

    def mouseMoveEvent(self, e):
        if self._drag is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, _):
        self._drag = None

    def mouseDoubleClickEvent(self, _):
        self.set_zoom(1.0)

    def wheelEvent(self, e):
        delta = e.angleDelta().y()
        if e.modifiers() & Qt.AltModifier:  # ⌥-scroll: opacity
            self.setWindowOpacity(max(0.15, min(1.0, self.windowOpacity() + delta / 1200)))
        else:
            self.set_zoom(self.zoom * (1.0015 ** delta))

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.close()
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.set_zoom(self.zoom * 1.2)
        elif k == Qt.Key_Minus:
            self.set_zoom(self.zoom / 1.2)
        elif k == Qt.Key_0:
            self.set_zoom(1.0)
        elif k == Qt.Key_C and e.modifiers() & Qt.ControlModifier:
            QApplication.clipboard().setImage(self.image)
        elif k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            step = 10 if e.modifiers() & Qt.ShiftModifier else 1
            d = {Qt.Key_Left: QPoint(-step, 0), Qt.Key_Right: QPoint(step, 0),
                 Qt.Key_Up: QPoint(0, -step), Qt.Key_Down: QPoint(0, step)}[k]
            self.move(self.pos() + d)

    def set_zoom(self, z: float):
        self.zoom = max(0.1, min(z, 6.0))
        self._apply_size()
        self.update()

    def set_locked(self, on: bool):
        """Locked pins ignore the mouse (click-through). Unlock from the menu-bar menu."""
        self.locked = on
        self.close_btn.hide()
        macos.set_click_through(self, on)
        self.update()

    def _menu(self, pos):
        m = QMenu(self)
        m.addAction("Copy", lambda: QApplication.clipboard().setImage(self.image))
        if self.app:
            m.addAction("Save As…", lambda: self.app.save_image_as(self.image))
            m.addAction("Annotate…", lambda: self.app.annotate_image(self.image, self.dpr))
        m.addSeparator()
        op = m.addMenu("Opacity")
        for v in (100, 80, 60, 40, 25):
            a = op.addAction(f"{v}%", lambda v=v: self.setWindowOpacity(v / 100))
            a.setCheckable(True)
            a.setChecked(abs(self.windowOpacity() - v / 100) < 0.01)
        zm = m.addMenu("Zoom")
        for v in (50, 100, 150, 200):
            zm.addAction(f"{v}%", lambda v=v: self.set_zoom(v / 100))
        m.addAction("Lock (click-through)", lambda: self.set_locked(True))
        m.addSeparator()
        m.addAction("Close", self.close)
        m.exec(pos)

    def closeEvent(self, e):
        if self in PinWindow.all_pins:
            PinWindow.all_pins.remove(self)
        super().closeEvent(e)

    @classmethod
    def unlock_all(cls):
        for p in cls.all_pins:
            p.set_locked(False)

    @classmethod
    def close_all(cls):
        for p in list(cls.all_pins):
            p.close()
