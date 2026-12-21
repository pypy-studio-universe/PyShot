"""Scrolling capture: grab a region repeatedly while the user scrolls, then stitch the frames."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from . import macos
from .capture import CaptureError, grab_rect
from .widgets import PillButton, make_overlay_window, paint_glass


# ---------------------------------------------------------------- stitching (pure numpy, unit-tested)

def qimage_to_array(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)
    return buf[:, : w * 3].reshape(h, w, 3).copy()


def array_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr[:, :, :3])
    h, w, _ = arr.shape
    return QImage(arr.data, w, h, w * 3, QImage.Format_RGB888).copy()


class Stitcher:
    """Incrementally joins vertically-scrolled frames of the same region.

    Each frame is reduced to a per-row signature (grayscale means over column bins). Static bands
    at the top/bottom (sticky headers/footers) are detected and excluded, then the vertical
    shift that best aligns the previous frame with the new one is searched exhaustively.
    """

    BINS = 48
    TOL = 6.0           # max per-bin difference (0-255) for two rows to be "equal"
    MAX_MISMATCH = 0.08  # fraction of overlapping rows allowed to differ
    MIN_OVERLAP = 24     # rows

    def __init__(self):
        self.first: np.ndarray | None = None
        self.last: np.ndarray | None = None
        self.prev_sig: np.ndarray | None = None
        self.parts: list[np.ndarray] = []
        self.footer = 0
        self.skipped = 0

    def _sig(self, frame: np.ndarray) -> np.ndarray:
        gray = frame[:, :, :3].astype(np.float32).mean(axis=2)
        h, w = gray.shape
        bins = min(self.BINS, w)
        cut = w - (w % bins)
        return gray[:, :cut].reshape(h, bins, cut // bins).mean(axis=2)

    @property
    def height(self) -> int:
        if self.first is None:
            return 0
        return self.first.shape[0] + sum(p.shape[0] for p in self.parts)

    def add(self, frame: np.ndarray) -> str:
        """Returns 'first', 'same', 'added' or 'lost' (no overlap found — scrolled too fast)."""
        sig = self._sig(frame)
        if self.first is None:
            self.first = frame
            self.last = frame
            self.prev_sig = sig
            return "first"
        prev = self.prev_sig
        if prev.shape != sig.shape:
            return "lost"
        h = sig.shape[0]
        equal = np.all(np.abs(prev - sig) <= self.TOL, axis=1)
        if equal.mean() > 0.995:
            return "same"
        top = int(np.argmin(equal)) if not equal.all() else h
        bot = int(np.argmin(equal[::-1])) if not equal.all() else h
        top, bot = min(top, h // 3), min(bot, h // 3)
        a, b = prev[top:h - bot], sig[top:h - bot]
        m = a.shape[0]
        best_s, best_cost = None, 1.0
        for s in range(1, m - self.MIN_OVERLAP):
            diff = np.abs(a[s:] - b[: m - s]) > self.TOL
            cost = diff.any(axis=1).mean()
            if cost < best_cost:
                best_s, best_cost = s, cost
                if cost == 0.0:
                    break
        if best_s is None or best_cost > self.MAX_MISMATCH:
            self.skipped += 1
            return "lost"
        if not self.parts:
            self.footer = bot  # fixed from now on, so every slice continues where the last one ended
        f = self.footer
        new_rows = frame[max(0, h - f - best_s): h - f]
        if new_rows.shape[0]:
            self.parts.append(new_rows)
        self.last = frame
        self.prev_sig = sig
        return "added"

    def result(self) -> np.ndarray | None:
        if self.first is None:
            return None
        if not self.parts:
            return self.first
        h = self.first.shape[0]
        f = self.footer
        pieces = [self.first[: h - f], *self.parts]
        if f:
            pieces.append(self.last[h - f:])
        return np.vstack(pieces)


# ---------------------------------------------------------------- capture loop + UI

class _Grabber(QThread):
    frame = Signal(object)
    failed = Signal(str)

    def __init__(self, rect: QRect):
        super().__init__()
        self.rect = rect
        self.running = True

    def run(self):
        while self.running:
            try:
                img = grab_rect(self.rect)
            except CaptureError as exc:
                self.failed.emit(str(exc))
                return
            if not img.isNull():
                self.frame.emit(qimage_to_array(img))
            self.msleep(120)


class RegionFrame(QWidget):
    """Click-through frame drawn just outside a region (+ optional dim of the rest of the screen)."""

    def __init__(self, region: QRect, screen, dim: bool = True, color: str = "#FFFFFF"):
        super().__init__(None)
        make_overlay_window(self)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.region = region
        self.dim = dim
        self.color = QColor(color)
        self.setGeometry(screen.geometry())

    def set_color(self, color: str):
        self.color = QColor(color)
        self.update()

    def set_region(self, region: QRect):
        self.region = region
        self.update()

    def show_frame(self):
        self.show()
        macos.float_window(self, "status", exclude_from_capture=True, shadow=False)
        macos.set_click_through(self, True)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        local = QRectF(self.region.translated(-self.geometry().topLeft()))
        if self.dim:
            path = QPainterPath()
            path.addRect(QRectF(self.rect()))
            hole = QPainterPath()
            hole.addRect(local.adjusted(-3, -3, 3, 3))
            p.fillPath(path.subtracted(hole), QColor(0, 0, 0, 90))
        p.setPen(QPen(self.color, 2, Qt.DashLine))
        p.setBrush(Qt.NoBrush)
        p.drawRect(local.adjusted(-2, -2, 2, 2))


class ScrollPanel(QWidget):
    start_clicked = Signal()
    done_clicked = Signal()
    cancel_clicked = Signal()

    def __init__(self):
        super().__init__(None)
        make_overlay_window(self)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 10, 10)
        lay.setSpacing(8)
        self.label = QLabel("Click Start, then scroll slowly")
        self.label.setStyleSheet("color: white; font-weight: 600;")
        lay.addWidget(self.label)
        self.start_btn = PillButton("Start", primary=True)
        self.done_btn = PillButton("Done", primary=True)
        self.cancel_btn = PillButton("Cancel")
        self.done_btn.hide()
        for b in (self.start_btn, self.done_btn, self.cancel_btn):
            lay.addWidget(b)
        self.start_btn.clicked.connect(self.start_clicked)
        self.done_btn.clicked.connect(self.done_clicked)
        self.cancel_btn.clicked.connect(self.cancel_clicked)

    def paintEvent(self, _):
        p = QPainter(self)
        paint_glass(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), 14)


class ScrollCapture:
    """Controller: region → Start → frames while scrolling → Done → stitched image."""

    def __init__(self, region: QRect, screen, on_done, on_error):
        self.region, self.screen = region, screen
        self.on_done, self.on_error = on_done, on_error
        self.stitcher = Stitcher()
        self.frame = RegionFrame(region, screen)
        self.panel = ScrollPanel()
        self.grabber: _Grabber | None = None
        self.panel.start_clicked.connect(self.start)
        self.panel.done_clicked.connect(self.done)
        self.panel.cancel_clicked.connect(self.cancel)

    def show(self):
        self.frame.show_frame()
        self.panel.adjustSize()
        geo = self.screen.availableGeometry()
        x = self.region.center().x() - self.panel.width() // 2
        y = self.region.bottom() + 14
        if y + self.panel.height() > geo.bottom():
            y = self.region.top() - self.panel.height() - 14
        if y < geo.top():
            y = self.region.bottom() - self.panel.height() - 14
        x = max(geo.left() + 8, min(x, geo.right() - self.panel.width() - 8))
        self.panel.move(x, y)
        self.panel.show()
        macos.float_window(self.panel, "popup", exclude_from_capture=True)
        macos.activate_app()

    def start(self):
        self.panel.start_btn.hide()
        self.panel.done_btn.show()
        self.panel.label.setText("Scroll down slowly…")
        self.frame.set_color("#FF453A")
        self.grabber = _Grabber(self.region)
        self.grabber.frame.connect(self._on_frame)
        self.grabber.failed.connect(self._on_failed)
        self.grabber.start()

    def _on_frame(self, arr):
        state = self.stitcher.add(arr)
        if state == "lost":
            self.panel.label.setText("Too fast — scroll back up a little")
        else:
            dpr = arr.shape[1] / max(1, self.region.width())
            self.panel.label.setText(f"Captured {int(self.stitcher.height / dpr)} pt — keep scrolling")

    def _stop(self):
        if self.grabber is not None:
            self.grabber.running = False
            self.grabber.wait(3000)
            self.grabber = None
        self.frame.close()
        self.panel.close()

    def _on_failed(self, msg):
        self._stop()
        self.on_error(msg)

    def done(self):
        self._stop()
        arr = self.stitcher.result()
        if arr is None:
            self.on_error("Nothing was captured")
            return
        dpr = arr.shape[1] / max(1, self.region.width())
        QTimer.singleShot(0, lambda: self.on_done(array_to_qimage(arr), dpr, self.screen))

    def cancel(self):
        self._stop()
