"""Markup editor popovers (colors, line style, text style), signatures, and shared dark styling."""
from __future__ import annotations

import json

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QDialog, QFontComboBox, QGridLayout, QHBoxLayout, QLabel,
                               QMenu, QPushButton, QSpinBox, QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from . import icons
from .config import APP_SUPPORT, ensure_dirs

PALETTE = [("Black", "#000000"), ("Gray", "#8E8E93"), ("White", "#FFFFFF"), ("Red", "#FF3B30"),
           ("Orange", "#FF9500"), ("Yellow", "#FFCC00"), ("Green", "#34C759"), ("Mint", "#00C7BE"),
           ("Blue", "#007AFF"), ("Indigo", "#5856D6"), ("Purple", "#AF52DE"), ("Pink", "#FF2D55"),
           ("Brown", "#A2845E")]

TOOLBAR_QSS = """
QToolButton { background: transparent; border: none; border-radius: 9px; color: #E5E5EA; }
QToolButton:hover { background: rgba(255,255,255,0.09); }
QToolButton:checked { background: rgba(255,255,255,0.18); }
QToolButton:pressed { background: rgba(255,255,255,0.24); }
QToolButton:disabled { background: transparent; }
QToolButton::menu-indicator { image: none; width: 0px; }
QPushButton#done { background: rgba(255,255,255,0.07); border: 1px solid rgba(255,255,255,0.16);
    border-radius: 9px; color: #E5E5EA; font-size: 15px; padding: 5px 15px; }
QPushButton#done:hover { background: rgba(255,255,255,0.14); }
QFrame#sep { background: rgba(255,255,255,0.16); }
"""

POPOVER_QSS = """
QWidget { color: #E5E5EA; font-size: 13px; }
QMenu { background: rgba(44,44,48,0.98); border: 1px solid rgba(255,255,255,0.12); border-radius: 12px;
        padding: 6px; }
QMenu::item { padding: 6px 22px 6px 12px; border-radius: 6px; }
QMenu::item:selected { background: #0A84FF; color: white; }
QMenu::item:disabled { color: rgba(235,235,245,0.4); }
QMenu::separator { height: 1px; background: rgba(255,255,255,0.12); margin: 5px 8px; }
QMenu::icon { padding-left: 6px; }
QToolButton { background: transparent; border: none; border-radius: 6px; padding: 2px; }
QToolButton:hover { background: rgba(255,255,255,0.10); }
QToolButton:checked { background: rgba(10,132,255,0.85); }
QPushButton { background: rgba(255,255,255,0.10); border: none; border-radius: 6px; padding: 4px 10px; }
QPushButton:hover { background: rgba(255,255,255,0.18); }
QFontComboBox, QSpinBox { background: rgba(255,255,255,0.08); border: 1px solid rgba(255,255,255,0.14);
    border-radius: 6px; padding: 2px 6px; }
QLabel#title { color: rgba(235,235,245,0.6); font-size: 11px; }
"""


def dark_menu(parent=None) -> QMenu:
    m = QMenu(parent)
    m.setWindowFlags(m.windowFlags() | Qt.FramelessWindowHint)
    m.setAttribute(Qt.WA_TranslucentBackground)
    m.setStyleSheet(POPOVER_QSS)
    return m


def popover(anchor: QToolButton, content: QWidget) -> QMenu:
    """Show `content` in a dark rounded popover under `anchor`. Returns the menu (call .close() to dismiss)."""
    m = dark_menu(anchor)
    act = QWidgetAction(m)
    content.setStyleSheet(POPOVER_QSS)
    act.setDefaultWidget(content)
    m.addAction(act)
    content._menu = m
    m.popup(anchor.mapToGlobal(anchor.rect().bottomLeft() + QPoint(0, 6)))
    return m


def swatch_pixmap(color: QColor | None, size: int = 22, selected: bool = False, square: bool = False) -> QPixmap:
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r = QRectF(2, 2, size - 4, size - 4)
    path = QPainterPath()
    if square:
        path.addRoundedRect(r, 4, 4)
    else:
        path.addEllipse(r)
    if color is None:
        p.fillPath(path, QColor("white"))
        p.setPen(QPen(QColor("#FF3B30"), 2))
        p.drawLine(QPointF(r.right() - 2, r.top() + 2), QPointF(r.left() + 2, r.bottom() - 2))
    else:
        p.fillPath(path, color)
    p.setPen(QPen(QColor(255, 255, 255, 230) if selected else QColor(255, 255, 255, 70), 2 if selected else 1))
    p.setBrush(Qt.NoBrush)
    p.drawPath(path)
    p.end()
    return pm


