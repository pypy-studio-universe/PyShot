"""Annotation objects for the Markup editor, their undo commands, and Sketch shape recognition."""
from __future__ import annotations

import math

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen, QPolygonF,
                           QTextOption, QTransform, QUndoCommand)
from PySide6.QtWidgets import (QGraphicsDropShadowEffect, QGraphicsItem, QGraphicsTextItem, QStyle,
                               QStyleOptionGraphicsItem)

Z_BASE, Z_PIXEL, Z_DIM, Z_SPOT = -100, -50, 1, 1.5
SELECT_BLUE = QColor(10, 132, 255)
CLOSED = ("rect", "rounded", "oval", "bubble", "star", "polygon")
SHAPES = ("line", "arrow", *CLOSED)
DASHES = {"solid": Qt.SolidLine, "dash": Qt.DashLine, "dot": Qt.DotLine}


def view_scale(p: QPainter) -> float:
    t = p.worldTransform()
    return math.hypot(t.m11(), t.m12()) or 1.0


def draw_selection(p: QPainter, rect: QRectF, handles: list[QPointF]):
    s = view_scale(p)
    pen = QPen(SELECT_BLUE, 1.0 / s)
    p.setPen(pen)
    p.setBrush(Qt.NoBrush)
    if not handles:
        p.drawRect(rect)
        return
    r = 4.5 / s
    p.setPen(QPen(SELECT_BLUE, 1.4 / s))
    p.setBrush(QColor("white"))
    for h in handles:
        p.drawEllipse(h, r, r)


def shape_path(kind: str, r: QRectF) -> QPainterPath:
    path = QPainterPath()
    if kind == "rect":
        path.addRect(r)
    elif kind == "rounded":
        rad = min(r.width(), r.height()) * 0.18
        path.addRoundedRect(r, rad, rad)
    elif kind == "oval":
        path.addEllipse(r)
    elif kind == "bubble":
        body = QRectF(r.left(), r.top(), r.width(), r.height() * 0.78)
        rad = min(body.width(), body.height()) * 0.3
        path.addRoundedRect(body, rad, rad)
        tail = QPainterPath()
        tail.moveTo(r.left() + r.width() * 0.20, body.bottom() - 2)
        tail.lineTo(r.left() + r.width() * 0.12, r.bottom())
        tail.lineTo(r.left() + r.width() * 0.40, body.bottom() - 2)
        tail.closeSubpath()
        path = path.united(tail)
    elif kind in ("star", "polygon"):
        steps = 10 if kind == "star" else 5
        unit = []
        for i in range(steps):
            a = -math.pi / 2 + i * 2 * math.pi / steps
            k = 1.0 if (kind == "polygon" or i % 2 == 0) else 0.42
            unit.append((k * math.cos(a), k * math.sin(a)))
        x0, x1 = min(u[0] for u in unit), max(u[0] for u in unit)
        y0, y1 = min(u[1] for u in unit), max(u[1] for u in unit)
        pts = [QPointF(r.left() + (x - x0) / (x1 - x0) * r.width(), r.top() + (y - y0) / (y1 - y0) * r.height())
               for x, y in unit]
        path.addPolygon(QPolygonF(pts))
        path.closeSubpath()
    return path


class Annot:
    """Mixin for every editable object: style state, optional drop shadow, resize handles."""

    STYLE_KEYS: tuple[str, ...] = ()
    unit: float = 2.0

    def get_state(self) -> dict:
        out = {}
        for k in self.STYLE_KEYS:
            v = getattr(self, k)
            out[k] = QColor(v) if isinstance(v, QColor) else v
        return out

    def set_state(self, state: dict):
        self.prepareGeometryChange()
        for k, v in state.items():
            if k in self.STYLE_KEYS:
                setattr(self, k, QColor(v) if isinstance(v, QColor) else v)
        self.apply_shadow()
        self.state_changed()
        self.update()

    def state_changed(self):
        pass

    def apply_shadow(self):
        if getattr(self, "shadow", False):
            if not isinstance(self.graphicsEffect(), QGraphicsDropShadowEffect):
                e = QGraphicsDropShadowEffect()
                e.setBlurRadius(10 * self.unit)
                e.setOffset(0, 2.5 * self.unit)
                e.setColor(QColor(0, 0, 0, 130))
                self.setGraphicsEffect(e)
        elif self.graphicsEffect() is not None:
            self.setGraphicsEffect(None)

    # resize support ------------------------------------------------------
    def handles(self) -> list[QPointF]:
        return []

    def move_handle(self, index: int, pos: QPointF, constrain: bool = False):
        pass

    def geometry(self):
        return None

    def set_geometry(self, g):
        pass


