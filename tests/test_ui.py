"""Offscreen smoke tests for every PyShot window. Set PYSHOT_SHOTS=<dir> to save renders for review."""
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter  # noqa: E402

SHOTS = os.environ.get("PYSHOT_SHOTS")


def save(widget_or_image, name):
    if not SHOTS:
        return
    Path(SHOTS).mkdir(parents=True, exist_ok=True)
    img = widget_or_image if isinstance(widget_or_image, QImage) else widget_or_image.grab().toImage()
    img.save(str(Path(SHOTS) / f"{name}.png"))


def sample_image(w=1200, h=760):
    img = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor("#F7F7FA"))
    g.setColorAt(1, QColor("#E3E6F0"))
    p.fillRect(img.rect(), g)
    p.fillRect(0, 0, w, 70, QColor("#2B2D42"))
    p.setPen(QColor("white"))
    f = p.font()
    f.setPixelSize(34)
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(30, 0, 600, 70), Qt.AlignVCenter, "Measure objects")
    for i in range(6):
        p.fillRect(60, 130 + i * 90, 480 - i * 30, 26, QColor("#9AA0B5"))
        p.fillRect(60, 165 + i * 90, 300 + i * 20, 16, QColor("#C9CDD9"))
    p.fillRect(700, 140, 420, 300, QColor("#FF6B6B"))
    p.fillRect(740, 180, 160, 30, QColor("white"))
    p.end()
    return img


def test_settings_are_isolated(tmp_path):
    from pyshot.config import settings
    assert settings()._q.fileName().startswith(str(tmp_path))


def test_config_filename_and_unique(tmp_path):
    from pyshot.config import make_filename, unique_path
    name = make_filename("png")
    assert name.startswith("PyShot ") and name.endswith(".png") and "/" not in name
    (tmp_path / "a.png").write_bytes(b"x")
    assert unique_path(tmp_path, "a.png").name == "a (2).png"


def test_hotkey_strings():
    from pyshot.config import DEFAULTS
    from pyshot.hotkeys import describe, parse
    sc = DEFAULTS["shortcuts/capture_area"]
    assert parse(sc) == (0x1000 | 0x0200, 0x15, "4")
    assert describe(sc) == "⌃⇧4"
    assert parse("") is None


