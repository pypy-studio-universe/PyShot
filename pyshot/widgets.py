"""Shared UI pieces: HUD toasts, countdown, buttons and the dark style."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QPushButton, QToolButton, QWidget

from . import icons, macos

GLASS = QColor(28, 28, 32, 236)
GLASS_BORDER = QColor(255, 255, 255, 30)
TEXT = QColor("#F2F2F5")
SUBTEXT = QColor(235, 235, 245, 150)

DARK_QSS = f"""
QWidget {{ color: #ECECEF; font-size: 13px; }}
QToolButton {{ background: transparent; border: none; border-radius: 6px; padding: 4px; }}
QToolButton:hover {{ background: rgba(255,255,255,0.10); }}
QToolButton:checked {{ background: rgba(79,124,255,0.85); }}
QPushButton {{ background: rgba(255,255,255,0.12); border: none; border-radius: 6px; padding: 5px 12px; }}
QPushButton:hover {{ background: rgba(255,255,255,0.20); }}
QPushButton#primary {{ background: {icons.ACCENT}; color: white; font-weight: 600; }}
QPushButton#primary:hover {{ background: #6A90FF; }}
QSpinBox, QLineEdit, QComboBox {{ background: rgba(255,255,255,0.10); border: 1px solid rgba(255,255,255,0.12);
    border-radius: 5px; padding: 2px 6px; color: #ECECEF; }}
QMenu {{ background: #2A2A2F; border: 1px solid rgba(255,255,255,0.12); padding: 4px; border-radius: 8px; }}
QMenu::item {{ padding: 5px 18px; border-radius: 5px; }}
QMenu::item:selected {{ background: {icons.ACCENT}; }}
QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,0.18); border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; width: 14px; margin: -6px 0; border-radius: 7px; }}
"""

OVERLAY_FLAGS = (Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowDoesNotAcceptFocus
                 | Qt.NoDropShadowWindowHint)


def make_overlay_window(w: QWidget) -> None:
    """Common setup for floating, non-activating, translucent PyShot windows."""
    w.setWindowFlags(OVERLAY_FLAGS)
    w.setAttribute(Qt.WA_TranslucentBackground)
    w.setAttribute(Qt.WA_ShowWithoutActivating)
    w.setAttribute(Qt.WA_MacAlwaysShowToolWindow)


def active_screen():
    return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()


def paint_glass(p: QPainter, rect: QRectF, radius: float = 14, color: QColor = GLASS) -> None:
    p.setRenderHint(QPainter.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
    p.fillPath(path, color)
    p.setPen(QPen(GLASS_BORDER, 1))
    p.drawPath(path)


class PillButton(QPushButton):
    def __init__(self, text: str, parent=None, primary: bool = False):
        super().__init__(text, parent)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet(
            "QPushButton { background: rgba(255,255,255,0.92); color: #111; border: none; border-radius: 13px;"
            " padding: 5px 18px; font-weight: 600; font-size: 13px; }"
            "QPushButton:hover { background: white; }"
            if not primary else
            f"QPushButton {{ background: {icons.ACCENT}; color: white; border: none; border-radius: 13px;"
            " padding: 5px 18px; font-weight: 600; font-size: 13px; } QPushButton:hover { background: #6A90FF; }")


class RoundIconButton(QToolButton):
    """Small dark circular button with a painted icon (Quick Access corners, panels)."""

    def __init__(self, icon_name: str, tooltip: str = "", parent=None, size: int = 26):
        super().__init__(parent)
        self.setIcon(icons.icon(icon_name, "#FFFFFF", 14))
        self.setIconSize(QSize(14, 14))
        self.setFixedSize(size, size)
        self.setToolTip(tooltip)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        self.setStyleSheet(
            f"QToolButton {{ background: rgba(20,20,24,0.78); border: 1px solid rgba(255,255,255,0.18);"
            f" border-radius: {size // 2}px; }} QToolButton:hover {{ background: {icons.ACCENT}; }}")


class HUD(QWidget):
    """A glassy toast: 'Copied', 'Link copied', 'Creating GIF…' with optional progress & cancel."""

    def __init__(self):
        super().__init__(None)
        make_overlay_window(self)
        self.setFixedSize(230, 132)
        self.on_cancel = None            # called when the user clicks the ✕ next to the bar
        self._text = ""
        self._icon = "check"
        self._progress: float | None = None
        self._cancel_rect = QRectF()
        self._hide_timer = QTimer(self, singleShot=True, timeout=self.hide)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)

    def _place(self, anchor: QRect | None):
        scr = active_screen().availableGeometry()
        if anchor is not None and anchor.isValid():
            x = anchor.center().x() - self.width() // 2
            y = anchor.center().y() - self.height() // 2
        else:
            from .config import settings
            left = settings().get("quick/position") != "right"
            x = scr.left() + 24 if left else scr.right() - self.width() - 24
            y = scr.bottom() - self.height() - 24
        self.move(int(x), int(y))

    def message(self, text: str, icon: str = "check", timeout: int = 1500, anchor: QRect | None = None):
        self._text, self._icon, self._progress = text, icon, None
        self._place(anchor)
        self._show()
        self._hide_timer.start(timeout)
        self.update()

    def progress(self, text: str, value: float | None, anchor: QRect | None = None):
        """value: 0..1, or None for an indeterminate bar. Call message()/hide() when done."""
        first = not self.isVisible() or self._progress is None
        self._text, self._icon, self._progress = text, "", (value if value is not None else -1.0)
        if first:
            self._place(anchor)
            self._show()
        self._hide_timer.stop()
        self.update()

    def _show(self):
        self.show()
        self.raise_()
        macos.float_window(self, "popup", exclude_from_capture=True, shadow=True)

    def paintEvent(self, _):
        p = QPainter(self)
        r = QRectF(self.rect()).adjusted(4, 4, -4, -4)
        paint_glass(p, r, 18)
        p.setPen(TEXT)
        f = QFont()
        f.setPointSize(15)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        if self._progress is None:
            if self._icon:
                p.drawPixmap(int(r.center().x() - 16), int(r.top() + 22), icons.pixmap(self._icon, "#FFFFFF", 32))
            p.drawText(QRectF(r.left(), r.top() + 64, r.width(), 34), Qt.AlignCenter, self._text)
        else:
            p.drawText(QRectF(r.left(), r.top() + 26, r.width(), 34), Qt.AlignCenter, self._text)
            bar = QRectF(r.left() + 22, r.bottom() - 36, r.width() - 72, 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 50))
            p.drawRoundedRect(bar, 3, 3)
            p.setBrush(QColor("white"))
            if self._progress >= 0:
                p.drawRoundedRect(QRectF(bar.left(), bar.top(), max(6.0, bar.width() * self._progress), 6), 3, 3)
            else:  # indeterminate: a sliding chunk
                import time
                t = (time.monotonic() % 1.2) / 1.2
                w = bar.width() * 0.3
                p.drawRoundedRect(QRectF(bar.left() + (bar.width() - w) * t, bar.top(), w, 6), 3, 3)
                QTimer.singleShot(30, self.update)
            self._cancel_rect = QRectF(bar.right() + 12, bar.center().y() - 10, 20, 20)
            p.setBrush(QColor(255, 255, 255, 70))
            p.drawEllipse(self._cancel_rect)
            p.drawPixmap(self._cancel_rect.adjusted(3, 3, -3, -3).toRect(), icons.pixmap("close", "#FFFFFF", 14))

    def mousePressEvent(self, e):
        if self._progress is not None and self._cancel_rect.contains(QPointF(e.position())):
            self.hide()
            if self.on_cancel is not None:
                self.on_cancel()


class Countdown(QWidget):
    """Big translucent number counting down over a region, then emits finished."""

    finished = Signal()

    def __init__(self, seconds: int, region: QRect):
        super().__init__(None)
        make_overlay_window(self)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self._n = seconds
        self.setFixedSize(150, 150)
        c = region.center()
        self.move(c.x() - 75, c.y() - 75)
        self._timer = QTimer(self, interval=1000, timeout=self._tick)

    def start(self):
        if self._n <= 0:
            QTimer.singleShot(0, self.finished.emit)
            return
        self.show()
        macos.float_window(self, "screensaver", exclude_from_capture=True)
        self._timer.start()

    def cancel(self):
        self._timer.stop()
        self.close()

    def _tick(self):
        self._n -= 1
        if self._n <= 0:
            self._timer.stop()
            self.close()
            # let the window disappear from screen before anybody captures
            QTimer.singleShot(250, self.finished.emit)
        else:
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        paint_glass(p, QRectF(self.rect()).adjusted(2, 2, -2, -2), 32)
        p.setPen(QColor("white"))
        f = QFont()
        f.setPointSize(72)
        f.setWeight(QFont.Bold)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignCenter, str(self._n))
