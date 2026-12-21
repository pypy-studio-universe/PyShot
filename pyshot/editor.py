"""Markup editor modeled on the macOS screenshot editor: same toolbar, tools and dark glass window."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRect, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (QColor, QDrag, QIcon, QImage, QKeySequence, QPainter, QPainterPath, QPen, QPixmap,
                           QShortcut, QTransform, QUndoStack)
from PySide6.QtWidgets import (QApplication, QFrame, QGraphicsItem, QGraphicsPixmapItem, QGraphicsScene,
                               QGraphicsView, QHBoxLayout, QInputDialog, QMessageBox, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons, macos
from .config import new_capture_path, settings
from .markup_items import (CLOSED, SHAPES, Z_BASE, AddCmd, Annot, CounterItem, CropCmd, CropItem, DimLayer,
                           LoupeItem, MoveCmd, PixelateItem, RemoveCmd, ResizeCmd, RotateCmd, ShapeItem,
                           SignatureItem, SpotlightItem, StyleCmd, TextCmd, TextItem, recognize)
from .markup_ui import (TOOLBAR_QSS, ColorPopover, LineStylePopover, SignatureDialog, SignPopover,
                        TextStylePopover, border_icon, dark_menu, fill_icon, load_signatures, popover,
                        save_signatures)

SHAPE_MENU = [("line", "Line"), ("arrow", "Arrow"), ("rect", "Rectangle"), ("rounded", "Rounded Rectangle"),
              ("oval", "Oval"), ("bubble", "Speech Bubble"), ("star", "Star"), ("polygon", "Polygon"), None,
              ("loupe", "Loupe"), ("spotlight", "Highlight Area"), None, ("pixelate", "Pixelate"),
              ("counter", "Counter")]
SHAPE_TOOLS = {e[0] for e in SHAPE_MENU if e}
TOOL_KEYS = {"V": "select", "C": "crop", "K": "sketch", "P": "pen", "L": "line", "A": "arrow", "R": "rect",
             "U": "rounded", "O": "oval", "B": "bubble", "M": "loupe", "S": "spotlight", "X": "pixelate",
             "N": "counter", "T": "text", "H": "highlighter"}
CLICK_SIZE = {"rect": (120, 80), "rounded": (120, 80), "oval": (110, 80), "bubble": (150, 95),
              "star": (90, 90), "polygon": (90, 90), "loupe": (110, 110), "spotlight": (180, 110),
              "pixelate": (140, 44)}
HIGHLIGHT_YELLOW = QColor("#FFCC00")
RADIUS = 26
EDGE = 7
ICON = "#DADADF"


# ---------------------------------------------------------------- canvas

class Canvas(QGraphicsView):
    def __init__(self, editor: "Editor"):
        super().__init__(editor.scene)
        self.ed = editor
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.setStyleSheet("QGraphicsView { background: transparent; border: none; }")
        self.viewport().setAutoFillBackground(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)   # pan with the trackpad, like Markup
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setViewportUpdateMode(QGraphicsView.FullViewportUpdate)
        self.setMouseTracking(True)
        self.drawing: QGraphicsItem | None = None
        self.draw_tool: str | None = None
        self.press_scene = QPointF()
        self.resizing = None
        self.press_positions: dict | None = None
        self.user_zoomed = False

    # view ---------------------------------------------------------------
    def fit(self):
        r = self.ed.scene.sceneRect()
        if r.isEmpty():
            return
        rot = self.ed.rotation
        w, h = (r.height(), r.width()) if rot in (90, 270) else (r.width(), r.height())
        vw, vh = max(50, self.viewport().width() - 40), max(50, self.viewport().height() - 40)
        scale = min(1.0 / self.ed.dpr, vw / w, vh / h)
        t = QTransform()
        t.rotate(rot)
        t.scale(scale, scale)
        self.setTransform(t)
        self.centerOn(r.center())

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if not self.user_zoomed:
            self.fit()

    def wheelEvent(self, e):
        if e.modifiers() & (Qt.ControlModifier | Qt.MetaModifier):
            self.zoom(1.0015 ** e.angleDelta().y())
        else:
            super().wheelEvent(e)

    def event(self, e):
        if e.type() == QEvent.NativeGesture and e.gestureType() == Qt.ZoomNativeGesture:
            self.zoom(1 + e.value())
            return True
        return super().event(e)

    def zoom(self, factor: float):
        self.user_zoomed = True
        self.scale(factor, factor)

    # hit testing ----------------------------------------------------------
    def _annotation_at(self, pos) -> QGraphicsItem | None:
        for it in self.items(pos):
            if it.flags() & QGraphicsItem.ItemIsSelectable:
                return it
        return None

    def _handle_at(self, pos):
        for item in self.ed.scene.selectedItems():
            if not isinstance(item, Annot):
                continue
            for i, h in enumerate(item.handles()):
                vp = self.mapFromScene(item.mapToScene(h))
                if (vp - pos).manhattanLength() <= 10:
                    return item, i
        return None

    # mouse ----------------------------------------------------------------
    def mousePressEvent(self, e):
        ed = self.ed
        if e.button() != Qt.LeftButton:
            return super().mousePressEvent(e)
        pos = e.position().toPoint()
        sp = self.mapToScene(pos)
        tool = ed.tool
        focus = ed.scene.focusItem()
        hit = self._annotation_at(pos)
        if isinstance(focus, TextItem) and focus.editing() and hit is not focus:
            focus.clearFocus()          # first click outside a text box just ends editing, like macOS
            return
        freehand = tool in ("pen", "sketch", "highlighter", "crop")
        handle = self._handle_at(pos)
        if handle is not None and not freehand:
            item, idx = handle
            self.resizing = (item, idx, item.geometry())
            return
        if tool == "select" or (hit is not None and not freehand):
            if tool == "text" and isinstance(hit, TextItem):
                ed.scene.clearSelection()
                hit.setSelected(True)
                hit.start_editing()
                return
            super().mousePressEvent(e)
            self.press_positions = {i: i.pos() for i in ed.scene.selectedItems()}
            return
        ed.scene.clearSelection()
        unit = ed.dpr
        self.press_scene = QPointF(sp)
        if tool in SHAPES:
            item = ShapeItem(tool, sp, ed.style, unit)
        elif tool in ("pen", "sketch"):
            item = ShapeItem("pen", sp, {**ed.style, "dash": "solid", "fill": None}, unit)
        elif tool == "highlighter":
            item = ShapeItem("highlighter", sp, {**ed.style, "color": HIGHLIGHT_YELLOW}, unit)
        elif tool == "loupe":
            item = LoupeItem(sp, ed.base_image, ed.style, unit)
        elif tool == "spotlight":
            item = SpotlightItem(sp, ed.dim, unit)
        elif tool == "pixelate":
            item = PixelateItem(sp, ed.base_image, unit)
        elif tool == "crop":
            item = CropItem(sp, ed.scene.sceneRect)
        elif tool == "text":
            ed.new_text(sp)
            return
        elif tool == "counter":
            item = CounterItem(sp, ed.next_counter(), ed.style["color"] or QColor("#FF3B30"),
                               (10 + ed.style["width"] * 1.4) * unit, unit)
            item.setZValue(ed.next_z())
            ed.scene.addItem(item)
            ed.undo.push(AddCmd(ed, item))
            return
        else:
            return
        if tool not in ("pixelate", "spotlight", "crop"):
            item.setZValue(ed.next_z())
        ed.scene.addItem(item)
        self.drawing = item
        self.draw_tool = tool

    def mouseMoveEvent(self, e):
        sp = self.mapToScene(e.position().toPoint())
        shift = bool(e.modifiers() & Qt.ShiftModifier)
        if self.resizing is not None:
            item, idx, _old = self.resizing
            item.move_handle(idx, item.mapFromScene(sp), shift)
            self.ed.dim.refresh()
            return
        if self.drawing is not None:
            if isinstance(self.drawing, ShapeItem) and self.drawing.freehand:
                self.drawing.add_point(sp)
            else:
                self.drawing.set_end(sp, shift)
            if isinstance(self.drawing, CropItem):
                self.viewport().update()
            return
        on_handle = self._handle_at(e.position().toPoint()) is not None
        self.viewport().setCursor(Qt.CrossCursor if on_handle else self.ed.tool_cursor())
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        ed = self.ed
        if self.resizing is not None:
            item, _idx, old = self.resizing
            self.resizing = None
            new = item.geometry()
            if new != old:
                ed.undo.push(ResizeCmd(ed, item, old, new))
            return
        if self.drawing is not None:
            item, tool = self.drawing, self.draw_tool
            self.drawing = self.draw_tool = None
            if isinstance(item, CropItem):
                rect = item.rect().intersected(ed.scene.sceneRect())
                ed.scene.removeItem(item)
                if rect.width() >= 8 and rect.height() >= 8:
                    ed.undo.push(CropCmd(ed, ed.scene.sceneRect(), rect))
                return
            if tool == "sketch" and not item.is_trivial():
                item = ed.recognize_sketch(item)
            if item.is_trivial():
                if tool in CLICK_SIZE or tool in ("line", "arrow"):
                    self._insert_default(item, tool)
                else:
                    ed.scene.removeItem(item)
                    ed.dim.refresh()
                    return
            ed.undo.push(AddCmd(ed, item))
            if not (isinstance(item, ShapeItem) and item.freehand):
                item.setSelected(True)
            return
        super().mouseReleaseEvent(e)
        if self.press_positions:
            moves = {i: (old, i.pos()) for i, old in self.press_positions.items() if i.pos() != old}
            if moves:
                ed.undo.push(MoveCmd(ed, moves))
        self.press_positions = None
        ed.dim.refresh()

    def contextMenuEvent(self, e):
        if self.drawing is not None or self.resizing is not None:
            return
        hit = self._annotation_at(e.pos())
        if hit is not None and not hit.isSelected():
            self.ed.scene.clearSelection()
            hit.setSelected(True)
        self.ed.context_menu().exec(e.globalPos())

    def _insert_default(self, item, tool):
        """A plain click drops a ready-made shape, as macOS Markup does."""
        u = self.ed.dpr
        c = self.press_scene
        item.prepareGeometryChange()
        if tool in ("line", "arrow"):
            item.p1 = c + QPointF(-50 * u, 35 * u)
            item.set_end(c + QPointF(50 * u, -35 * u))
        else:
            w, h = CLICK_SIZE[tool]
            item.p1 = c - QPointF(w * u / 2, h * u / 2)
            item.set_end(c + QPointF(w * u / 2, h * u / 2))

    def keyPressEvent(self, e):
        ed = self.ed
        focus = ed.scene.focusItem()
        if isinstance(focus, TextItem) and focus.editing():
            return super().keyPressEvent(e)
        if e.key() in (Qt.Key_Backspace, Qt.Key_Delete):
            sel = ed.scene.selectedItems()
            if sel:
                ed.undo.push(RemoveCmd(ed, sel))
            return
        if e.key() == Qt.Key_Escape:
            if ed.scene.selectedItems():
                ed.scene.clearSelection()
            elif ed.tool != "select":
                ed.set_tool("select")
            else:
                ed.close()
            return
        if e.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down) and ed.scene.selectedItems():
            step = (10 if e.modifiers() & Qt.ShiftModifier else 1) * ed.dpr
            d = {Qt.Key_Left: QPointF(-step, 0), Qt.Key_Right: QPointF(step, 0),
                 Qt.Key_Up: QPointF(0, -step), Qt.Key_Down: QPointF(0, step)}[e.key()]
            ed.undo.push(MoveCmd(ed, {i: (i.pos(), i.pos() + d) for i in ed.scene.selectedItems()}, nudge=True))
            return
        if e.modifiers() in (Qt.NoModifier, Qt.ShiftModifier) and e.text().upper() in TOOL_KEYS:
            ed.set_tool(TOOL_KEYS[e.text().upper()])
            return
        super().keyPressEvent(e)


class DragBar(QWidget):
    """Toolbar background: drag it to move the frameless window, double-click to zoom it."""

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.childAt(e.position().toPoint()) is None:
            handle = self.window().windowHandle()
            if handle is not None:
                handle.startSystemMove()

    def mouseDoubleClickEvent(self, _e):
        w = self.window()
        w.showNormal() if w.isMaximized() else w.showMaximized()


class ShareButton(QToolButton):
    """Click → share menu. Drag → drop the marked-up image into any app."""

    def __init__(self, editor: "Editor"):
        super().__init__()
        self.ed = editor
        self._press = None

    def mousePressEvent(self, e):
        self._press = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press is not None and (e.position().toPoint() - self._press).manhattanLength() > 6:
            self._press = None
            self.setDown(False)
            path = self.ed.export_temp()
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(path))])
            drag = QDrag(self)
            drag.setMimeData(mime)
            drag.setPixmap(QPixmap.fromImage(QImage(str(path)).scaledToWidth(200, Qt.SmoothTransformation)))
            drag.exec(Qt.CopyAction)
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)


# ---------------------------------------------------------------- editor window

class Editor(QWidget):
    done = Signal(QImage)
    trash_requested = Signal()

    def __init__(self, image: QImage, dpr: float = 2.0, title: str = "Markup", app=None,
                 source_path: Path | None = None):
        super().__init__(None)
        self.setWindowFlags(Qt.Window | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setMouseTracking(True)
        self.setWindowTitle(f"PyShot — {title}")
        self.app = app
        self.source_path = Path(source_path) if source_path else None
        self.base_image = image.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self.base_image.setDevicePixelRatio(1.0)   # scene units are image pixels; `dpr` handles Retina
        self.dpr = max(1.0, dpr)
        s = settings()
        accent = QColor(s.get("annotate/color"))
        self.style = {"color": accent, "fill": None, "width": float(s.get("annotate/width")),
                      "dash": "solid", "shadow": False}
        self.text_style = {"family": "Helvetica Neue", "size": float(s.get("annotate/font_size")),
                           "color": QColor(accent), "bold": False, "italic": False, "underline": False,
                           "align": "left", "outline": False}
        self.tool = "select"
        self.rotation = 0
        self.description = image.text("Description")
        self.markup_on = True
        self._z = 2.0
        self._done = False
        self._glass = False
        self._resize = None

        self.scene = QGraphicsScene(self)
        self.base = QGraphicsPixmapItem(QPixmap.fromImage(self.base_image))
        self.base.setZValue(Z_BASE)
        self.base.setTransformationMode(Qt.SmoothTransformation)
        self.scene.addItem(self.base)
        self.scene.setSceneRect(QRectF(self.base_image.rect()))
        self.dim = DimLayer()
        self.scene.addItem(self.dim)
        self.undo = QUndoStack(self)

        self.canvas = Canvas(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(EDGE, 2, EDGE, EDGE + 4)
        root.setSpacing(0)
        root.addWidget(self._build_toolbar())
        root.addWidget(self.canvas, 1)

        for seq, fn in [(QKeySequence("Ctrl+Z"), self.do_undo), (QKeySequence("Ctrl+Y"), self.do_redo),
                        (QKeySequence("Ctrl+Shift+Z"), self.do_redo), (QKeySequence.Copy, self.copy),
                        (QKeySequence.Save, self.save_as), (QKeySequence("Ctrl+Return"), self.finish),
                        (QKeySequence.ZoomIn, lambda: self.canvas.zoom(1.25)),
                        (QKeySequence.ZoomOut, lambda: self.canvas.zoom(0.8)),
                        (QKeySequence("Ctrl+0"), self._reset_zoom), (QKeySequence.SelectAll, self._select_all),
                        (QKeySequence("Ctrl+W"), self.close)]:
            QShortcut(seq, self, activated=fn)
        self.set_tool("select")
        self._size_to_image()

    # ------------------------------------------------------------ toolbar
    def _btn(self, name: str, tip: str, checkable: bool = False, dropdown: bool = False, color: str = ICON,
             size: int = 22) -> QToolButton:
        b = QToolButton()
        pm = icons.sf_pixmap(name, color, size)
        if dropdown:
            b.setIcon(icons.with_chevron(pm))
            b.setIconSize(QSize(size + 14, size))
            b.setFixedSize(size + 30, 36)
        else:
            b.setIcon(QIcon(pm))
            b.setIconSize(QSize(size, size))
            b.setFixedSize(size + 16, 36)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setFocusPolicy(Qt.NoFocus)
        return b

    def _history_btn(self, name: str, fn, fill_menu) -> QToolButton:
        """Undo / Redo: click for one step, press and hold for the history list."""
        b = self._btn(name, "")
        icon = QIcon(icons.sf_pixmap(name, ICON, 22))
        icon.addPixmap(icons.sf_pixmap(name, "#5A5A60", 22), QIcon.Disabled)
        b.setIcon(icon)
        menu = dark_menu(b)
        menu.aboutToShow.connect(lambda: fill_menu(menu))
        b.setMenu(menu)
        b.setPopupMode(QToolButton.DelayedPopup)
        b.clicked.connect(lambda: fn())
        b.setEnabled(False)
        return b

    def _refresh_history_tips(self, *_):
        u, r = self.undo.undoText(), self.undo.redoText()
        self.undo_btn.setToolTip(f"Undo {u}  (⌘Z) — hold for history" if u else "Undo  (⌘Z)")
        self.redo_btn.setToolTip(f"Redo {r}  (⌘Y) — hold for history" if r else "Redo  (⌘Y)")

    def _fill_undo_menu(self, menu):
        menu.clear()
        idx = self.undo.index()
        for i in range(idx - 1, max(-1, idx - 21), -1):
            steps = idx - i
            menu.addAction(f"Undo {self.undo.command(i).text()}" + (f"\t{steps} steps" if steps > 1 else "\t⌘Z"),
                           lambda i=i: self.undo.setIndex(i))
        if idx > 1:
            menu.addSeparator()
            menu.addAction("Undo All — Back to Original", lambda: self.undo.setIndex(0))

    def _fill_redo_menu(self, menu):
        menu.clear()
        idx, count = self.undo.index(), self.undo.count()
        for i in range(idx, min(count, idx + 20)):
            steps = i + 1 - idx
            menu.addAction(f"Redo {self.undo.command(i).text()}" + (f"\t{steps} steps" if steps > 1 else "\t⌘Y"),
                           lambda i=i: self.undo.setIndex(i + 1))
        if count - idx > 1:
            menu.addSeparator()
            menu.addAction("Redo All", lambda: self.undo.setIndex(count))

    @staticmethod
    def _sep() -> QFrame:
        f = QFrame()
        f.setObjectName("sep")
        f.setFixedSize(1, 26)
        return f

    def _build_toolbar(self) -> QWidget:
        bar = DragBar()
        bar.setFixedHeight(54)
        bar.setStyleSheet(TOOLBAR_QSS)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(8, 8, 8, 4)
        lay.setSpacing(3)

        self.close_btn = self._btn("close_circle", "Close", color="#C7C7CC", size=24)
        self.close_btn.clicked.connect(self.close)
        lay.addWidget(self.close_btn)
        lay.addSpacing(6)
        self.undo_btn = self._history_btn("undo", self.do_undo, self._fill_undo_menu)
        self.redo_btn = self._history_btn("redo", self.do_redo, self._fill_redo_menu)
        lay.addWidget(self.undo_btn)
        lay.addWidget(self.redo_btn)
        self.undo.canUndoChanged.connect(self.undo_btn.setEnabled)
        self.undo.canRedoChanged.connect(self.redo_btn.setEnabled)
        self.undo.indexChanged.connect(self._refresh_history_tips)
        self._refresh_history_tips()
        lay.addSpacing(6)
        lay.addWidget(self._sep())
        lay.addSpacing(6)

        # the markup group (hidden by the blue Markup toggle, as in macOS)
        self.markup_group = QWidget()
        g = QHBoxLayout(self.markup_group)
        g.setContentsMargins(0, 0, 0, 0)
        g.setSpacing(3)
        self.tool_buttons: dict[str, QToolButton] = {}

        def tool_button(icon_name, tool, tip):
            b = self._btn(icon_name, tip, checkable=True)
            b.clicked.connect(lambda _=False, t=tool: self.set_tool("select" if self.tool == t else t))
            self.tool_buttons[tool] = b
            g.addWidget(b)

        tool_button("sketch", "sketch", "Sketch — rough shapes are cleaned up  (K)")
        tool_button("draw", "pen", "Draw  (P)")
        self.shapes_btn = self._btn("shapes", "Shapes", checkable=True, dropdown=True)
        self.shapes_btn.clicked.connect(self._shapes_menu)
        g.addWidget(self.shapes_btn)
        tool_button("textbox", "text", "Text  (T)")
        tool_button("highlight", "highlighter", "Highlight  (H)")
        self.sign_btn = self._btn("sign", "Sign", dropdown=True)
        self.sign_btn.clicked.connect(self._sign_popover)
        g.addWidget(self.sign_btn)
        g.addSpacing(6)
        g.addWidget(self._sep())
        g.addSpacing(6)
        self.line_btn = self._btn("lineweight", "Shape Style", dropdown=True)
        self.line_btn.clicked.connect(self._line_popover)
        self.border_btn = QToolButton()
        self.fill_btn = QToolButton()
        for b, tip, fn in ((self.border_btn, "Border Color", self._border_popover),
                           (self.fill_btn, "Fill Color", self._fill_popover)):
            b.setIconSize(QSize(36, 22))
            b.setFixedSize(52, 36)
            b.setToolTip(tip)
            b.setFocusPolicy(Qt.NoFocus)
            b.clicked.connect(fn)
        self.text_btn = self._btn("textstyle", "Text Style", dropdown=True)
        self.text_btn.clicked.connect(self._text_popover)
        for b in (self.line_btn, self.border_btn, self.fill_btn, self.text_btn):
            g.addWidget(b)
        g.addSpacing(6)
        g.addWidget(self._sep())
        g.addSpacing(6)
        lay.addWidget(self.markup_group)

        self.rotate_btn = self._btn("rotate", "Rotate Left")
        self.rotate_btn.clicked.connect(self.rotate_left)
        self.crop_btn = self._btn("crop", "Crop  (C)", checkable=True)
        self.crop_btn.clicked.connect(lambda: self.set_tool("select" if self.tool == "crop" else "crop"))
        self.tool_buttons["crop"] = self.crop_btn
        self.desc_btn = self._btn("description", "Image Description",
                                  color="#0A84FF" if self.description else ICON)
        self.desc_btn.clicked.connect(self.edit_description)
        for b in (self.rotate_btn, self.crop_btn, self.desc_btn):
            lay.addWidget(b)
        lay.addStretch(1)

        self.markup_btn = QToolButton()
        self.markup_btn.setCheckable(True)
        self.markup_btn.setChecked(True)
        self.markup_btn.setIconSize(QSize(24, 24))
        self.markup_btn.setFixedSize(40, 36)
        self.markup_btn.setToolTip("Show/Hide Markup Toolbar")
        self.markup_btn.setFocusPolicy(Qt.NoFocus)
        self.markup_btn.setStyleSheet("QToolButton:checked { background: transparent; }")
        self.markup_btn.toggled.connect(self.set_markup)
        self.trash_btn = self._btn("trash", "Move to Trash")
        self.trash_btn.clicked.connect(self.trash)
        self.trash_btn.setEnabled(self.source_path is not None)
        self.share_btn = ShareButton(self)
        self.share_btn.setIcon(icons.sf("share", ICON, 22))
        self.share_btn.setIconSize(QSize(22, 22))
        self.share_btn.setFixedSize(38, 36)
        self.share_btn.setToolTip("Share — or drag to drop the image into another app")
        self.share_btn.setFocusPolicy(Qt.NoFocus)
        self.share_btn.clicked.connect(self._share_menu)
        self.done_btn = QPushButton("Done")
        self.done_btn.setObjectName("done")
        self.done_btn.setFocusPolicy(Qt.NoFocus)
        self.done_btn.setToolTip("Save changes  (⌘↩)")
        self.done_btn.clicked.connect(self.finish)
        for w in (self.markup_btn, self.trash_btn, self.share_btn):
            lay.addWidget(w)
        lay.addSpacing(6)
        lay.addWidget(self.done_btn)
        self._refresh_style_buttons()
        self.set_markup(True)
        return bar

    def _refresh_style_buttons(self):
        self.border_btn.setIcon(border_icon(self.style["color"]))
        self.fill_btn.setIcon(fill_icon(self.style["fill"]))

    def set_markup(self, on: bool):
        self.markup_on = on
        self.markup_group.setVisible(on)
        self.markup_btn.setIcon(icons.sf("markup", "#0A84FF" if on else ICON, 24))
        if not on and self.tool not in ("select", "crop"):
            self.set_tool("select")

    # ------------------------------------------------------------ menus / popovers
    def _shapes_menu(self):
        m = dark_menu(self)
        for entry in SHAPE_MENU:
            if entry is None:
                m.addSeparator()
                continue
            kind, label = entry
            a = m.addAction(icons.sf(kind, "#E5E5EA", 18), label, lambda k=kind: self.set_tool(k))
            a.setCheckable(True)
            a.setChecked(self.tool == kind)
        m.exec(self.shapes_btn.mapToGlobal(self.shapes_btn.rect().bottomLeft()))
        self.shapes_btn.setChecked(self.tool in SHAPE_TOOLS)

    def _sign_popover(self):
        pop = SignPopover(load_signatures())
        pop.chosen.connect(lambda sig: self.insert_signature(sig, self.style["color"] or QColor("black")))
        pop.create.connect(self.create_signature)
        pop.clear_all.connect(lambda: save_signatures([]))
        popover(self.sign_btn, pop)

    def _line_popover(self):
        sel = [i for i in self._selected() if isinstance(i, (ShapeItem, LoupeItem))]
        cur = sel[0] if sel else None
        pop = LineStylePopover(cur.width / self.dpr if cur else self.style["width"],
                               getattr(cur, "dash", self.style["dash"]),
                               getattr(cur, "shadow", self.style["shadow"]))
        pop.width_picked.connect(lambda w: self.apply_style({"width": w}))
        pop.dash_picked.connect(lambda d: self.apply_style({"dash": d}))
        pop.shadow_toggled.connect(lambda on: self.apply_style({"shadow": on}))
        popover(self.line_btn, pop)

    def _border_popover(self):
        pop = ColorPopover(self.style["color"], allow_none=True, title="Border Color")
        pop.picked.connect(lambda c: self.apply_style({"color": c}))
        popover(self.border_btn, pop)

    def _fill_popover(self):
        pop = ColorPopover(self.style["fill"], allow_none=True, title="Fill Color")
        pop.picked.connect(lambda c: self.apply_style({"fill": c}))
        popover(self.fill_btn, pop)

    def _text_popover(self):
        pop = TextStylePopover(self.text_style)
        pop.changed.connect(self.apply_text_style)
        popover(self.text_btn, pop)

    def _share_menu(self):
        m = dark_menu(self)
        m.addAction(icons.sf("share", "#E5E5EA", 16), "Share…", self.share_system)
        m.addSeparator()
        m.addAction(icons.sf("copy", "#E5E5EA", 16), "Copy", self.copy)
        m.addAction(icons.sf("save", "#E5E5EA", 16), "Save As…", self.save_as)
        m.addAction(icons.sf("pin", "#E5E5EA", 16), "Pin to the Screen", self.pin)
        m.addAction(icons.sf("cloud", "#E5E5EA", 16), "Upload & Copy Link", self.upload)
        if self.source_path is not None and self.app is not None:
            m.addAction(icons.sf("folder", "#E5E5EA", 16), "Show in Finder",
                        lambda: self.app.reveal(self.source_path))
        m.exec(self.share_btn.mapToGlobal(self.share_btn.rect().bottomLeft()))

    # ------------------------------------------------------------ style
    def _selected(self):
        return [i for i in self.scene.selectedItems() if isinstance(i, Annot)]

    def apply_style(self, changes: dict):
        """Toolbar style change: restyle the selection (undoable) and remember it for new objects."""
        targets = []
        for it in self._selected():
            closed = isinstance(it, ShapeItem) and it.kind in CLOSED
            if isinstance(it, TextItem):
                if set(changes) & {"color", "fill", "shadow"}:
                    targets.append(it)
                continue
            if "color" in changes and changes["color"] is None and not closed:
                continue  # lines, arrows, loupes always keep a stroke
            if "fill" in changes and not closed:
                continue
            targets.append(it)
        scaled = {k: (v * self.dpr if k == "width" else v) for k, v in changes.items()}
        if targets:
            cmd = StyleCmd(targets, scaled)
            if cmd.entries:
                self.undo.push(cmd)
        for k, v in changes.items():
            self.style[k] = QColor(v) if isinstance(v, QColor) else v
        if isinstance(changes.get("color"), QColor):
            settings().set("annotate/color", changes["color"].name())
        if "width" in changes:
            settings().set("annotate/width", int(round(changes["width"])))
        self._refresh_style_buttons()

    def apply_text_style(self, changes: dict):
        for k, v in changes.items():
            self.text_style[k] = QColor(v) if isinstance(v, QColor) else v
        items = [i for i in self.scene.selectedItems() if isinstance(i, TextItem)]
        if items:
            cmd = StyleCmd(items, {("text_color" if k == "color" else k): v for k, v in changes.items()})
            if cmd.entries:
                self.undo.push(cmd)
        if "size" in changes:
            settings().set("annotate/font_size", int(changes["size"]))

    # ------------------------------------------------------------ undo / redo
    def _editing_text(self) -> TextItem | None:
        f = self.scene.focusItem()
        return f if isinstance(f, TextItem) and f.editing() else None

    def do_undo(self):
        if self.canvas.drawing is not None or self.canvas.resizing is not None:
            return
        t = self._editing_text()
        if t is not None:
            if t.document().isUndoAvailable():
                t.document().undo()       # undo typing first, like any text field
                return
            t.clearFocus()                # nothing typed: finish the box, then undo the last step
        self.undo.undo()

    def do_redo(self):
        if self.canvas.drawing is not None or self.canvas.resizing is not None:
            return
        t = self._editing_text()
        if t is not None:
            if t.document().isRedoAvailable():
                t.document().redo()
                return
            t.clearFocus()
        self.undo.redo()

    def context_menu(self):
        m = dark_menu(self)
        u = m.addAction((f"Undo {self.undo.undoText()}" if self.undo.canUndo() else "Undo") + "\t⌘Z", self.do_undo)
        u.setEnabled(self.undo.canUndo())
        r = m.addAction((f"Redo {self.undo.redoText()}" if self.undo.canRedo() else "Redo") + "\t⌘Y", self.do_redo)
        r.setEnabled(self.undo.canRedo())
        m.addSeparator()
        sel = self._selected()
        if sel:
            m.addAction("Delete\t⌫", lambda: self.undo.push(RemoveCmd(self, sel)))
        m.addAction("Select All\t⌘A", self._select_all)
        if self.undo.index() > 0:
            m.addSeparator()
            m.addAction("Revert to Original", lambda: self.undo.setIndex(0))
        return m

    # ------------------------------------------------------------ tools
    def tool_cursor(self):
        return {"select": Qt.ArrowCursor, "text": Qt.IBeamCursor}.get(self.tool, Qt.CrossCursor)

    def set_tool(self, name: str):
        self.tool = name
        for tool, b in self.tool_buttons.items():
            b.setChecked(tool == name)
        self.shapes_btn.setChecked(name in SHAPE_TOOLS)
        self.canvas.setDragMode(QGraphicsView.RubberBandDrag if name == "select" else QGraphicsView.NoDrag)
        self.canvas.viewport().setCursor(self.tool_cursor())

    def next_z(self) -> float:
        self._z += 1
        return self._z

    def next_counter(self) -> int:
        nums = [i.number for i in self.scene.items() if isinstance(i, CounterItem)]
        return max(nums, default=0) + 1

    def new_text(self, pos: QPointF, text: str = "Text") -> TextItem:
        item = TextItem(pos, self.text_style, self.dpr, on_commit=self.text_committed)
        if self.style.get("shadow"):
            item.shadow = True
            item.apply_shadow()
        item.setPlainText(text)
        item.setZValue(self.next_z())
        self.scene.addItem(item)
        self.scene.clearSelection()
        item.setSelected(True)
        item.start_editing(select_all=True)
        return item

    def text_committed(self, item: TextItem):
        if item.scene() is None:
            return
        text = item.toPlainText()
        if not item.registered:
            if text.strip():
                item.registered = True
                self.undo.push(AddCmd(self, item))
            else:
                self.scene.removeItem(item)
            return
        if text == item.text_before:
            return
        if not text.strip():
            item.setPlainText(item.text_before)   # Undo brings the old words back
            self.undo.push(RemoveCmd(self, [item]))
        else:
            self.undo.push(TextCmd(item, item.text_before, text))
        item.text_before = text

    def recognize_sketch(self, stroke: ShapeItem) -> ShapeItem:
        found = recognize(stroke.points)
        if not found:
            return stroke
        self.scene.removeItem(stroke)
        if found[0] == "line":
            item = ShapeItem("line", found[1], {**self.style, "fill": None}, self.dpr)
            item.set_end(found[2])
        else:
            r = found[1]
            item = ShapeItem(found[0], r.topLeft(), {**self.style, "fill": None}, self.dpr)
            item.set_end(r.bottomRight())
        item.setZValue(stroke.zValue())
        self.scene.addItem(item)
        return item

    def insert_signature(self, sig: dict, color: QColor):
        item = SignatureItem(self.scene.sceneRect().center(), sig["strokes"], sig.get("aspect", 3.0),
                             {"color": color, "width": self.style["width"]}, self.dpr)
        item.setZValue(self.next_z())
        self.scene.addItem(item)
        self.undo.push(AddCmd(self, item))
        self.scene.clearSelection()
        item.setSelected(True)
        self.set_tool("select")

    def create_signature(self):
        dlg = SignatureDialog(self)
        if dlg.exec() and (sig := dlg.result_signature()):
            sigs = load_signatures()
            sigs.insert(0, sig)
            save_signatures(sigs[:6])
            self.insert_signature(sig, self.style["color"] or QColor("black"))

    def rotate_left(self):
        self.undo.push(RotateCmd(self, self.rotation, (self.rotation - 90) % 360))

    def set_rotation(self, deg: int):
        self.rotation = deg % 360
        self.canvas.user_zoomed = False
        self.canvas.fit()

    def set_crop(self, rect: QRectF):
        self.scene.setSceneRect(rect)
        self.dim.refresh()
        self.canvas.user_zoomed = False
        self.canvas.fit()
        if self.tool == "crop":
            self.set_tool("select")

    def edit_description(self):
        text, ok = QInputDialog.getMultiLineText(
            self, "Image Description",
            "Describe this image for people who use VoiceOver. PyShot saves it inside the PNG.", self.description)
        if ok:
            self.description = text.strip()
            self.desc_btn.setIcon(icons.sf("description", "#0A84FF" if self.description else ICON, 22))

    def _size_to_image(self):
        from .widgets import active_screen
        scr = active_screen().availableGeometry()
        w = self.base_image.width() / self.dpr + 80
        h = self.base_image.height() / self.dpr + 54 + 80
        w = int(max(self.minimumSizeHint().width(), 900, min(w, scr.width() * 0.92)))
        h = int(max(460, min(h, scr.height() * 0.9)))
        self.resize(w, h)
        self.move(scr.center().x() - w // 2, scr.center().y() - h // 2)

    def _reset_zoom(self):
        self.canvas.user_zoomed = False
        self.canvas.fit()

    def _select_all(self):
        for it in self.scene.items():
            if it.flags() & QGraphicsItem.ItemIsSelectable:
                it.setSelected(True)

    # ------------------------------------------------------------ output
    def render(self) -> QImage:
        focus = self.scene.focusItem()
        if focus is not None:
            focus.clearFocus()
        selected = self.scene.selectedItems()
        self.scene.clearSelection()
        r = self.scene.sceneRect()
        out = QImage(int(round(r.width())), int(round(r.height())), QImage.Format_ARGB32_Premultiplied)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.scene.render(p, QRectF(out.rect()), r)
        p.end()
        if self.rotation:
            out = out.transformed(QTransform().rotate(self.rotation), Qt.SmoothTransformation)
        if self.description:
            out.setText("Description", self.description)
        for it in selected:
            if it.scene() is self.scene:
                it.setSelected(True)
        return out

    def export_temp(self) -> Path:
        path = new_capture_path("png", prefix="Markup")
        self.render().save(str(path), "PNG")
        return path

    def copy(self):
        QApplication.clipboard().setImage(self.render())
        if self.app:
            self.app.hud.message("Copied")

    def save_as(self):
        if self.app:
            self.app.save_image_as(self.render(), parent=self)

    def pin(self):
        if self.app:
            self.app.pin_image(self.render(), self.dpr)

    def upload(self):
        if self.app:
            self.app.upload_path(self.export_temp())

    def share_system(self):
        path = self.export_temp()
        if not macos.share_files(self.share_btn, [str(path)], self.share_btn.rect()):
            self.copy()

    def trash(self):
        if self.source_path is None:
            return
        self._done = True
        self.trash_requested.emit()
        self.close()

    def finish(self):
        self._done = True
        self.done.emit(self.render())
        self.close()

    def closeEvent(self, e):
        if not self._done and self.undo.count() and not self.undo.isClean():
            r = QMessageBox.question(self, "PyShot", "Keep your markup changes?",
                                     QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, QMessageBox.Save)
            if r == QMessageBox.Cancel:
                e.ignore()
                return
            if r == QMessageBox.Save:
                self._done = True
                self.done.emit(self.render())
        super().closeEvent(e)

    # ------------------------------------------------------------ frameless glass window
    def showEvent(self, e):
        super().showEvent(e)
        if not self._glass:
            self._glass = macos.add_glass_background(self, RADIUS)
            self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), RADIUS, RADIUS)
        p.fillPath(path, QColor(22, 22, 24, 90) if self._glass else QColor(38, 38, 42, 250))
        p.setPen(QPen(QColor(255, 255, 255, 30), 1))
        p.drawPath(path)

    def _edges(self, pos) -> Qt.Edges:
        edges = Qt.Edges()
        if pos.x() <= EDGE:
            edges |= Qt.LeftEdge
        if pos.x() >= self.width() - EDGE:
            edges |= Qt.RightEdge
        if pos.y() <= EDGE:
            edges |= Qt.TopEdge
        if pos.y() >= self.height() - EDGE:
            edges |= Qt.BottomEdge
        return edges

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        edges = self._edges(e.position().toPoint())
        handle = self.windowHandle()
        if edges:
            if handle is None or not handle.startSystemResize(edges):
                self._resize = (edges, e.globalPosition().toPoint(), self.geometry())
        elif handle is not None:
            handle.startSystemMove()

    def mouseMoveEvent(self, e):
        if self._resize is not None:
            edges, start, geo = self._resize
            d = e.globalPosition().toPoint() - start
            g = QRect(geo)
            if edges & Qt.LeftEdge:
                g.setLeft(min(geo.left() + d.x(), geo.right() - self.minimumWidth()))
            if edges & Qt.RightEdge:
                g.setRight(geo.right() + d.x())
            if edges & Qt.TopEdge:
                g.setTop(min(geo.top() + d.y(), geo.bottom() - 300))
            if edges & Qt.BottomEdge:
                g.setBottom(geo.bottom() + d.y())
            if g.width() >= 600 and g.height() >= 300:
                self.setGeometry(g)
            return
        edges = self._edges(e.position().toPoint())
        horiz = bool(edges & (Qt.LeftEdge | Qt.RightEdge))
        vert = bool(edges & (Qt.TopEdge | Qt.BottomEdge))
        if horiz and vert:
            main_diag = edges in (Qt.LeftEdge | Qt.TopEdge, Qt.RightEdge | Qt.BottomEdge)
            self.setCursor(Qt.SizeFDiagCursor if main_diag else Qt.SizeBDiagCursor)
        elif horiz:
            self.setCursor(Qt.SizeHorCursor)
        elif vert:
            self.setCursor(Qt.SizeVerCursor)
        else:
            self.unsetCursor()

    def mouseReleaseEvent(self, _e):
        self._resize = None

    def open(self):
        self.show()
        self.raise_()
        macos.activate_app()
        self.activateWindow()
        self.canvas.setFocus()
        self.canvas.fit()