def test_editor_markup_tools_render_and_undo(qapp):
    from pyshot import editor as E
    from pyshot import markup_items as M
    ed = E.Editor(sample_image(), dpr=2.0)
    ed.resize(1100, 760)
    ed.show()
    sc = ed.scene
    red, blue = QColor("#FF3B30"), QColor("#007AFF")
    style = {"color": red, "fill": None, "width": 3, "dash": "solid", "shadow": False}

    def add(item):
        item.setZValue(ed.next_z())
        sc.addItem(item)
        ed.undo.push(M.AddCmd(ed, item))
        return item

    def shape(kind, a, b, **kw):
        it = M.ShapeItem(kind, QPointF(*a), {**style, **kw}, 2.0)
        it.set_end(QPointF(*b))
        return add(it)

    arrow = shape("arrow", (620, 560), (760, 360))
    rect = shape("rect", (50, 120), (560, 250))
    shape("rounded", (40, 640), (300, 740), color=blue, fill=QColor(0, 122, 255, 60), dash="dash")
    shape("oval", (900, 470), (1150, 600), color=blue, shadow=True)
    shape("bubble", (330, 600), (620, 730), color=QColor("black"), fill=QColor("white"))
    shape("star", (1000, 620), (1100, 720), color=QColor("#FFCC00"), fill=QColor("#FFCC00"))
    shape("polygon", (880, 620), (980, 720), color=QColor("#34C759"))
    shape("line", (600, 100), (1150, 100), width=5, dash="dot")
    hl = M.ShapeItem("highlighter", QPointF(60, 400), {**style, "color": QColor("#FFCC00")}, 2.0)
    for x in range(60, 420, 12):
        hl.add_point(QPointF(x, 400))
    add(hl)
    pen = M.ShapeItem("pen", QPointF(800, 650), style, 2.0)
    for i in range(30):
        pen.add_point(QPointF(800 + i * 8, 650 + (i % 5) * 6))
    add(pen)
    pix = M.PixelateItem(QPointF(60, 300), ed.base_image, 2.0)
    pix.set_end(QPointF(420, 360))
    add(pix)
    spot = M.SpotlightItem(QPointF(690, 130), ed.dim, 2.0)
    spot.set_end(QPointF(1130, 450))
    add(spot)
    loupe = M.LoupeItem(QPointF(700, 150), ed.base_image, style, 2.0)
    loupe.set_end(QPointF(900, 350))
    add(loupe)
    for n, (x, y) in enumerate([(40, 110), (690, 120)], 1):
        add(M.CounterItem(QPointF(x, y), n, red, 26, 2.0))
    text = M.TextItem(QPointF(640, 520), {**ed.text_style, "color": QColor("white"), "outline": True}, 2.0)
    text.setPlainText("This is so cool!")
    add(text)
    sig = M.SignatureItem(QPointF(250, 520), [[[0, 1], [0.2, 0], [0.4, 1], [0.6, 0], [1, 0.6]]], 3.0,
                          {"color": QColor("black"), "width": 3}, 2.0)
    add(sig)
    assert ed.next_counter() == 3

    out = ed.render()
    assert out.size() == ed.base_image.size()
    save(out, "editor_render")
    save(ed, "editor_window")

    # undo everything → back to the plain image; redo restores
    n = ed.undo.count()
    for _ in range(n):
        ed.undo.undo()
    plain = ed.render()
    assert plain.convertToFormat(QImage.Format_RGB32) == ed.base_image.convertToFormat(QImage.Format_RGB32)
    for _ in range(n):
        ed.undo.redo()
    assert ed.render() == out

    # crop, rotate, style and resize are all undoable
    ed.undo.push(M.CropCmd(ed, sc.sceneRect(), QRectF(600, 100, 560, 400)))
    assert (ed.render().width(), ed.render().height()) == (560, 400)
    ed.rotate_left()
    assert (ed.render().width(), ed.render().height()) == (400, 560)
    ed.undo.undo()
    ed.undo.undo()
    assert ed.render().size() == ed.base_image.size()
    ed.undo.push(M.StyleCmd([rect], {"color": QColor("#34C759"), "width": 12.0}))
    assert rect.width == 12 and rect.color == QColor("#34C759")
    ed.undo.undo()
    assert rect.width == 6 and rect.color == red
    old = arrow.geometry()
    arrow.move_handle(1, QPointF(900, 300))
    ed.undo.push(M.ResizeCmd(ed, arrow, old, arrow.geometry()))
    assert arrow.p2 == QPointF(900, 300)
    ed.undo.undo()
    assert arrow.p2 == QPointF(760, 360)

    # toolbar style applies to the selection
    sc.clearSelection()
    rect.setSelected(True)
    ed.apply_style({"fill": QColor("#FFCC00")})
    assert rect.fill == QColor("#FFCC00")
    ed.apply_style({"color": None})
    assert rect.color is None
    arrow.setSelected(True)
    ed.apply_style({"color": None})       # an arrow never loses its color
    assert arrow.color == red

    # description goes into the PNG
    ed.description = "Settings window"
    assert ed.render().text("Description") == "Settings window"
    ed._done = True
    ed.close()


def test_editor_click_inserts_default_shape_and_trash(qapp):
    from PySide6.QtTest import QTest
    from pyshot import editor as E
    from pyshot import markup_items as M
    ed = E.Editor(sample_image(), dpr=2.0, source_path=Path("/nonexistent/shot.png"))
    ed.resize(1100, 760)
    ed.show()
    qapp.processEvents()
    ed.set_tool("oval")
    vp = ed.canvas.viewport()
    QTest.mouseClick(vp, Qt.LeftButton, pos=vp.rect().center())
    ovals = [i for i in ed.scene.items() if isinstance(i, M.ShapeItem) and i.kind == "oval"]
    assert len(ovals) == 1 and ovals[0].rect().width() == 220 and ed.undo.count() == 1
    ed.set_tool("rect")
    a = vp.rect().center() + QPoint(-200, -150)
    QTest.mousePress(vp, Qt.LeftButton, pos=a)
    QTest.mouseMove(vp, a + QPoint(60, 40))
    QTest.mouseRelease(vp, Qt.LeftButton, pos=a + QPoint(120, 80))
    rects = [i for i in ed.scene.items() if isinstance(i, M.ShapeItem) and i.kind == "rect"]
    assert len(rects) == 1 and rects[0].rect().width() > 100
    assert ed.trash_btn.isEnabled()
    hits = []
    ed.trash_requested.connect(lambda: hits.append(1))
    ed.trash()
    assert hits == [1]