class RectGeometry:
    """p1/p2 rectangle with four corner handles."""

    p1: QPointF
    p2: QPointF

    def rect(self) -> QRectF:
        return QRectF(self.p1, self.p2).normalized()

    def handles(self):
        r = self.rect()
        return [r.topLeft(), r.topRight(), r.bottomRight(), r.bottomLeft()]

    def move_handle(self, index, pos, constrain=False):
        corners = self.handles()
        self.prepareGeometryChange()
        self.p1 = QPointF(corners[(index + 2) % 4])
        self.p2 = QPointF(pos)
        if constrain:
            d = self.p2 - self.p1
            s = max(abs(d.x()), abs(d.y()))
            self.p2 = self.p1 + QPointF(math.copysign(s, d.x() or 1), math.copysign(s, d.y() or 1))
        self.update()

    def geometry(self):
        return (QPointF(self.p1), QPointF(self.p2))

    def set_geometry(self, g):
        self.prepareGeometryChange()
        self.p1, self.p2 = QPointF(g[0]), QPointF(g[1])
        self.update()


class ShapeItem(Annot, QGraphicsItem):
    STYLE_KEYS = ("color", "fill", "width", "dash", "shadow")

    def __init__(self, kind: str, start: QPointF, style: dict, unit: float):
        QGraphicsItem.__init__(self)
        self.kind, self.unit = kind, unit
        self.p1 = QPointF(start)
        self.p2 = QPointF(start)
        self.points: list[QPointF] = [QPointF(start)]
        self.color = QColor(style.get("color") or QColor("#FF3B30"))
        self.fill = QColor(style["fill"]) if style.get("fill") is not None and kind in CLOSED else None
        self.width = float(style.get("width", 3)) * unit
        self.dash = style.get("dash", "solid") if kind not in ("pen", "highlighter", "arrow") else "solid"
        self.shadow = bool(style.get("shadow", False))
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)
        self.setCursor(Qt.SizeAllCursor)
        self.apply_shadow()

    # geometry --------------------------------------------------------------
    @property
    def freehand(self) -> bool:
        return self.kind in ("pen", "highlighter")

    def rect(self) -> QRectF:
        return QRectF(self.p1, self.p2).normalized()

    def set_end(self, p: QPointF, constrain: bool = False):
        self.prepareGeometryChange()
        if constrain:
            d = p - self.p1
            if self.kind in ("line", "arrow"):
                ang = round(math.atan2(d.y(), d.x()) / (math.pi / 4)) * (math.pi / 4)
                ln = math.hypot(d.x(), d.y())
                p = self.p1 + QPointF(ln * math.cos(ang), ln * math.sin(ang))
            else:
                s = max(abs(d.x()), abs(d.y()))
                p = self.p1 + QPointF(math.copysign(s, d.x() or 1), math.copysign(s, d.y() or 1))
        self.p2 = QPointF(p)
        self.update()

    def add_point(self, p: QPointF):
        self.prepareGeometryChange()
        self.points.append(QPointF(p))
        self.p2 = QPointF(p)
        self.update()

    def is_trivial(self) -> bool:
        if self.freehand:
            return len(self.points) < 2
        return QLineF(self.p1, self.p2).length() < 4

    def handles(self):
        if self.freehand:
            return []
        if self.kind in ("line", "arrow"):
            return [QPointF(self.p1), QPointF(self.p2)]
        return RectGeometry.handles(self)

    def move_handle(self, index, pos, constrain=False):
        if self.kind in ("line", "arrow"):
            self.prepareGeometryChange()
            if index == 0:
                self.p1 = QPointF(pos)
            else:
                self.p2 = QPointF(pos)
            self.update()
        elif not self.freehand:
            RectGeometry.move_handle(self, index, pos, constrain)

    def geometry(self):
        return (QPointF(self.p1), QPointF(self.p2), [QPointF(p) for p in self.points])

    def set_geometry(self, g):
        self.prepareGeometryChange()
        self.p1, self.p2 = QPointF(g[0]), QPointF(g[1])
        self.points = [QPointF(p) for p in g[2]]
        self.update()

    # drawing ---------------------------------------------------------------
    def _freehand_path(self) -> QPainterPath:
        pts = self.points
        path = QPainterPath(pts[0])
        if len(pts) < 3:
            for q in pts[1:]:
                path.lineTo(q)
            return path
        for i in range(1, len(pts) - 1):
            path.quadTo(pts[i], (pts[i] + pts[i + 1]) / 2)
        path.lineTo(pts[-1])
        return path

    def _arrow_polygon(self) -> QPolygonF:
        line = QLineF(self.p1, self.p2)
        length = max(line.length(), 1.0)
        w = self.width
        head = min(length * 0.6, max(14.0, w * 4.0))
        hw = head * 0.85
        shaft = max(1.0, w * 0.9)
        pts = [(0, -shaft / 2), (length - head * 0.9, -shaft / 2), (length - head, -hw / 2), (length, 0),
               (length - head, hw / 2), (length - head * 0.9, shaft / 2), (0, shaft / 2)]
        t = QTransform()
        t.translate(self.p1.x(), self.p1.y())
        t.rotate(-line.angle())
        return t.map(QPolygonF([QPointF(x, y) for x, y in pts]))

    def outline(self) -> QPainterPath:
        if self.kind in CLOSED:
            return shape_path(self.kind, self.rect())
        path = QPainterPath()
        if self.kind == "line":
            path.moveTo(self.p1)
            path.lineTo(self.p2)
        elif self.kind == "arrow":
            path.addPolygon(self._arrow_polygon())
            path.closeSubpath()
        else:
            path = self._freehand_path()
        return path

    def _stroke_width(self) -> float:
        return self.width * 5 if self.kind == "highlighter" else self.width

    def boundingRect(self) -> QRectF:
        pad = self._stroke_width() + 10 * self.unit
        return self.outline().boundingRect().adjusted(-pad, -pad, pad, pad)

    def shape(self) -> QPainterPath:
        path = self.outline()
        if self.kind == "arrow" or (self.kind in CLOSED and self.fill is not None):
            return path
        st = QPainterPathStroker()
        st.setWidth(max(self._stroke_width(), 12))
        st.setCapStyle(Qt.RoundCap)
        return st.createStroke(path)

    def _pen(self) -> QPen:
        pen = QPen(self.color, self.width, DASHES.get(self.dash, Qt.SolidLine), Qt.RoundCap, Qt.RoundJoin)
        return pen

    def paint(self, p: QPainter, _opt, _w=None):
        p.setRenderHint(QPainter.Antialiasing)
        k = self.kind
        if k in CLOSED:
            p.setBrush(self.fill if self.fill is not None else Qt.NoBrush)
            p.setPen(self._pen() if self.color is not None and self.color.alpha() else Qt.NoPen)
            p.drawPath(self.outline())
        elif k == "arrow":
            p.setPen(QPen(self.color, 1, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(self.color)
            p.drawPolygon(self._arrow_polygon())
        elif k == "highlighter":
            c = QColor(self.color)
            c.setAlpha(110)
            p.setCompositionMode(QPainter.CompositionMode_Multiply)
            p.setPen(QPen(c, self._stroke_width(), Qt.SolidLine, Qt.FlatCap, Qt.RoundJoin))
            p.drawPath(self.outline())
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        else:
            p.setPen(self._pen())
            p.setBrush(Qt.NoBrush)
            p.drawPath(self.outline())
        if self.isSelected():
            draw_selection(p, self.outline().boundingRect(), self.handles())


class TextItem(Annot, QGraphicsTextItem):
    STYLE_KEYS = ("text_color", "color", "fill", "family", "size", "bold", "italic", "underline", "align",
                  "outline", "shadow")

    def __init__(self, pos: QPointF, text_style: dict, unit: float, on_commit=None):
        QGraphicsTextItem.__init__(self)
        self.unit = unit
        self.on_commit = on_commit
        self.text_color = QColor(text_style.get("color", "#FF3B30"))
        self.color = None          # box border (set through Border color while the text is selected)
        self.fill = None           # box fill
        self.family = text_style.get("family", "Helvetica Neue")
        self.size = float(text_style.get("size", 18))
        self.bold = bool(text_style.get("bold", False))
        self.italic = bool(text_style.get("italic", False))
        self.underline = bool(text_style.get("underline", False))
        self.align = text_style.get("align", "left")
        self.outline = bool(text_style.get("outline", False))
        self.shadow = False
        self.registered = False
        self.text_before = ""
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsFocusable)
        self.document().contentsChanged.connect(self._relayout)
        self.state_changed()
        self.setPos(pos - QPointF(4, self.size * unit * 0.7))

    def state_changed(self):
        f = QFont(self.family)
        f.setPixelSize(max(4, int(self.size * self.unit)))
        f.setBold(self.bold)
        f.setItalic(self.italic)
        f.setUnderline(self.underline)
        self.setFont(f)
        self.setDefaultTextColor(self.text_color)
        opt = QTextOption({"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}[self.align])
        self.document().setDefaultTextOption(opt)
        self._relayout()

    def _relayout(self):
        if getattr(self, "_in_layout", False):
            return
        self._in_layout = True
        self.setTextWidth(-1)
        if self.align != "left":
            self.setTextWidth(self.document().idealWidth() + 1)
        self._in_layout = False

    def editing(self) -> bool:
        return bool(self.textInteractionFlags() & Qt.TextEditable)

    def start_editing(self, select_all: bool = False):
        self.text_before = self.toPlainText()
        self.setTextInteractionFlags(Qt.TextEditorInteraction)
        self.setFocus(Qt.MouseFocusReason)
        cur = self.textCursor()
        if select_all:
            cur.select(cur.SelectionType.Document)
        else:
            cur.movePosition(cur.MoveOperation.End)
        self.setTextCursor(cur)

    def focusOutEvent(self, e):
        super().focusOutEvent(e)
        self.setTextInteractionFlags(Qt.NoTextInteraction)
        cur = self.textCursor()
        cur.clearSelection()
        self.setTextCursor(cur)
        if self.on_commit:
            self.on_commit(self)

    def mouseDoubleClickEvent(self, e):
        self.start_editing()
        super().mouseDoubleClickEvent(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.clearFocus()
            return
        super().keyPressEvent(e)

    def _text_path(self) -> QPainterPath:
        path = QPainterPath()
        block = self.document().begin()
        while block.isValid():
            layout = block.layout()
            base = layout.position()
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                text = block.text()[line.textStart(): line.textStart() + line.textLength()]
                path.addText(base + QPointF(line.x(), line.y() + line.ascent()), self.font(), text)
            block = block.next()
        return path

    def paint(self, p: QPainter, opt, w=None):
        p.setRenderHint(QPainter.Antialiasing)
        r = self.boundingRect()
        if self.fill is not None or self.color is not None:
            p.setBrush(self.fill if self.fill is not None else Qt.NoBrush)
            p.setPen(QPen(self.color, 1.5 * self.unit) if self.color is not None else Qt.NoPen)
            p.drawRoundedRect(r, 3 * self.unit, 3 * self.unit)
        if self.outline and not self.editing():
            path = self._text_path()
            light = (0.299 * self.text_color.red() + 0.587 * self.text_color.green()
                     + 0.114 * self.text_color.blue()) > 170
            p.setPen(QPen(QColor("#111111") if light else QColor("white"), max(3.0, self.font().pixelSize() * 0.16),
                          Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)
            p.setPen(Qt.NoPen)
            p.setBrush(self.text_color)
            p.drawPath(path)
        else:
            o = QStyleOptionGraphicsItem(opt)
            o.state &= ~QStyle.State_Selected
            o.state &= ~QStyle.State_HasFocus
            super().paint(p, o, w)
        if self.isSelected() and not self.editing():
            draw_selection(p, r, [])


class CounterItem(Annot, QGraphicsItem):
    STYLE_KEYS = ("color", "shadow")

    def __init__(self, center: QPointF, number: int, color: QColor, radius: float, unit: float):
        QGraphicsItem.__init__(self)
        self.number, self.color, self.radius, self.unit, self.shadow = number, QColor(color), radius, unit, False
        self.setPos(center)
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable)
        self.setCursor(Qt.SizeAllCursor)

    def boundingRect(self):
        r = self.radius + 4
        return QRectF(-r, -r, 2 * r, 2 * r)

    def shape(self):
        path = QPainterPath()
        path.addEllipse(self.boundingRect())
        return path

    def paint(self, p: QPainter, _o, _w=None):
        p.setRenderHint(QPainter.Antialiasing)
        r = self.radius
        p.setPen(QPen(QColor("white"), max(2.0, r * 0.14)))
        p.setBrush(self.color)
        p.drawEllipse(QPointF(0, 0), r, r)
        f = QFont()
        f.setPixelSize(int(r * 1.15))
        f.setWeight(QFont.Bold)
        p.setFont(f)
        light = (0.299 * self.color.red() + 0.587 * self.color.green() + 0.114 * self.color.blue()) > 170
        p.setPen(QColor("#111111") if light else QColor("white"))
        p.drawText(QRectF(-r, -r, 2 * r, 2 * r), Qt.AlignCenter, str(self.number))
        if self.isSelected():
            draw_selection(p, QRectF(-r - 2, -r - 2, 2 * r + 4, 2 * r + 4), [])


class RegionItem(RectGeometry, Annot, QGraphicsItem):
    """Base for pixelate / spotlight / loupe / crop / signature: a resizable rectangle."""

    def __init__(self, start: QPointF, unit: float = 2.0):
        QGraphicsItem.__init__(self)
        self.unit = unit
        self.p1 = QPointF(start)
        self.p2 = QPointF(start)
        self.setFlags(QGraphicsItem.ItemIsSelectable | QGraphicsItem.ItemIsMovable
                      | QGraphicsItem.ItemSendsGeometryChanges)
        self.setCursor(Qt.SizeAllCursor)

    def set_end(self, p: QPointF, constrain: bool = False):
        self.prepareGeometryChange()
        if constrain:
            d = p - self.p1
            s = max(abs(d.x()), abs(d.y()))
            p = self.p1 + QPointF(math.copysign(s, d.x() or 1), math.copysign(s, d.y() or 1))
        self.p2 = QPointF(p)
        self.update()

    def is_trivial(self):
        r = self.rect()
        return r.width() < 4 or r.height() < 4

    def boundingRect(self):
        pad = 8 * self.unit
        return self.rect().adjusted(-pad, -pad, pad, pad)

    def shape(self):
        path = QPainterPath()
        path.addRect(self.rect())
        return path


class PixelateItem(RegionItem):
    def __init__(self, start: QPointF, base: QImage, unit: float):
        super().__init__(start, unit)
        self.base = base
        self.block = int(9 * unit)
        self.setZValue(Z_PIXEL)

    def paint(self, p: QPainter, _o, _w=None):
        r = self.rect().translated(self.pos()).toAlignedRect().intersected(self.base.rect())
        if r.width() > 0 and r.height() > 0:
            b = max(2, self.block)
            small = self.base.copy(r).scaled(max(1, r.width() // b), max(1, r.height() // b), Qt.IgnoreAspectRatio,
                                             Qt.SmoothTransformation)
            big = small.scaled(r.width(), r.height(), Qt.IgnoreAspectRatio, Qt.FastTransformation)
            p.drawImage(QRectF(r).translated(-self.pos()), big)
        if self.isSelected():
            draw_selection(p, self.rect(), self.handles())

    def itemChange(self, change, value):
        if change == QGraphicsItem.ItemPositionHasChanged:
            self.update()
        return super().itemChange(change, value)


class SpotlightItem(RegionItem):
    """macOS 'Highlight' shape: everything except this area is dimmed."""

    def __init__(self, start: QPointF, dim: "DimLayer", unit: float):
        super().__init__(start, unit)
        self.dim = dim
        self.setZValue(Z_SPOT)

    def set_end(self, p, constrain=False):
        super().set_end(p, constrain)
        self.dim.refresh()

    def move_handle(self, index, pos, constrain=False):
        super().move_handle(index, pos, constrain)
        self.dim.refresh()

    def set_geometry(self, g):
        super().set_geometry(g)
        self.dim.refresh()

    def paint(self, p: QPainter, _o, _w=None):
        if self.isSelected():
            draw_selection(p, self.rect(), self.handles())

    def itemChange(self, change, value):
        if change in (QGraphicsItem.ItemPositionHasChanged, QGraphicsItem.ItemSceneHasChanged):
            self.dim.refresh()
        return super().itemChange(change, value)


class DimLayer(QGraphicsItem):
    def __init__(self):
        super().__init__()
        self.setZValue(Z_DIM)
        self.setAcceptedMouseButtons(Qt.NoButton)

    def refresh(self):
        self.prepareGeometryChange()
        self.update()

    def spots(self):
        sc = self.scene()
        return [i for i in sc.items() if isinstance(i, SpotlightItem)] if sc else []

    def boundingRect(self):
        return self.scene().sceneRect() if self.scene() else QRectF()

    def paint(self, p: QPainter, _o, _w=None):
        spots = self.spots()
        if not spots:
            return
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRect(self.boundingRect())
        for s in spots:
            hole = QPainterPath()
            hole.addRoundedRect(s.rect().translated(s.pos()), 6, 6)
            path = path.subtracted(hole)
        p.fillPath(path, QColor(0, 0, 0, 150))


class LoupeItem(RegionItem):
    """Magnifying loupe over the screenshot (macOS Markup 'Loupe')."""

    STYLE_KEYS = ("color", "width", "shadow")

    def __init__(self, start: QPointF, base: QImage, style: dict, unit: float):
        super().__init__(start, unit)
        self.base = base
        self.zoom = 2.0
        self.color = QColor(style.get("color") or QColor("#FF3B30"))
        self.width = float(style.get("width", 3)) * unit
        self.shadow = True
        self.apply_shadow()

    def circle(self) -> QRectF:
        r = self.rect()
        d = min(r.width(), r.height())
        return QRectF(r.center().x() - d / 2, r.center().y() - d / 2, d, d)

    def shape(self):
        path = QPainterPath()
        path.addEllipse(self.circle())
        return path

    def paint(self, p: QPainter, _o, _w=None):
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        c = self.circle()
        if c.width() < 2:
            return
        center = c.center() + self.pos()
        src_d = c.width() / self.zoom
        src = QRectF(center.x() - src_d / 2, center.y() - src_d / 2, src_d, src_d)
        clip = QPainterPath()
        clip.addEllipse(c)
        p.save()
        p.setClipPath(clip)
        p.fillRect(c, QColor("white"))
        p.drawImage(c, self.base, src)
        p.restore()
        p.setPen(QPen(self.color, self.width))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(c)
        if self.isSelected():
            draw_selection(p, self.rect(), self.handles())


class SignatureItem(RegionItem):
    STYLE_KEYS = ("color", "width", "shadow")

    def __init__(self, center: QPointF, strokes: list, aspect: float, style: dict, unit: float):
        w = 220 * unit
        h = w / max(0.2, aspect)
        super().__init__(center - QPointF(w / 2, h / 2), unit)
        self.p2 = self.p1 + QPointF(w, h)
        self.strokes = strokes
        self.color = QColor(style.get("color") or QColor("#000000"))
        self.width = max(1.5, float(style.get("width", 3)) * unit * 0.7)
        self.shadow = False

    def paint(self, p: QPainter, _o, _w=None):
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect()
        p.setPen(QPen(self.color, self.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(Qt.NoBrush)
        for stroke in self.strokes:
            if len(stroke) < 2:
                continue
            path = QPainterPath(QPointF(r.left() + stroke[0][0] * r.width(), r.top() + stroke[0][1] * r.height()))
            for x, y in stroke[1:]:
                path.lineTo(r.left() + x * r.width(), r.top() + y * r.height())
            p.drawPath(path)
        if self.isSelected():
            draw_selection(p, r, self.handles())


class CropItem(RegionItem):
    def __init__(self, start: QPointF, scene_rect_fn):
        super().__init__(start)
        self.scene_rect_fn = scene_rect_fn
        self.setZValue(10_000)
        self.setFlags(QGraphicsItem.GraphicsItemFlag(0))

    def boundingRect(self):
        return self.scene_rect_fn().adjusted(-2, -2, 2, 2)

    def paint(self, p: QPainter, _o, _w=None):
        r = self.rect()
        outer = QPainterPath()
        outer.addRect(self.scene_rect_fn().adjusted(-1, -1, 1, 1))
        hole = QPainterPath()
        hole.addRect(r)
        p.fillPath(outer.subtracted(hole), QColor(0, 0, 0, 150))
        pen = QPen(QColor("white"), 1.5)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.drawRect(r)


# ---------------------------------------------------------------- sketch recognition

def recognize(points: list[QPointF]):
    """Turn a rough freehand stroke into ('line', p1, p2) / ('rect', QRectF) / ('oval', QRectF), or None."""
    if len(points) < 4:
        return None
    xs = [p.x() for p in points]
    ys = [p.y() for p in points]
    w, h = max(xs) - min(xs), max(ys) - min(ys)
    size = max(w, h)
    if size < 12:
        return None
    length = sum(QLineF(points[i], points[i + 1]).length() for i in range(len(points) - 1))
    gap = QLineF(points[0], points[-1]).length()
    if gap / max(length, 1e-6) > 0.92:
        return ("line", QPointF(points[0]), QPointF(points[-1]))
    if gap > 0.25 * size or min(w, h) < 0.15 * size:
        return None
    rect = QRectF(min(xs), min(ys), w, h)
    cx, cy, rx, ry = rect.center().x(), rect.center().y(), w / 2, h / 2
    ell_err = sum(abs(math.hypot((p.x() - cx) / rx, (p.y() - cy) / ry) - 1) for p in points) / len(points)
    rect_err = sum(min(abs(p.x() - rect.left()), abs(p.x() - rect.right()), abs(p.y() - rect.top()),
                       abs(p.y() - rect.bottom())) for p in points) / len(points) / min(w, h)
    if rect_err < 0.05 and rect_err * 2.2 < ell_err:
        return ("rect", rect)
    if ell_err < 0.13:
        return ("oval", rect)
    if rect_err < 0.07:
        return ("rect", rect)
    return None


# ---------------------------------------------------------------- undo commands

SHAPE_NAMES = {"line": "Line", "arrow": "Arrow", "rect": "Rectangle", "rounded": "Rounded Rectangle",
               "oval": "Oval", "bubble": "Speech Bubble", "star": "Star", "polygon": "Polygon",
               "pen": "Drawing", "highlighter": "Highlight"}
STYLE_NAMES = {"color": "Color", "fill": "Fill", "width": "Line Weight", "dash": "Line Style",
               "shadow": "Shadow", "text_color": "Text Color", "family": "Font", "size": "Font Size",
               "bold": "Bold", "italic": "Italic", "underline": "Underline", "align": "Alignment",
               "outline": "Text Outline"}


def label(item) -> str:
    """Human name of an object, used in Undo/Redo titles ("Undo Add Arrow")."""
    if isinstance(item, ShapeItem):
        return SHAPE_NAMES.get(item.kind, "Shape")
    return {TextItem: "Text", CounterItem: "Counter", PixelateItem: "Pixelate", SpotlightItem: "Highlight Area",
            LoupeItem: "Loupe", SignatureItem: "Signature"}.get(type(item), "Object")


def labels(items) -> str:
    items = list(items)
    names = {label(i) for i in items}
    if len(items) == 1:
        return label(items[0])
    return f"{len(items)} {next(iter(names))}s" if len(names) == 1 else f"{len(items)} Objects"


class AddCmd(QUndoCommand):
    def __init__(self, ed, item, text: str | None = None):
        super().__init__(text or f"Add {label(item)}")
        self.ed, self.item = ed, item

    def redo(self):
        if self.item.scene() is None:
            self.ed.scene.addItem(self.item)
        self.ed.dim.refresh()

    def undo(self):
        if self.item.scene() is not None:
            self.ed.scene.removeItem(self.item)
        self.ed.dim.refresh()


class RemoveCmd(QUndoCommand):
    def __init__(self, ed, items):
        self.items = [i for i in items if isinstance(i, QGraphicsItem)]
        super().__init__(f"Delete {labels(self.items)}")
        self.ed = ed

    def redo(self):
        for i in self.items:
            if i.scene() is not None:
                self.ed.scene.removeItem(i)
        self.ed.dim.refresh()

    def undo(self):
        for i in self.items:
            if i.scene() is None:
                self.ed.scene.addItem(i)
        self.ed.dim.refresh()


class MoveCmd(QUndoCommand):
    NUDGE_ID = 1001

    def __init__(self, ed, moves: dict, nudge: bool = False):
        super().__init__(f"Move {labels(moves)}")
        self.ed, self.moves, self.nudge = ed, dict(moves), nudge

    def id(self):
        return self.NUDGE_ID if self.nudge else -1

    def mergeWith(self, other) -> bool:
        """Consecutive arrow-key nudges of the same objects become one undo step."""
        if not (self.nudge and getattr(other, "nudge", False)) or set(other.moves) != set(self.moves):
            return False
        for item, (_old, new) in other.moves.items():
            self.moves[item] = (self.moves[item][0], new)
        return True

    def redo(self):
        for item, (_old, new) in self.moves.items():
            item.setPos(new)
        self.ed.dim.refresh()

    def undo(self):
        for item, (old, _new) in self.moves.items():
            item.setPos(old)
        self.ed.dim.refresh()


class ResizeCmd(QUndoCommand):
    def __init__(self, ed, item, old, new):
        super().__init__(f"Resize {label(item)}")
        self.ed, self.item, self.old, self.new = ed, item, old, new

    def redo(self):
        self.item.set_geometry(self.new)
        self.ed.dim.refresh()

    def undo(self):
        self.item.set_geometry(self.old)
        self.ed.dim.refresh()


class StyleCmd(QUndoCommand):
    def __init__(self, items, changes: dict):
        names = [STYLE_NAMES.get(k, "Style") for k in changes]
        super().__init__(f"Change {names[0]}" if len(names) == 1 else "Change Style")
        self.entries = []
        for it in items:
            old = it.get_state()
            new = dict(old)
            for k, v in changes.items():
                if k in old:
                    new[k] = QColor(v) if isinstance(v, QColor) else v
            if new != old:
                self.entries.append((it, old, new))

    def redo(self):
        for item, _old, new in self.entries:
            item.set_state(new)

    def undo(self):
        for item, old, _new in self.entries:
            item.set_state(old)


class TextCmd(QUndoCommand):
    """Typing in a text box that is already on the image."""

    def __init__(self, item: "TextItem", old: str, new: str):
        super().__init__("Edit Text")
        self.item, self.old, self.new = item, old, new

    def redo(self):
        if self.item.toPlainText() != self.new:
            self.item.setPlainText(self.new)

    def undo(self):
        self.item.setPlainText(self.old)


class CropCmd(QUndoCommand):
    def __init__(self, ed, old: QRectF, new: QRectF):
        super().__init__("Crop")
        self.ed, self.old, self.new = ed, QRectF(old), QRectF(new)

    def redo(self):
        self.ed.set_crop(self.new)

    def undo(self):
        self.ed.set_crop(self.old)


class RotateCmd(QUndoCommand):
    def __init__(self, ed, old: int, new: int):
        super().__init__("Rotate")
        self.ed, self.old, self.new = ed, old, new

    def redo(self):
        self.ed.set_rotation(self.new)

    def undo(self):
        self.ed.set_rotation(self.old)
