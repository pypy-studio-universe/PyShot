"""Area selector: a full-screen layer on every display with crosshair, loupe and W × H label."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QWidget

from . import icons, macos
from .capture import grab_screen
from .config import settings

HINTS = {
    "screenshot": "Drag to capture  ·  Space  window  ·  ↩  full screen  ·  Esc  cancel",
    "record": "Drag to choose what to record  ·  ↩  full screen  ·  Esc  cancel",
    "scroll": "Drag over the scrollable content  ·  Esc  cancel",
    "timer": "Drag to choose the area for the self-timer  ·  ↩  full screen  ·  Esc  cancel",
}


class SelectionSession:
    """Runs one selection across all screens.

    on_done(global_rect: QRect, screen, image_or_None, dpr) / on_cancel() / on_window()
    """

    def __init__(self, mode: str, on_done: Callable, on_cancel: Callable | None = None,
                 on_window: Callable | None = None, freeze: bool | None = None):
        self.mode = mode
        self.on_done, self.on_cancel, self.on_window = on_done, on_cancel, on_window
        if freeze is None:
            freeze = mode == "screenshot" and settings().get("advanced/freeze")
        self.freeze = freeze
        self.windows: list[SelectorWindow] = []
        self._closing = False

    def start(self):
        screens = QGuiApplication.screens()
        frozen = [None] * len(screens)
        if self.freeze:
            with ThreadPoolExecutor(max_workers=len(screens)) as pool:
                frozen = list(pool.map(lambda s: grab_screen(s), screens))
        for scr, img in zip(screens, frozen):
            w = SelectorWindow(self, scr, img)
            self.windows.append(w)
            w.show_on_screen()
        under = QGuiApplication.screenAt(QPoint(*_cursor()))
        target = next((w for w in self.windows if w.screen_ref is under), self.windows[0])
        macos.activate_app()
        target.activateWindow()
        target.raise_()
        target.setFocus()

    def _close_all(self):
        self._closing = True
        for w in self.windows:
            w.hide()
            w.deleteLater()
        self.windows.clear()

    def finish(self, win: "SelectorWindow", local: QRect):
        if self._closing:
            return
        geo = win.screen_ref.geometry()
        global_rect = local.translated(geo.topLeft())
        img = None
        dpr = win.screen_ref.devicePixelRatio()
        if win.frozen is not None:
            dpr = win.frozen.width() / max(1, geo.width())
            img = win.frozen.copy(QRect(round(local.x() * dpr), round(local.y() * dpr),
                                        round(local.width() * dpr), round(local.height() * dpr)))
        screen = win.screen_ref
        self._close_all()
        # give the window server a moment to remove our layer before any live capture
        QTimer.singleShot(150, lambda: self.on_done(global_rect, screen, img, dpr))

    def cancel(self):
        if self._closing:
            return
        self._close_all()
        if self.on_cancel:
            QTimer.singleShot(0, self.on_cancel)

    def window_mode(self):
        if self.on_window is None or self._closing:
            return
        self._close_all()
        QTimer.singleShot(150, self.on_window)


def _cursor():
    from PySide6.QtGui import QCursor
    p = QCursor.pos()
    return p.x(), p.y()


class SelectorWindow(QWidget):
    def __init__(self, session: SelectionSession, screen, frozen):
        super().__init__(None)
        self.session = session
        self.screen_ref = screen
        self.frozen = frozen
        self._pix = None
        if frozen is not None:
            self._pix = QPixmap.fromImage(frozen)
            self._pix.setDevicePixelRatio(frozen.width() / max(1, screen.geometry().width()))
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        if frozen is None:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self.setCursor(Qt.CrossCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self.origin: QPoint | None = None
        self.current: QPoint | None = None
        self.mouse = self.mapFromGlobal(QPoint(*_cursor()))
        self.crosshair = settings().get("advanced/crosshair")
        self.magnifier = settings().get("advanced/magnifier") and frozen is not None

    def show_on_screen(self):
        self.setGeometry(self.screen_ref.geometry())
        self.show()
        macos.float_window(self, "screensaver", exclude_from_capture=False, shadow=False)

    # ------------------------------------------------------------ geometry helpers
    def selection(self) -> QRect | None:
        if self.origin is None or self.current is None:
            return None
        return QRect(self.origin, self.current).normalized()

    # ------------------------------------------------------------ events
    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.session.cancel()
            return
        if e.button() == Qt.LeftButton:
            self.origin = e.position().toPoint()
            self.current = self.origin
            self.update()

    def mouseMoveEvent(self, e):
        self.mouse = e.position().toPoint()
        if self.origin is not None:
            pos = self.mouse
            if e.modifiers() & Qt.ShiftModifier:  # square
                dx, dy = pos.x() - self.origin.x(), pos.y() - self.origin.y()
                side = max(abs(dx), abs(dy))
                pos = QPoint(self.origin.x() + (side if dx >= 0 else -side),
                             self.origin.y() + (side if dy >= 0 else -side))
            self.current = pos
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self.origin is None:
            return
        sel = self.selection()
        self.origin = self.current = None
        if sel is not None and sel.width() >= 5 and sel.height() >= 5:
            self.session.finish(self, sel)
        else:
            self.update()

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key_Escape:
            self.session.cancel()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.session.finish(self, QRect(QPoint(0, 0), self.size()))
        elif k == Qt.Key_Space and self.session.mode == "screenshot":
            self.session.window_mode()
        elif k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            from PySide6.QtGui import QCursor
            d = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}[k]
            step = 10 if e.modifiers() & Qt.ShiftModifier else 1
            QCursor.setPos(QCursor.pos() + QPoint(d[0] * step, d[1] * step))

    def enterEvent(self, _):
        self.activateWindow()
        self.setFocus()

    # ------------------------------------------------------------ painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        full = QRectF(self.rect())
        if self._pix is not None:
            p.drawPixmap(0, 0, self._pix)
        sel = self.selection()
        dim = QPainterPath()
        dim.addRect(full)
        if sel is not None:
            hole = QPainterPath()
            hole.addRect(QRectF(sel))
            dim = dim.subtracted(hole)
            p.fillPath(dim, QColor(0, 0, 0, 110))
            p.setPen(QPen(QColor(255, 255, 255, 230), 1))
            p.setBrush(Qt.NoBrush)
            p.drawRect(QRectF(sel).adjusted(-0.5, -0.5, 0.5, 0.5))
            self._draw_size(p, sel)
        else:
            p.fillPath(dim, QColor(0, 0, 0, 35 if self._pix is not None else 70))
            self._draw_hint(p)
        if self.crosshair and self.underMouse():
            self._draw_crosshair(p)
        if self.magnifier and self.underMouse():
            self._draw_loupe(p)

    def _draw_hint(self, p: QPainter):
        text = HINTS.get(self.session.mode, "")
        f = QFont()
        f.setPointSize(13)
        f.setWeight(QFont.Medium)
        p.setFont(f)
        fm = QFontMetrics(f)
        w = fm.horizontalAdvance(text) + 36
        r = QRectF((self.width() - w) / 2, 64, w, 34)
        path = QPainterPath()
        path.addRoundedRect(r, 17, 17)
        p.fillPath(path, QColor(20, 20, 24, 210))
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignCenter, text)

    def _draw_size(self, p: QPainter, sel: QRect):
        text = f"{sel.width()} × {sel.height()}"
        f = QFont()
        f.setPointSize(12)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        fm = QFontMetrics(f)
        w, h = fm.horizontalAdvance(text) + 20, 24
        x = sel.right() - w
        y = sel.bottom() + 8
        if y + h > self.height() - 4:
            y = sel.bottom() - h - 8
        x = max(4, min(x, self.width() - w - 4))
        r = QRectF(x, y, w, h)
        path = QPainterPath()
        path.addRoundedRect(r, 7, 7)
        p.fillPath(path, QColor(icons.ACCENT))
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignCenter, text)

    def _draw_crosshair(self, p: QPainter):
        m = self.mouse
        for color, width in ((QColor(0, 0, 0, 90), 3), (QColor(255, 255, 255, 200), 1)):
            p.setPen(QPen(color, width))
            p.drawLine(QPointF(0, m.y() + 0.5), QPointF(self.width(), m.y() + 0.5))
            p.drawLine(QPointF(m.x() + 0.5, 0), QPointF(m.x() + 0.5, self.height()))

    def _draw_loupe(self, p: QPainter):
        if self.frozen is None:
            return
        dpr = self.frozen.width() / max(1, self.width())
        m = self.mouse
        cells, size = 15, 135
        cx, cy = int(m.x() * dpr), int(m.y() * dpr)
        src = QRect(cx - cells // 2, cy - cells // 2, cells, cells)
        patch = self.frozen.copy(src).scaled(size, size, Qt.IgnoreAspectRatio, Qt.FastTransformation)
        ox = m.x() + 26 if m.x() + 26 + size < self.width() else m.x() - 26 - size
        oy = m.y() + 26 if m.y() + 26 + size + 26 < self.height() else m.y() - 26 - size - 26
        target = QRectF(ox, oy, size, size)
        clip = QPainterPath()
        clip.addRoundedRect(target, 18, 18)
        p.save()
        p.setClipPath(clip)
        p.drawImage(target, patch)
        cell = size / cells
        p.setPen(QPen(QColor(0, 0, 0, 40), 1))
        for i in range(1, cells):
            p.drawLine(QPointF(ox + i * cell, oy), QPointF(ox + i * cell, oy + size))
            p.drawLine(QPointF(ox, oy + i * cell), QPointF(ox + size, oy + i * cell))
        p.setPen(QPen(QColor("white"), 1.5))
        p.drawRect(QRectF(ox + (cells // 2) * cell, oy + (cells // 2) * cell, cell, cell))
        p.restore()
        p.setPen(QPen(QColor(255, 255, 255, 220), 2))
        p.setBrush(Qt.NoBrush)
        p.drawPath(clip)
        color = self.frozen.pixelColor(max(0, min(cx, self.frozen.width() - 1)),
                                       max(0, min(cy, self.frozen.height() - 1)))
        label = f"{m.x()}, {m.y()}   {color.name().upper()}"
        f = QFont()
        f.setPointSize(11)
        f.setWeight(QFont.DemiBold)
        p.setFont(f)
        lr = QRectF(ox, oy + size + 6, size, 22)
        bg = QPainterPath()
        bg.addRoundedRect(lr, 6, 6)
        p.fillPath(bg, QColor(20, 20, 24, 220))
        p.setPen(QColor("white"))
        p.drawText(lr, Qt.AlignCenter, label)