def test_editor_undo_redo_buttons_shortcuts_and_history(qapp):
    from PySide6.QtTest import QTest
    from pyshot import editor as E
    from pyshot import markup_items as M
    ed = E.Editor(sample_image(), dpr=2.0)
    ed.show()
    ed.activateWindow()
    qapp.processEvents()
    assert not ed.undo_btn.isEnabled() and not ed.redo_btn.isEnabled()
    style = {"color": QColor("#FF3B30"), "fill": None, "width": 3, "dash": "solid", "shadow": False}

    def add(kind, a, b):
        it = M.ShapeItem(kind, QPointF(*a), style, 2.0)
        it.set_end(QPointF(*b))
        ed.scene.addItem(it)
        ed.undo.push(M.AddCmd(ed, it))
        return it

    rect = add("rect", (100, 100), (400, 300))
    arrow = add("arrow", (500, 500), (700, 300))
    assert ed.undo_btn.isEnabled() and "Add Arrow" in ed.undo_btn.toolTip()

    # toolbar buttons
    ed.undo_btn.click()
    assert arrow.scene() is None and ed.redo_btn.isEnabled() and "Add Arrow" in ed.redo_btn.toolTip()
    ed.redo_btn.click()
    assert arrow.scene() is ed.scene

    # ⌘Z undo, ⌘Y redo, ⇧⌘Z redo (Qt's Ctrl is the ⌘ key on macOS)
    QTest.keyClick(ed.canvas, Qt.Key_Z, Qt.ControlModifier)
    assert arrow.scene() is None
    QTest.keyClick(ed.canvas, Qt.Key_Y, Qt.ControlModifier)
    assert arrow.scene() is ed.scene
    QTest.keyClick(ed.canvas, Qt.Key_Z, Qt.ControlModifier)
    QTest.keyClick(ed.canvas, Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
    assert arrow.scene() is ed.scene

    # arrow-key nudges merge into one undo step
    ed.scene.clearSelection()
    rect.setSelected(True)
    before = ed.undo.count()
    for _ in range(5):
        QTest.keyClick(ed.canvas, Qt.Key_Right)
    assert ed.undo.count() == before + 1 and rect.pos() == QPointF(10, 0)
    assert ed.undo.undoText() == "Move Rectangle"
    ed.do_undo()
    assert rect.pos() == QPointF(0, 0)

    # styles have readable names
    ed.apply_style({"color": QColor("#34C759")})
    assert ed.undo.undoText() == "Change Color"

    # typing in an existing text box is undoable
    text = ed.new_text(QPointF(300, 600), "Hello")
    text.clearFocus()
    assert text.registered and ed.undo.undoText() == "Add Text"
    text.start_editing()
    text.setPlainText("Hello world")
    text.clearFocus()
    assert ed.undo.undoText() == "Edit Text"
    ed.do_undo()
    assert text.toPlainText() == "Hello"
    ed.do_redo()
    assert text.toPlainText() == "Hello world"

    # history menus jump several steps; the right-click menu names the next step
    menu = E.dark_menu(ed)
    ed._fill_undo_menu(menu)
    titles = [a.text() for a in menu.actions() if a.text()]
    assert titles[0].startswith("Undo Edit Text") and titles[-1].startswith("Undo All")
    assert titles[2] == "Undo Change Color\t3 steps"
    menu.actions()[2].trigger()                       # three steps back, including the color change
    assert ed.undo.undoText() == "Add Arrow" and text.scene() is None and rect.color == QColor("#FF3B30")
    ed._fill_redo_menu(menu)
    assert [a.text() for a in menu.actions() if a.text()][-1] == "Redo All"
    menu.actions()[-1].trigger()
    assert text.scene() is ed.scene and text.toPlainText() == "Hello world"
    ctx = [a.text() for a in ed.context_menu().actions() if a.text()]
    assert ctx[0] == "Undo Edit Text\t⌘Z" and ctx[1] == "Redo\t⌘Y" and "Revert to Original" in ctx
    save(ed, "editor_undo_toolbar")
    ed.undo.setIndex(0)
    assert ed.undo.isClean()
    ed.close()


def test_sketch_recognition():
    import math
    from pyshot.markup_items import recognize
    circle = [QPointF(200 + 80 * math.cos(t / 30 * 2 * math.pi), 200 + 60 * math.sin(t / 30 * 2 * math.pi))
              for t in range(31)]
    assert recognize(circle)[0] == "oval"
    square = ([QPointF(x, 0) for x in range(0, 100, 5)] + [QPointF(100, y) for y in range(0, 100, 5)]
              + [QPointF(x, 100) for x in range(100, 0, -5)] + [QPointF(0, y) for y in range(100, -1, -5)])
    assert recognize(square)[0] == "rect"
    line = [QPointF(x, x * 0.5 + (x % 3)) for x in range(0, 200, 5)]
    assert recognize(line)[0] == "line"
    scribble = [QPointF(x, 40 * math.sin(x / 7)) for x in range(0, 200, 3)]
    assert recognize(scribble) is None


def test_markup_popovers_and_signatures(qapp, tmp_path, monkeypatch):
    from pyshot import markup_ui as U
    monkeypatch.setattr(U, "SIGNATURES_FILE", tmp_path / "sigs.json")
    for w in (U.ColorPopover(QColor("#FF3B30"), True, "Border Color"), U.LineStylePopover(3, "dash", True),
              U.TextStylePopover({"family": "Helvetica Neue", "size": 18, "color": QColor("red"), "bold": True,
                                  "italic": False, "underline": False, "align": "center", "outline": False}),
              U.SignPopover([])):
        w.show()
        assert w.sizeHint().width() > 50
        save(w, type(w).__name__)
    strokes = [[QPointF(10, 50), QPointF(40, 10), QPointF(70, 50)], [QPointF(80, 30), QPointF(130, 30)]]
    norm, aspect = U.normalize_strokes(strokes)
    assert abs(aspect - 3.0) < 0.01 and norm[0][0] == [0.0, 1.0]
    U.save_signatures([{"strokes": norm, "aspect": aspect}])
    assert len(U.load_signatures()) == 1
    assert not U.signature_pixmap(U.load_signatures()[0], QColor("black")).isNull()


def test_quick_access_card_and_hud(qapp, tmp_path):
    from pyshot.overlay import Capture, QuickAccess
    from pyshot.widgets import HUD

    class FakeApp:
        def __getattr__(self, name):
            return lambda *a, **k: None

    path = tmp_path / "shot.png"
    sample_image().save(str(path))
    qa = QuickAccess(FakeApp())
    card = qa.add(Capture(path, "image"))
    save(card, "card_idle")
    card.enterEvent(None)
    assert card.copy_btn.isVisible() and card.save_btn.isVisible()
    save(card, "card_hover")
    card.set_status("uploading", 0.6)
    save(card, "card_uploading")
    card.set_status("Link copied")
    save(card, "card_done")
    # stacking: a second card sits above the first, both on the left side
    card2 = qa.add(Capture(path, "image"))
    assert len(qa.cards) == 2
    card2._anim.setCurrentTime(card2._anim.duration())
    card._anim.setCurrentTime(card._anim.duration())
    assert card2.y() > card.y() and card2.x() == card.x()
    scr = qapp.primaryScreen().availableGeometry()
    assert card.x() < scr.center().x()

    hud = HUD()
    hud.message("Link copied")
    save(hud, "hud_message")
    hud.progress("Creating GIF…", 0.45)
    save(hud, "hud_progress")


def test_selector_frozen_paint(qapp):
    from pyshot.selector import SelectionSession, SelectorWindow
    screen = qapp.primaryScreen()
    g = screen.geometry()
    frozen = sample_image(g.width() * 2, g.height() * 2)
    got = {}
    sess = SelectionSession("screenshot", lambda *a: got.setdefault("done", a), freeze=False)
    w = SelectorWindow(sess, screen, frozen)
    sess.windows.append(w)
    w.setGeometry(g)
    w.show()
    w.mouse = w.rect().center()
    from PySide6.QtCore import QPoint
    w.origin, w.current = QPoint(120, 140), QPoint(520, 420)
    save(w, "selector")
    sel = w.selection()
    assert (sel.width(), sel.height()) == (401, 281)
    sess.finish(w, sel)
    qapp.processEvents()


def test_record_panel_and_trimbar(qapp):
    from pyshot.record_ui import RecordPanel, TrimBar
    p = RecordPanel(617, 420)
    p.show()
    assert p.w_spin.value() == 617 and p.h_spin.value() == 420
    save(p, "record_panel")
    thumbs = [sample_image(160, 100) for _ in range(8)]
    bar = TrimBar(12.0, thumbs)
    bar.resize(600, 70)
    bar.start, bar.end, bar.pos = 2.0, 9.5, 4.0
    save(bar, "trim_bar")


def test_pin_and_backdrop(qapp):
    from pyshot.capture import backdrop
    from pyshot.pin import PinWindow
    pin = PinWindow(sample_image(800, 500), 2.0)
    assert (pin.width(), pin.height()) == (400, 250)
    pin.set_zoom(2.0)
    assert pin.width() == 800
    pin.close()
    out = backdrop(sample_image(800, 500), "gradient", 0, 64, True, None, 2.0)
    assert (out.width(), out.height()) == (800 + 256, 500 + 256)
    save(out, "window_backdrop")


def test_preferences_pages(qapp):
    from pyshot.preferences import PAGES, Preferences
    prefs = Preferences()
    prefs.show()
    assert prefs.stack.count() == len(PAGES)
    for i, (name, _icon) in enumerate(PAGES):
        prefs.stack.setCurrentIndex(i)
        save(prefs, f"prefs_{i}_{name.replace(' ', '_').lower()}")
    prefs.close()


def test_scroll_panel_and_frame(qapp):
    from pyshot.scrolling import RegionFrame, ScrollPanel
    frame = RegionFrame(QRect(100, 100, 400, 300), qapp.primaryScreen())
    frame.show()
    save(frame, "region_frame")
    panel = ScrollPanel()
    panel.show()
    save(panel, "scroll_panel")


def test_icons_all_paint(qapp):
    from pyshot import icons
    names = ["select", "crop", "rect", "filled", "ellipse", "line", "arrow", "text", "pixelate", "spotlight",
             "counter", "pen", "highlighter", "undo", "redo", "pin", "copy", "cloud", "save", "close", "edit",
             "trim", "mic", "mic_off", "settings", "expand", "play", "pause", "check", "folder", "stop", "record",
             "tray", "tray_rec"]
    sheet = QImage(len(names) * 44, 44, QImage.Format_ARGB32_Premultiplied)
    sheet.fill(QColor("#232327"))
    p = QPainter(sheet)
    for i, n in enumerate(names):
        pm = icons.pixmap(n, "#ECECEF", 20)
        assert not pm.isNull()
        p.drawPixmap(i * 44 + 2, 2, 40, 40, pm)
    p.end()
    save(sheet, "icons")
    save(icons.app_icon_pixmap(256).toImage(), "app_icon")


def test_logo_mark_levels_icon_and_monogram(qapp):
    from pyshot import icons, logo

    def ink(img):
        """Share of pixels that carry paint."""
        n = 0
        for y in range(0, img.height(), 4):
            for x in range(0, img.width(), 4):
                n += img.pixelColor(x, y).alpha() > 40
        return n / ((img.width() // 4 + 1) * (img.height() // 4 + 1))

    assert logo.level_for(1024) == "full" and logo.level_for(96) == "medium" and logo.level_for(32) == "simple"
    for level in logo.LEVELS:
        paths, width = logo.mark_paths(level)
        assert len(paths) == 4 * logo.LEVELS[level]["n"] + len(logo.LEVELS[level]["rings"])
        img = logo.render_svg(logo.mark_svg(level=level), 256)
        assert 0.04 < ink(img) < 0.5, level
        assert img.pixelColor(128, 128).alpha() == 0       # the centre stays open: lines only, no solid core
        save(img, f"logo_mark_{level}")
    icon = logo.app_icon_image(512)
    assert icon.size().width() == 512 and icon.pixelColor(256, 140).alpha() == 255
    assert icon.pixelColor(4, 4).alpha() == 0              # transparent outside the squircle
    assert not icons.app_icon_pixmap(64).isNull()
    tray = icons.tray_icon()
    assert tray.isMask() and not tray.pixmap(18, 18).isNull()
    mono = logo.render_svg(logo.monogram_svg(), 256)
    assert 0.02 < ink(mono) < 0.5
    save(logo.app_icon_image(1024), "logo_app_icon")


def test_cloud_link_extraction():
    from pyshot.cloud import extract_link
    assert extract_link('{"data": {"link": "https://x.io/a"}}', "data.link") == "https://x.io/a"
    assert extract_link("https://x.io/b\n", "url") == "https://x.io/b"
    assert extract_link('{"files": [{"url": "https://x.io/c"}]}', "files.0.url") == "https://x.io/c"


def test_a_command_may_open_a_dialog(qapp):
    """`python -m pyshot --prefs` hangs up at once, while the dialog it opened is still running."""
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtNetwork import QLocalSocket
    from pyshot.app import _receive_commands
    name, seen = f"pyshot-test-{os.getpid()}", []

    def handle(cmd):
        dialog = QEventLoop()
        QTimer.singleShot(30, dialog.quit)
        dialog.exec()
        seen.append(cmd)
    server = _receive_commands(name, handle)
    for _ in range(5):
        sock = QLocalSocket()
        sock.connectToServer(name)
        assert sock.waitForConnected(1000)
        sock.write(b"prefs")
        sock.waitForBytesWritten(1000)
        sock.disconnectFromServer()
        wait = QEventLoop()
        QTimer.singleShot(80, wait.quit)
        wait.exec()
    server.close()
    assert seen == ["prefs"] * 5