def border_icon(color: QColor | None) -> QIcon:
    """Toolbar icon for Border Color: a rounded square outline in the current color."""
    dpr, s = 2, 22
    pm = QPixmap(s * dpr, s * dpr)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QPen(QColor(120, 120, 126), 1))
    p.setBrush(QColor(255, 255, 255, 30))
    p.drawRoundedRect(QRectF(1.5, 1.5, s - 3, s - 3), 5, 5)
    if color is None:
        p.setPen(QPen(QColor("#FF3B30"), 1.6))
        p.drawLine(QPointF(s - 5, 5), QPointF(5, s - 5))
    else:
        p.setPen(QPen(color, 2.6))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(QRectF(6, 6, s - 12, s - 12), 2.5, 2.5)
    p.end()
    return icons.with_chevron(pm)


def fill_icon(color: QColor | None) -> QIcon:
    """Toolbar icon for Fill Color: a filled square, or white with a red slash for 'no fill'."""
    return icons.with_chevron(swatch_pixmap(color, 22, square=True))


class ColorPopover(QWidget):
    picked = Signal(object)   # QColor or None

    def __init__(self, current: QColor | None, allow_none: bool = False, title: str = ""):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        if title:
            t = QLabel(title)
            t.setObjectName("title")
            lay.addWidget(t)
        grid = QGridLayout()
        grid.setSpacing(4)
        entries = ([("No Color", None)] if allow_none else []) + [(n, QColor(h)) for n, h in PALETTE]
        for i, (name, col) in enumerate(entries):
            b = QToolButton()
            sel = (col is None and current is None) or (col is not None and current is not None
                                                        and col.rgb() == current.rgb())
            b.setIcon(QIcon(swatch_pixmap(col, 24, sel)))
            b.setIconSize(QSize(24, 24))
            b.setFixedSize(30, 30)
            b.setToolTip(name)
            b.clicked.connect(lambda _=False, c=col: self._pick(c))
            grid.addWidget(b, i // 7, i % 7)
        lay.addLayout(grid)
        more = QPushButton("Show Colors…")
        more.clicked.connect(self._more)
        lay.addWidget(more)
        self._current = current

    def _pick(self, c):
        self.picked.emit(c)
        if getattr(self, "_menu", None):
            self._menu.close()

    def _more(self):
        menu = getattr(self, "_menu", None)
        if menu:
            menu.close()
        c = QColorDialog.getColor(self._current or QColor("#FF3B30"), None, "Colors",
                                  QColorDialog.ShowAlphaChannel)
        if c.isValid():
            self.picked.emit(c)


class LineStylePopover(QWidget):
    width_picked = Signal(float)
    dash_picked = Signal(str)
    shadow_toggled = Signal(bool)

    WIDTHS = (1, 2, 3, 5, 8, 12)

    def __init__(self, width: float, dash: str, shadow: bool):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(2)
        t = QLabel("Line Weight")
        t.setObjectName("title")
        lay.addWidget(t)
        for w in self.WIDTHS:
            b = QToolButton()
            b.setCheckable(True)
            b.setChecked(abs(w - width) < 0.01)
            b.setIcon(QIcon(self._line_pm(w, "solid")))
            b.setIconSize(QSize(150, 18))
            b.setFixedSize(160, 24)
            b.clicked.connect(lambda _=False, w=w: self._width(w))
            lay.addWidget(b)
        t = QLabel("Line Style")
        t.setObjectName("title")
        lay.addWidget(t)
        row = QHBoxLayout()
        for d in ("solid", "dash", "dot"):
            b = QToolButton()
            b.setCheckable(True)
            b.setChecked(d == dash)
            b.setIcon(QIcon(self._line_pm(3, d, 44)))
            b.setIconSize(QSize(44, 18))
            b.setFixedSize(50, 24)
            b.setToolTip(d.title())
            b.clicked.connect(lambda _=False, d=d: self._dash(d))
            row.addWidget(b)
        lay.addLayout(row)
        sh = QCheckBox("Shadow")
        sh.setChecked(shadow)
        sh.toggled.connect(self._shadow)
        lay.addWidget(sh)

    @staticmethod
    def _line_pm(w, dash, length=150):
        from .markup_items import DASHES
        dpr = 2
        pm = QPixmap(length * dpr, 18 * dpr)
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#E5E5EA"), w, DASHES[dash], Qt.RoundCap))
        p.drawLine(QPointF(8, 9), QPointF(length - 8, 9))
        p.end()
        return pm

    def _close(self):
        if getattr(self, "_menu", None):
            self._menu.close()

    def _width(self, w):
        self.width_picked.emit(float(w))
        self._close()

    def _dash(self, d):
        self.dash_picked.emit(d)
        self._close()

    def _shadow(self, on):
        self.shadow_toggled.emit(bool(on))


class TextStylePopover(QWidget):
    changed = Signal(dict)

    def __init__(self, style: dict):
        super().__init__()
        self.style = dict(style)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(8)
        row = QHBoxLayout()
        self.font_box = QFontComboBox()
        self.font_box.setCurrentFont(QFont(self.style["family"]))
        self.font_box.setFixedWidth(180)
        self.font_box.currentFontChanged.connect(lambda f: self._set("family", f.family()))
        self.size_box = QSpinBox()
        self.size_box.setRange(6, 200)
        self.size_box.setValue(int(self.style["size"]))
        self.size_box.setSuffix(" pt")
        self.size_box.valueChanged.connect(lambda v: self._set("size", float(v)))
        row.addWidget(self.font_box)
        row.addWidget(self.size_box)
        lay.addLayout(row)
        colors = QHBoxLayout()
        colors.setSpacing(2)
        for name, h in PALETTE:
            b = QToolButton()
            b.setIcon(QIcon(swatch_pixmap(QColor(h), 18, QColor(h).rgb() == QColor(self.style["color"]).rgb())))
            b.setIconSize(QSize(18, 18))
            b.setFixedSize(22, 22)
            b.setToolTip(name)
            b.clicked.connect(lambda _=False, c=h: self._set("color", QColor(c)))
            colors.addWidget(b)
        lay.addLayout(colors)
        fmt = QHBoxLayout()
        for key, icon_name in (("bold", "bold"), ("italic", "italic"), ("underline", "underline")):
            b = QToolButton()
            b.setCheckable(True)
            b.setChecked(bool(self.style[key]))
            b.setIcon(icons.sf(icon_name, "#E5E5EA", 18))
            b.setFixedSize(30, 26)
            b.toggled.connect(lambda on, k=key: self._set(k, on))
            fmt.addWidget(b)
        fmt.addSpacing(10)
        self.align_buttons = {}
        for a in ("left", "center", "right"):
            b = QToolButton()
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setChecked(self.style["align"] == a)
            b.setIcon(icons.sf(f"align_{a}", "#E5E5EA", 18))
            b.setFixedSize(30, 26)
            b.clicked.connect(lambda _=False, a=a: self._set("align", a))
            fmt.addWidget(b)
        fmt.addStretch(1)
        lay.addLayout(fmt)
        outline = QCheckBox("Outlined text")
        outline.setChecked(bool(self.style.get("outline")))
        outline.toggled.connect(lambda on: self._set("outline", on))
        lay.addWidget(outline)

    def _set(self, key, value):
        self.style[key] = value
        self.changed.emit({key: value})


# ---------------------------------------------------------------- signatures

SIGNATURES_FILE = APP_SUPPORT / "signatures.json"


def load_signatures() -> list[dict]:
    try:
        data = json.loads(SIGNATURES_FILE.read_text())
        return [s for s in data if s.get("strokes")]
    except (OSError, ValueError):
        return []


def save_signatures(sigs: list[dict]) -> None:
    ensure_dirs()
    SIGNATURES_FILE.write_text(json.dumps(sigs))


def normalize_strokes(strokes: list[list[QPointF]]) -> tuple[list, float] | None:
    pts = [p for s in strokes for p in s]
    if len(pts) < 2:
        return None
    xs, ys = [p.x() for p in pts], [p.y() for p in pts]
    x0, y0 = min(xs), min(ys)
    w, h = max(max(xs) - x0, 1.0), max(max(ys) - y0, 1.0)
    norm = [[[round((p.x() - x0) / w, 4), round((p.y() - y0) / h, 4)] for p in s] for s in strokes if len(s) > 1]
    return norm, w / h


def signature_pixmap(sig: dict, color: QColor, w: int = 120, h: int = 40) -> QPixmap:
    dpr = 2
    pm = QPixmap(w * dpr, h * dpr)
    pm.fill(Qt.transparent)
    pm.setDevicePixelRatio(dpr)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    aspect = sig.get("aspect", 3.0)
    tw = min(w - 4, (h - 4) * aspect)
    th = tw / aspect
    r = QRectF((w - tw) / 2, (h - th) / 2, tw, th)
    p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    for stroke in sig["strokes"]:
        path = QPainterPath(QPointF(r.left() + stroke[0][0] * r.width(), r.top() + stroke[0][1] * r.height()))
        for x, y in stroke[1:]:
            path.lineTo(r.left() + x * r.width(), r.top() + y * r.height())
        p.drawPath(path)
    p.end()
    return pm


class _SignPad(QWidget):
    def __init__(self):
        super().__init__()
        self.strokes: list[list[QPointF]] = []
        self.setFixedSize(520, 200)
        self.setCursor(Qt.CrossCursor)

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])
        self.update()

    def mouseMoveEvent(self, e):
        if self.strokes and e.buttons() & Qt.LeftButton:
            self.strokes[-1].append(e.position())
            self.update()

    def clear(self):
        self.strokes.clear()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        p.fillPath(path, QColor("white"))
        p.setPen(QPen(QColor(0, 0, 0, 60), 1))
        p.drawLine(QPointF(40, self.height() - 50), QPointF(self.width() - 40, self.height() - 50))
        if not self.strokes:
            p.setPen(QColor(0, 0, 0, 110))
            p.drawText(QRectF(self.rect()).adjusted(0, 0, 0, -70), Qt.AlignCenter,
                       "Sign your name with the trackpad or mouse")
        p.setPen(QPen(QColor("#111111"), 2.4, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for s in self.strokes:
            if len(s) > 1:
                sp = QPainterPath(s[0])
                for q in s[1:]:
                    sp.lineTo(q)
                p.drawPath(sp)


class SignatureDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create Signature")
        self.setStyleSheet("QDialog { background: #2C2C30; } QLabel { color: #E5E5EA; }" + POPOVER_QSS)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.addWidget(QLabel("Draw your signature, then click Done."))
        self.pad = _SignPad()
        lay.addWidget(self.pad)
        row = QHBoxLayout()
        clear = QPushButton("Clear")
        clear.clicked.connect(self.pad.clear)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        done = QPushButton("Done")
        done.setDefault(True)
        done.setStyleSheet("background: #0A84FF; color: white; font-weight: 600;")
        done.clicked.connect(self.accept)
        row.addWidget(clear)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(done)
        lay.addLayout(row)

    def result_signature(self) -> dict | None:
        norm = normalize_strokes(self.pad.strokes)
        if not norm:
            return None
        strokes, aspect = norm
        return {"strokes": strokes, "aspect": aspect}


class SignPopover(QWidget):
    """Saved signatures + Create / Clear, like the Markup 'Sign' menu."""

    chosen = Signal(dict)
    create = Signal()
    clear_all = Signal()

    def __init__(self, sigs: list[dict]):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(4)
        for sig in sigs:
            b = QToolButton()
            b.setIcon(QIcon(signature_pixmap(sig, QColor("#E5E5EA"), 170, 48)))
            b.setIconSize(QSize(170, 48))
            b.setFixedSize(186, 56)
            b.clicked.connect(lambda _=False, s=sig: self._emit(self.chosen, s))
            lay.addWidget(b)
        if not sigs:
            t = QLabel("No signatures yet")
            t.setObjectName("title")
            lay.addWidget(t)
        make = QPushButton("Create Signature…")
        make.clicked.connect(lambda: self._emit(self.create))
        lay.addWidget(make)
        if sigs:
            clear = QPushButton("Delete All Signatures")
            clear.clicked.connect(lambda: self._emit(self.clear_all))
            lay.addWidget(clear)

    def _emit(self, signal, *args):
        menu = getattr(self, "_menu", None)
        if menu:
            menu.close()
        signal.emit(*args)
