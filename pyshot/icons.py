"""Vector icons painted in code (24×24 design grid), so PyShot ships no image assets."""
from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

ACCENT = "#4F7CFF"
PY_YELLOW = "#FFD43B"


def _pen(color, w=1.8):
    pen = QPen(QColor(color), w)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    return pen


def _arrow_head(p: QPainter, tip: QPointF, angle: float, size: float):
    a1, a2 = angle + math.radians(150), angle - math.radians(150)
    poly = QPolygonF([tip,
                      QPointF(tip.x() + size * math.cos(a1), tip.y() + size * math.sin(a1)),
                      QPointF(tip.x() + size * math.cos(a2), tip.y() + size * math.sin(a2))])
    p.drawPolygon(poly)


def paint_icon(p: QPainter, name: str, color: str) -> None:  # noqa: C901 - a big switch is clearest
    c = QColor(color)
    p.setPen(_pen(c))
    p.setBrush(Qt.NoBrush)
    if name == "select":
        path = QPainterPath(QPointF(6, 4))
        for x, y in [(6, 19), (10, 15), (13, 21), (15.5, 20), (12.5, 14), (18, 14)]:
            path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "crop":
        p.drawPolyline(QPolygonF([QPointF(7, 3), QPointF(7, 17), QPointF(21, 17)]))
        p.drawPolyline(QPolygonF([QPointF(3, 7), QPointF(17, 7), QPointF(17, 21)]))
    elif name == "rect":
        p.drawRoundedRect(QRectF(4, 6, 16, 12), 2, 2)
    elif name == "filled":
        p.setBrush(c)
        p.drawRoundedRect(QRectF(4, 6, 16, 12), 2, 2)
    elif name == "ellipse":
        p.drawEllipse(QRectF(4, 5, 16, 14))
    elif name == "line":
        p.drawLine(QPointF(5, 19), QPointF(19, 5))
    elif name == "arrow":
        p.drawLine(QPointF(5, 19), QPointF(17, 7))
        p.setBrush(c)
        _arrow_head(p, QPointF(19, 5), math.atan2(-14, 14), 7)
    elif name == "text":
        f = QFont("Helvetica Neue", 17, QFont.Bold)
        p.setFont(f)
        p.drawText(QRectF(0, 0, 24, 24), Qt.AlignCenter, "A")
    elif name == "pixelate":
        p.setPen(Qt.NoPen)
        for i in range(4):
            for j in range(4):
                if (i + j) % 2 == 0:
                    p.setBrush(c)
                else:
                    cc = QColor(c)
                    cc.setAlphaF(0.35)
                    p.setBrush(cc)
                p.drawRect(QRectF(4 + i * 4, 4 + j * 4, 4, 4))
    elif name == "spotlight":
        dim = QColor(c)
        dim.setAlphaF(0.35)
        path = QPainterPath()
        path.addRoundedRect(QRectF(3, 4, 18, 16), 2, 2)
        hole = QPainterPath()
        hole.addRoundedRect(QRectF(8, 8.5, 8, 7), 1.5, 1.5)
        p.fillPath(path.subtracted(hole), dim)
        p.drawRoundedRect(QRectF(8, 8.5, 8, 7), 1.5, 1.5)
    elif name == "counter":
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(3.5, 3.5, 17, 17))
        p.setPen(QColor("#111"))
        p.setFont(QFont("Helvetica Neue", 11, QFont.Bold))
        p.drawText(QRectF(3.5, 3.5, 17, 17), Qt.AlignCenter, "1")
    elif name == "pen":
        path = QPainterPath(QPointF(4, 17))
        path.cubicTo(7, 9, 10, 21, 13, 12)
        path.cubicTo(15, 7, 18, 9, 20, 6)
        p.drawPath(path)
    elif name == "highlighter":
        p.drawPolygon(QPolygonF([QPointF(14, 4), QPointF(20, 10), QPointF(11, 19), QPointF(5, 13)]))
        hl = QColor(PY_YELLOW)
        p.setPen(_pen(hl, 2.6))
        p.drawLine(QPointF(4, 21), QPointF(12, 21))
    elif name == "undo":
        path = QPainterPath(QPointF(19, 18))
        path.cubicTo(19, 10, 13, 8, 6, 9)
        p.drawPath(path)
        p.drawPolyline(QPolygonF([QPointF(9, 5), QPointF(5.5, 9), QPointF(9, 13)]))
    elif name == "redo":
        path = QPainterPath(QPointF(5, 18))
        path.cubicTo(5, 10, 11, 8, 18, 9)
        p.drawPath(path)
        p.drawPolyline(QPolygonF([QPointF(15, 5), QPointF(18.5, 9), QPointF(15, 13)]))
    elif name == "pin":
        p.save()
        p.translate(12, 12)
        p.rotate(45)
        p.drawRoundedRect(QRectF(-4, -9, 8, 9), 1.5, 1.5)
        p.drawLine(QPointF(-6.5, 0), QPointF(6.5, 0))
        p.drawLine(QPointF(0, 0), QPointF(0, 8))
        p.restore()
    elif name == "copy":
        p.drawRoundedRect(QRectF(8, 8, 12, 13), 2, 2)
        p.drawPolyline(QPolygonF([QPointF(5, 16), QPointF(4, 16), QPointF(4, 4), QPointF(15, 4), QPointF(15, 5)]))
    elif name == "alert":
        p.drawPolygon(QPolygonF([QPointF(12, 4), QPointF(21, 19.5), QPointF(3, 19.5)]))
        p.drawLine(QPointF(12, 10), QPointF(12, 14))
        p.drawPoint(QPointF(12, 16.8))
    elif name == "cloud":
        path = QPainterPath(QPointF(7, 18))
        path.cubicTo(2, 18, 2, 11, 7, 11)
        path.cubicTo(7.5, 5.5, 15.5, 5, 16.5, 10.5)
        path.cubicTo(21.5, 10.5, 22, 18, 17, 18)
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(12, 16), QPointF(12, 11.5))
        p.drawPolyline(QPolygonF([QPointF(10, 13.5), QPointF(12, 11.5), QPointF(14, 13.5)]))
    elif name == "save":
        p.drawLine(QPointF(12, 4), QPointF(12, 15))
        p.drawPolyline(QPolygonF([QPointF(7.5, 10.5), QPointF(12, 15), QPointF(16.5, 10.5)]))
        p.drawPolyline(QPolygonF([QPointF(4, 15), QPointF(4, 20), QPointF(20, 20), QPointF(20, 15)]))
    elif name == "close":
        p.drawLine(QPointF(7, 7), QPointF(17, 17))
        p.drawLine(QPointF(17, 7), QPointF(7, 17))
    elif name == "edit":
        p.drawPolygon(QPolygonF([QPointF(15.5, 4.5), QPointF(19.5, 8.5), QPointF(9, 19), QPointF(4.5, 19.5),
                                 QPointF(5, 15)]))
    elif name == "trim":
        p.drawRoundedRect(QRectF(3, 7, 18, 10), 2, 2)
        p.setPen(_pen(PY_YELLOW, 2.6))
        p.drawLine(QPointF(6, 6), QPointF(6, 18))
        p.drawLine(QPointF(18, 6), QPointF(18, 18))
    elif name == "mic":
        p.drawRoundedRect(QRectF(9, 3, 6, 11), 3, 3)
        path = QPainterPath(QPointF(6, 11))
        path.cubicTo(6, 18.5, 18, 18.5, 18, 11)
        p.drawPath(path)
        p.drawLine(QPointF(12, 17), QPointF(12, 21))
    elif name == "mic_off":
        paint_icon(p, "mic", color)
        p.setPen(_pen(c))
        p.drawLine(QPointF(4, 4), QPointF(20, 20))
    elif name == "settings":
        for y, x in ((7, 8), (12, 15), (17, 10)):
            p.drawLine(QPointF(4, y), QPointF(20, y))
            p.setBrush(QColor("#2A2A2E"))
            p.drawEllipse(QPointF(x, y), 2.2, 2.2)
            p.setBrush(Qt.NoBrush)
    elif name == "expand":
        p.drawPolyline(QPolygonF([QPointF(14, 4), QPointF(20, 4), QPointF(20, 10)]))
        p.drawPolyline(QPolygonF([QPointF(10, 20), QPointF(4, 20), QPointF(4, 14)]))
        p.drawLine(QPointF(20, 4), QPointF(14, 10))
        p.drawLine(QPointF(4, 20), QPointF(10, 14))
    elif name == "play":
        p.setBrush(c)
        p.drawPolygon(QPolygonF([QPointF(8, 5), QPointF(19, 12), QPointF(8, 19)]))
    elif name == "pause":
        p.setBrush(c)
        p.drawRect(QRectF(7, 5, 3, 14))
        p.drawRect(QRectF(14, 5, 3, 14))
    elif name == "check":
        p.setPen(_pen(c, 2.6))
        p.drawPolyline(QPolygonF([QPointF(5, 12.5), QPointF(10, 17.5), QPointF(19, 7)]))
    elif name == "folder":
        path = QPainterPath(QPointF(3, 7))
        for x, y in [(3, 19), (21, 19), (21, 9), (12, 9), (10, 6), (3, 6)]:
            path.lineTo(x, y)
        path.closeSubpath()
        p.drawPath(path)
    elif name == "stop":
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(6, 6, 12, 12), 2.5, 2.5)
    elif name == "record":
        p.setBrush(QColor("#FF453A"))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(6, 6, 12, 12))
    elif name == "tray":
        # viewfinder corners + a shutter dot: PyShot's menu-bar glyph (template image)
        p.setPen(_pen(c, 2.0))
        for (x, y, dx, dy) in [(3, 3, 1, 1), (21, 3, -1, 1), (3, 21, 1, -1), (21, 21, -1, -1)]:
            p.drawLine(QPointF(x, y), QPointF(x + 6 * dx, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + 6 * dy))
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(12, 12), 3.6, 3.6)
    elif name == "tray_rec":
        p.setPen(_pen(c, 2.0))
        p.drawEllipse(QPointF(12, 12), 9, 9)
        p.setBrush(c)
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(8, 8, 8, 8), 1.5, 1.5)
    else:
        p.drawEllipse(QRectF(5, 5, 14, 14))


