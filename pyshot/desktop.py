"""Hide desktop icons by laying the wallpaper over them (non-destructive — Finder is untouched)."""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter
from PySide6.QtWidgets import QWidget

from . import macos
from .capture import load_image_any
from .config import settings


class _Cover(QWidget):
    def __init__(self, screen, owner: "DesktopCover"):
        super().__init__(None)
        self.owner = owner
        self.screen_ref = screen
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnBottomHint | Qt.Tool
                            | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setGeometry(screen.geometry())
        path = macos.wallpaper_for(screen)
        img = load_image_any(path) if path else QImage()
        self.image = img

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        if not self.image.isNull():
            scaled = self.image.scaled(self.size() * self.devicePixelRatio(), Qt.KeepAspectRatioByExpanding,
                                       Qt.SmoothTransformation)
            scaled.setDevicePixelRatio(self.devicePixelRatio())
            w = scaled.width() / self.devicePixelRatio()
            h = scaled.height() / self.devicePixelRatio()
            p.drawImage(QPointF((self.width() - w) / 2, (self.height() - h) / 2), scaled)
        else:
            g = QLinearGradient(0, 0, self.width(), self.height())
            g.setColorAt(0, QColor("#1D2B4F"))
            g.setColorAt(1, QColor("#0B0F1E"))
            p.fillRect(self.rect(), g)

    def mouseDoubleClickEvent(self, _):
        if settings().get("desktop/double_click_show"):
            self.owner.set_hidden(False)


class DesktopCover:
    def __init__(self, on_change=None):
        self.covers: list[_Cover] = []
        self.on_change = on_change

    @property
    def hidden(self) -> bool:
        return bool(self.covers)

    def toggle(self):
        self.set_hidden(not self.hidden)

    def set_hidden(self, hide: bool):
        if hide and not self.covers:
            for scr in QGuiApplication.screens():
                c = _Cover(scr, self)
                c.show()
                macos.float_window(c, "desktop_icons", all_spaces=True, shadow=False)
                self.covers.append(c)
        elif not hide:
            for c in self.covers:
                c.close()
                c.deleteLater()
            self.covers.clear()
        if self.on_change:
            self.on_change(self.hidden)