@lru_cache(maxsize=512)
def pixmap(name: str, color: str = "#ECECEF", size: int = 20, dpr: float = 2.0) -> QPixmap:
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.TextAntialiasing)
    p.scale(size * dpr / 24.0, size * dpr / 24.0)
    paint_icon(p, name, color)
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str = "#ECECEF", size: int = 20) -> QIcon:
    return QIcon(pixmap(name, color, size))


def tray_icon(recording: bool = False) -> QIcon:
    """Menu-bar icon: the PyShot mark as a template image (follows the light/dark menu bar)."""
    if recording:
        return QIcon(pixmap("tray_rec", "#000000", 18))
    from . import logo
    ic = QIcon(logo.mark_pixmap(18, "#000000", 2.0))
    ic.addPixmap(logo.mark_pixmap(18, "#000000", 1.0))
    ic.setIsMask(True)
    return ic


def app_icon_pixmap(size: int = 512) -> QPixmap:
    """PyShot's app icon: the line mark (vignette corners around hexagon rings) on a white squircle."""
    from . import logo
    return QPixmap.fromImage(logo.app_icon_image(size))


# ---------------------------------------------------------------- SF Symbols (macOS Markup look)

SF = {
    "close_circle": "xmark.circle.fill", "sketch": "pencil.tip", "draw": "scribble.variable",
    "shapes": "square.on.circle", "textbox": "character.textbox", "highlight": "highlighter",
    "sign": "signature", "lineweight": "lineweight", "textstyle": "textformat", "rotate": "rotate.left",
    "crop": "crop", "description": "quote.bubble", "markup": "pencil.tip.crop.circle", "trash": "trash",
    "share": "square.and.arrow.up", "chevron": "chevron.down", "select": "cursorarrow",
    "line": "line.diagonal", "arrow": "arrow.up.right", "rect": "rectangle", "rounded": "app", "oval": "oval",
    "bubble": "bubble.left", "star": "star", "polygon": "pentagon", "loupe": "magnifyingglass.circle",
    "spotlight": "rectangle.inset.filled", "pixelate": "mosaic", "counter": "1.circle",
    "pin": "pin", "copy": "doc.on.doc", "cloud": "icloud.and.arrow.up", "save": "square.and.arrow.down",
    "folder": "folder", "bold": "bold", "italic": "italic", "underline": "underline",
    "align_left": "text.alignleft", "align_center": "text.aligncenter", "align_right": "text.alignright",
    "plus": "plus", "shadow": "shadow", "undo": "arrow.uturn.backward", "redo": "arrow.uturn.forward",
}
_FALLBACK = {
    "close_circle": "close", "sketch": "pen", "draw": "pen", "shapes": "rect", "textbox": "text",
    "highlight": "highlighter", "sign": "pen", "lineweight": "settings", "textstyle": "text", "rotate": "undo",
    "description": "edit", "markup": "edit", "trash": "close", "share": "save", "chevron": "save",
    "rounded": "rect", "oval": "ellipse", "bubble": "rect", "star": "ellipse", "polygon": "ellipse",
    "loupe": "ellipse", "bold": "text", "italic": "text", "underline": "text", "align_left": "settings",
    "align_center": "settings", "align_right": "settings", "plus": "check", "shadow": "filled",
}


@lru_cache(maxsize=512)
def sf_pixmap(name: str, color: str = "#D8D8DD", size: int = 22, weight: float = 0.0) -> QPixmap:
    """System SF Symbol when available (macOS), otherwise PyShot's painted icon."""
    from . import macos
    sym = SF.get(name)
    if sym:
        c = QColor(color)
        png = macos.sf_symbol_png(sym, (c.red(), c.green(), c.blue(), c.alpha()), size * 0.78, size, 2, weight)
        if png:
            pm = QPixmap()
            if pm.loadFromData(png):
                pm.setDevicePixelRatio(2)
                return pm
    return pixmap(_FALLBACK.get(name, name), color, size)


def sf(name: str, color: str = "#D8D8DD", size: int = 22, weight: float = 0.0) -> QIcon:
    return QIcon(sf_pixmap(name, color, size, weight))


def with_chevron(main: QPixmap, color: str = "#A8A8AE") -> QIcon:
    """Icon + small chevron, like the Markup toolbar's dropdown buttons."""
    dpr = main.devicePixelRatio() or 2.0
    w = main.width() / dpr
    h = main.height() / dpr
    out = QPixmap(int((w + 14) * dpr), int(h * dpr))
    out.fill(Qt.transparent)
    out.setDevicePixelRatio(dpr)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.drawPixmap(0, 0, main)
    chev = sf_pixmap("chevron", color, 10, 0.3)
    p.drawPixmap(int(w + 3), int((h - 10) / 2), chev)
    p.end()
    return QIcon(out)
