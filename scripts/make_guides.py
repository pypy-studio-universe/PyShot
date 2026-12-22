"""Render PyShot's how-to clips: installing it, and one short clip for every feature.

    python scripts/make_guides.py                    # all of them
    python scripts/make_guides.py pin record         # only these
    python scripts/make_guides.py --stills DIR pin 3 8.5   # single frames as PNG, for review

Writes media/guides/<name>.mp4 (1080p, with sound) and docs/images/guides/<name>.gif (the steps only, silent).
Every feature clip has the same three parts: the problem and why the feature helps, the steps, and a reminder of the
shortcut. The PyShot windows are real ones, rendered without showing them; the other apps and their data are made up.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from collections import defaultdict
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_FONT_DPI", "72")          # points are pixels, as on a Mac

import make_intro as I  # noqa: E402  (it prepares Qt for rendering without a screen, so it comes first)
from make_intro import (APP, FPS, GRAY, INK, PAPER, SEL, WIN, H, W, clamp, draw_image, ease_back, ease_io, ease_out,
                        font, lerp, lerp_pt, lerp_rect, prog, shadow, text_w)
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QRegion
from PySide6.QtWidgets import QComboBox, QMenu, QPushButton, QWidget

from pyshot import config, logo

ROOT = I.ROOT
TMP = Path(I._TMP.name)
CARD_S, END_S = 6.2, 2.4            # seconds for the opening and closing cards
CARD_SCALE = 1.6
WORKERS = 4
BLUE = QColor("#0A84FF")
SCREEN = SimpleNamespace(geometry=lambda: QRect(0, 0, W, H))
HINTS = QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform


# ---------------------------------------------------------------- drawing helpers

def canvas(w=W, h=H, fmt=QImage.Format_RGB32) -> tuple[QImage, QPainter]:
    img = QImage(int(w), int(h), fmt)
    img.fill(Qt.transparent if fmt != QImage.Format_RGB32 else Qt.white)
    p = QPainter(img)
    p.setRenderHints(HINTS)
    return img, p


def smooth(img: QImage, w=W, h=H) -> QImage:
    return img.scaled(int(w), int(h), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def blurred(img: QImage) -> QImage:
    return smooth(smooth(img, W // 14, H // 14))


def crop(big: QImage, r: QRectF, radius=0.0) -> QImage:
    """A piece of a 2× picture, as a capture would give it."""
    out = big.copy(QRect(int(r.x() * 2), int(r.y() * 2), int(r.width() * 2), int(r.height() * 2)))
    if radius:
        cut, p = canvas(out.width(), out.height(), QImage.Format_ARGB32_Premultiplied)
        path = QPainterPath()
        path.addRoundedRect(QRectF(out.rect()), radius * 2, radius * 2)
        p.setClipPath(path)
        p.drawImage(0, 0, out)
        p.end()
        out = cut
    out.setDevicePixelRatio(2)
    return out


def text(p, x, y, s, px, color=INK, style="Demi Bold"):
    p.setPen(color)
    p.setFont(font(px, style))
    p.drawText(QPointF(x, y), s)


def two_lines(s, f, wide) -> list[str]:
    """Break a sentence that's too long for one line where both halves come out about equal."""
    if text_w(f, s) <= wide:
        return [s]
    words = s.split()
    cuts = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    return list(min(cuts, key=lambda c: max(text_w(f, c[0]), text_w(f, c[1]))))


def box(p, r: QRectF, radius, fill, pen=None):
    p.setPen(pen or Qt.NoPen)
    p.setBrush(QColor(fill) if isinstance(fill, str) else fill)
    p.drawRoundedRect(r, radius, radius)


def window(p, r: QRectF, title: str, dark=False, bar=44, body=None):
    """A made-up app window. Returns the area below the title bar; the caller restores the painter."""
    shadow(p, r, 14, 1.4, 18)
    path = QPainterPath()
    path.addRoundedRect(r, 14, 14)
    p.save()
    p.setClipPath(path, Qt.IntersectClip)
    p.fillRect(r, QColor(body or ("#1E1E1E" if dark else "white")))
    p.fillRect(QRectF(r.x(), r.y(), r.width(), bar), QColor("#2B2B2D" if dark else "#F6F6F8"))
    p.setPen(Qt.NoPen)
    for i, col in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        p.setBrush(QColor(col))
        p.drawEllipse(QPointF(r.x() + 24 + 22 * i, r.y() + bar / 2), 7, 7)
    p.setPen(QColor("#DADADF" if dark else "#3A3A3C"))
    p.setFont(font(17))
    p.drawText(QRectF(r.x(), r.y(), r.width(), bar), Qt.AlignCenter, title)
    return r.adjusted(0, bar, 0, 0)


def desktop(draw=None, icons=None, app="Analytics", pyshot=True) -> QImage:
    """The whole screen at 2×: wallpaper, optional icons, an app, and the menu bar with PyShot in it."""
    big, p = canvas(W * 2, H * 2)
    p.scale(2, 2)
    I.wallpaper(p, W, H)
    if icons:
        icons(p)
    if draw:
        draw(p)
    I.menubar(p, kit.mark if pyshot else QImage(), None, kit.menu_icons, app)
    p.end()
    return big


def step(p, s, start, end, n, label, keys=None, y=1000):
    """The caption with its step number and, if there is one, the shortcut."""
    a = ease_out(prog(s, start, start + 0.3)) * (1 - prog(s, end - 0.2, end))
    if a <= 0:
        return
    f, kf = font(34), font(28)
    tw, kw = text_w(f, label), (text_w(kf, keys) + 32) if keys else 0
    left = 74 if n else 36
    w = left + tw + 36 + (kw + 20 if keys else 0) - (6 if keys else 0)
    r = QRectF(W / 2 - w / 2, y - 39 + (1 - a) * 18, w, 78)
    p.save()
    p.setOpacity(p.opacity() * a)
    shadow(p, r, 39, 0.8, 8)
    box(p, r, 39, QColor(17, 17, 17, 238))
    if n:
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(r.x() + 39, r.center().y()), 22, 22)
        p.setPen(INK)
        p.setFont(font(28))
        p.drawText(QRectF(r.x() + 9, r.y(), 60, r.height()), Qt.AlignCenter, str(n))
    p.setPen(QColor("white"))
    p.setFont(f)
    p.drawText(QRectF(r.x() + left, r.y(), tw + 6, r.height()), Qt.AlignVCenter, label)
    if keys:
        kr = QRectF(r.x() + left + tw + 20, r.y() + 16, kw, 46)
        box(p, kr, 11, QColor(255, 255, 255, 30), QPen(QColor(255, 255, 255, 90), 1.5))
        p.setPen(QColor("white"))
        p.setFont(kf)
        p.drawText(kr, Qt.AlignCenter, keys)
    p.restore()


def blend(p, draw, alpha):
    if alpha <= 0:
        return
    img, q = canvas()
    draw(q)
    q.end()
    p.save()
    p.setOpacity(alpha)
    p.drawImage(0, 0, img)
    p.restore()


def flash(p, s, at):
    if at <= s < at + 0.4:
        p.fillRect(QRectF(0, 0, W, H), QColor(255, 255, 255, int(210 * (1 - prog(s, at, at + 0.4)))))


class Pointer:
    """Moves between (time, point) keys; `clicks` are the moments it presses."""

    def __init__(self, keys, clicks=()):
        self.keys, self.clicks = keys, clicks

    def pos(self, s) -> QPointF:
        if s <= self.keys[0][0]:
            return self.keys[0][1]
        for (t0, a), (t1, b) in zip(self.keys, self.keys[1:]):
            if t0 <= s <= t1:
                return lerp_pt(a, b, ease_io(prog(s, t0, t1)))
        return self.keys[-1][1]

    def draw(self, p, s, kind="arrow"):
        press = 0.0
        for c in self.clicks:
            I.click_ring(p, self.pos(c), prog(s, c, c + 0.45), BLUE)
            press = max(press, 1 - abs(s - c) / 0.12)
        I.cursor(p, self.pos(s), kind, press)


# ---------------------------------------------------------------- PyShot's real windows

# the area recorded in the clip: whole cards, whole words, and room for PyShot's panel below it
REC = I.REC = QRectF(622, 212, 886, 532)


class Kit:
    """Things several clips use."""

    @cached_property
    def mark(self):
        return logo.render_svg(logo.mark_svg("#1D1D1F", "simple"), 44)

    @cached_property
    def big_mark(self):
        return logo.render_svg(logo.mark_svg("#111111", "simple"), 320)

    @cached_property
    def menu_icons(self):
        return [I.sf_image(n, 48, QColor("#1D1D1F")) for n in ("battery.75percent", "wifi")]

    @cached_property
    def app_desktop(self):
        return desktop(I.sample_app)

    @cached_property
    def film(self):
        """The intro video's own scenes."""
        return I.Film(I.Assets())

    @cached_property
    def photos(self) -> Path:
        """Preferences and the menu, photographed in their native macOS look by a second process."""
        given = os.environ.get("PYSHOT_GUIDE_PHOTOS")
        return Path(given) if given else photograph(TMP / "photos")

    def photo(self, name) -> QImage:
        return QImage(str(self.photos / f"{name}.png"))

    @cached_property
    def spots(self) -> dict[str, QPointF]:
        lines = (self.photos / "spots.txt").read_text().splitlines()
        return {n: QPointF(float(x), float(y)) for n, x, y in (ln.split() for ln in lines)}


kit = Kit()
_keep = []


def shoot(w: QWidget) -> QImage:
    APP.processEvents()
    return w.grab().toImage()


def paint(w: QWidget, p: QPainter, see_through=False):
    flags = QWidget.RenderFlag.DrawChildren
    if not see_through:
        flags |= QWidget.RenderFlag.DrawWindowBackground
    w.render(p, QPoint(0, 0), QRegion(), flags)


class CardView:
    """A Quick Access card for this image, in every state a clip needs."""

    def __init__(self, img: QImage, kind="image"):
        from pyshot.overlay import Capture, QuickAccess
        path = TMP / f"card{len(_keep)}.png"
        img.save(str(path))
        qa = QuickAccess(I.FakeApp())
        self.card = qa.add(Capture(path, "image", dpr=2.0))
        _keep.append((qa, self.card))
        self.card.show()
        self.idle = shoot(self.card)
        self.card.enterEvent(None)
        self.hover = shoot(self.card)
        w, h = self.card.width() * CARD_SCALE, self.card.height() * CARD_SCALE
        self.rect = QRectF(34, H - 34 - h, w, h)

    def spot(self, button: str) -> QPointF:
        c = QPointF(getattr(self.card, button).geometry().center())
        return QPointF(self.rect.x() + c.x() * CARD_SCALE, self.rect.y() + c.y() * CARD_SCALE)

    def status(self, label, progress=None) -> QImage:
        self.card.set_status(label, progress)
        return shoot(self.card)

    def slide(self, p, s, at, img=None, out=None):
        """The card comes in from the left at `at`, and leaves at `out`."""
        if s < at:
            return
        x = 1 - ease_back(prog(s, at, at + 0.5), 1.2)
        if out is not None:
            x = max(x, ease_io(prog(s, out, out + 0.4)))
        r = self.rect.translated(-(self.rect.right() + 60) * x, 0)
        shadow(p, r, 18, 1.0)
        draw_image(p, img or self.idle, r)


def grow(p, s, at, start: QRectF, img: QImage, back: QImage, box_=QRectF(330, 110, 1260, 760), radius=0):
    """Bring a finished capture to the middle of the screen, so its result can be seen."""
    x = ease_io(prog(s, at, at + 0.65))
    if x <= 0:
        return
    draw_image(p, back, QRectF(0, 0, W, H), x)
    p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(60 * x)))
    d = img.devicePixelRatio() or 1
    size = QRectF(0, 0, img.width() / d, img.height() / d)
    k = min(box_.width() / size.width(), box_.height() / size.height(), 1.35)
    end = QRectF(box_.center().x() - size.width() * k / 2, box_.center().y() - size.height() * k / 2,
                 size.width() * k, size.height() * k)
    r = lerp_rect(start, end, x)
    shadow(p, r, 10, 1.5 * x, 20)
    draw_image(p, img, r, clamp(x * 4))


class LiveSelector:
    """PyShot's real area selector (crosshair, magnifier, live size), painted into the clip."""

    def __init__(self, big: QImage | None, mode: str):
        from pyshot.selector import SelectorWindow
        self.w = SelectorWindow(SimpleNamespace(mode=mode), SCREEN, big)
        self.w.resize(W, H)
        self.w.underMouse = lambda: True
        self.frozen = big is not None

    def paint(self, p, mouse: QPointF, origin: QPointF | None = None):
        self.w.mouse = mouse.toPoint()
        self.w.origin = origin.toPoint() if origin else None
        self.w.current = self.w.mouse if origin else None
        paint(self.w, p, see_through=not self.frozen)


class RegionView:
    """The dashed frame around the area being scrolled or recorded."""

    def __init__(self, region: QRectF):
        from pyshot.scrolling import RegionFrame
        self.w = RegionFrame(region.toRect(), SCREEN)

    def paint(self, p, color="#FFFFFF"):
        self.w.set_color(color)
        paint(self.w, p, see_through=True)


class Prefs:
    """A Preferences page that changes from one state to the next."""

    SCALE = 1.25

    def __init__(self, *names):
        self.imgs = [kit.photo(n) for n in names]
        size = kit.spots[names[0]]
        w, h = size.x() * self.SCALE, size.y() * self.SCALE + 44
        self.rect = QRectF(W / 2 - w / 2, 478 - h / 2, w, h)

    def spot(self, name) -> QPointF:
        c = kit.spots[name]
        return QPointF(self.rect.x() + c.x() * self.SCALE, self.rect.y() + 44 + c.y() * self.SCALE)

    def paint(self, p, s, changes=()):
        inner = window(p, self.rect, "PyShot Preferences", dark=True)
        now = 0
        for i, at in enumerate(changes, 1):
            if s >= at:
                now = i
        if now:
            x = ease_out(prog(s, changes[now - 1], changes[now - 1] + 0.2))
            if x < 1:
                draw_image(p, self.imgs[now - 1], inner)
            draw_image(p, self.imgs[now], inner, x)
        else:
            draw_image(p, self.imgs[0], inner)
        p.restore()


def photograph(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "QT_QPA_PLATFORM": "cocoa", "QT_SCALE_FACTOR": "1"}
    subprocess.run([sys.executable, __file__, "--photos", str(out)], env=env, check=True)
    return out


def take_photos(out: Path):
    from pyshot import gdrive
    from pyshot.app import PyShotApp
    from pyshot.drive_ui import DriveAccountRow
    from pyshot.preferences import PAGES, Preferences

    APP.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    s = config.settings()
    s.set("cloud/provider", "gdrive")
    s.set("gdrive/client_id", "sample.apps.googleusercontent.com")
    gdrive._account = gdrive.DriveAccount(store=SimpleNamespace(load=lambda *_: None, save=lambda *_: None,
                                                               delete=lambda *_: None))
    spots = {}

    def page(name, title, find=None):
        win = Preferences()
        win.setAttribute(Qt.WA_DontShowOnScreen)
        win.stack.setCurrentIndex([t for t, _ in PAGES].index(title))
        win.show()
        APP.processEvents()
        need = win.stack.currentWidget().sizeHint().height() + win.height() - win.stack.height()
        win.resize(720, max(480, need))
        APP.processEvents()
        time.sleep(0.05)
        APP.processEvents()
        win.grab().save(str(out / f"{name}.png"))
        spots[name] = (win.width(), win.height())
        for key, w in (find(win.stack.currentWidget()) if find else {}).items():
            c = w.mapTo(win, w.rect().center())
            spots[key] = (c.x(), c.y())
        win.close()

    def combo(widget, data):
        return next(c for c in widget.findChildren(QComboBox) if c.findData(data) >= 0)

    page("wallpaper-none", "Wallpaper", lambda w: {"background": combo(w, "gradient")})
    s.set("wallpaper/mode", "gradient")
    page("wallpaper-gradient", "Wallpaper")
    page("cloud-out", "Cloud", lambda w: {"sign-in": w.findChild(DriveAccountRow).main_btn})
    s.set("gdrive/email", "you@example.com")
    page("cloud-in", "Cloud", lambda w: {"optimize": combo(w, "small")})
    s.set("optimize/images", "same")
    page("cloud-same", "Cloud")
    s.set("gdrive/email", "")

    def nothing(*_a, **_k):
        pass
    app = SimpleNamespace(
        menu=QMenu(), actions=defaultdict(lambda: nothing), s=s, last_capture=None, _menu_action=lambda _f: nothing,
        rec=SimpleNamespace(recording=False, busy=False), desktop=SimpleNamespace(hidden=False, toggle=nothing),
        history=SimpleNamespace(recent=lambda _n: [], clear=nothing), open_file=nothing, pin_file=nothing,
        open_drive=nothing, open_captures_folder=nothing, open_preferences=nothing, quit=nothing)
    PyShotApp._build_menu(app)
    m = app.menu
    m.ensurePolished()
    m.adjustSize()
    m.grab().save(str(out / "menu.png"))
    m.setActiveAction(m.actions()[0])
    m.grab().save(str(out / "menu-area.png"))
    c = m.actionGeometry(m.actions()[0]).center()
    spots |= {"menu": (m.width(), m.height()), "menu-first": (c.x(), c.y())}
    (out / "spots.txt").write_text("\n".join(f"{n} {x} {y}" for n, (x, y) in spots.items()))


# ---------------------------------------------------------------- a clip

class Clip:
    title = icon = problem = why = outro = ""
    keys = ""
    demo_len = 9.0
    steps: tuple = ()               # (start, end, label, shortcut); a label that starts with "=" gets no number
    sounds: tuple = ()              # (moment, name of a Sound method)

    def __init__(self):
        self.symbol = I.sf_image(self.icon, 160)
        self.prepare()

    def prepare(self):
        pass

    def demo(self, p, s):
        raise NotImplementedError

    @property
    def dur(self):
        return CARD_S + self.demo_len + END_S

    def demo_frame(self, p, s):
        self.demo(p, s)
        n = 0
        for start, end, label, keys in self.steps:
            plain = label.startswith("=")
            n += not plain
            step(p, s, start, end, None if plain else n, label.lstrip("="), keys)

    def frame(self, t) -> QImage:
        img, p = canvas()
        if t < CARD_S:
            self.opening(p, t)
            blend(p, lambda q: self.demo_frame(q, 0), ease_io(prog(t, CARD_S - 0.45, CARD_S)))
        elif t < CARD_S + self.demo_len:
            self.demo_frame(p, t - CARD_S)
        else:
            e = t - CARD_S - self.demo_len
            self.closing(p, e)
            blend(p, lambda q: self.demo_frame(q, self.demo_len - 0.001), 1 - ease_io(prog(e, 0, 0.45)))
        p.end()
        return img

    def opening(self, p, t):
        p.fillRect(QRectF(0, 0, W, H), PAPER)
        x, wide = 300, 1320

        def rise(at):
            return ease_out(prog(t, at, at + 0.45))
        a = rise(0.0)
        p.save()
        p.setOpacity(a)
        draw_image(p, self.symbol, QRectF(x, 196 + (1 - a) * 18, 92, 92))
        text(p, x + 128, 270 + (1 - a) * 18, self.title, 76)
        p.setPen(QPen(QColor(17, 17, 17, 46), 2))
        p.drawLine(QPointF(x, 352), QPointF(x + wide * a, 352))
        p.restore()
        for at, y, head, body in ((0.45, 430, "The problem", self.problem), (2.7, 690, "Why you need it", self.why)):
            a = rise(at)
            if a > 0:
                p.save()
                p.setOpacity(a)
                text(p, x, y + (1 - a) * 16, head, 30, GRAY)
                for k, line in enumerate(two_lines(body, font(50), wide)):
                    text(p, x, y + 72 + 64 * k + (1 - a) * 16, line, 50)
                p.restore()

    def closing(self, p, e):
        p.fillRect(QRectF(0, 0, W, H), PAPER)
        a = ease_out(prog(e, 0.1, 0.6))
        p.save()
        p.setOpacity(a)
        draw_image(p, kit.big_mark, QRectF(W / 2 - 80, 250 + (1 - a) * 16, 160, 160))
        p.restore()
        film_line(p, self.outro, 520, ease_out(prog(e, 0.2, 0.7)), 56, INK, "Demi Bold")
        if self.keys:
            f = font(44)
            w = text_w(f, self.keys) + 60
            a = ease_out(prog(e, 0.35, 0.85))
            p.save()
            p.setOpacity(a)
            box(p, QRectF(W / 2 - w / 2, 620 + (1 - a) * 14, w, 84), 18, "white", QPen(INK, 3))
            p.setPen(INK)
            p.setFont(f)
            p.drawText(QRectF(W / 2 - w / 2, 620 + (1 - a) * 14, w, 84), Qt.AlignCenter, self.keys)
            p.restore()
        film_line(p, "github.com/pypy-studio-universe/PyShot", 860, ease_out(prog(e, 0.5, 1.0)), 28, GRAY)

    def sound(self, path: Path):
        snd = I.Sound(self.dur)
        chords = ((48, 55, 59, 62, 64), (45, 52, 55, 59, 60), (41, 48, 52, 55, 57), (43, 50, 55, 59, 62))
        times = [0.0]
        while times[-1] + 9 < self.dur:
            times.append(times[-1] + 5.5)
        snd.pad([(t, chords[i % 4]) for i, t in enumerate(times)])
        self.score(snd)
        snd.save(path)

    def score(self, snd):
        snd.chime(0.05, I.note_hz(79), 0.07)
        snd.pop(0.5, 0.05)
        snd.pop(2.75, 0.05)
        snd.whoosh(CARD_S - 0.5, 0.6, 0.035)
        self.demo_sounds(snd, CARD_S)
        for i, m in enumerate((76, 79, 84)):
            snd.chime(CARD_S + self.demo_len + 0.15 + 0.11 * i, I.note_hz(m), 0.06, 1.1)

    def demo_sounds(self, snd, at):
        for moment, name in self.sounds:
            if name == "keys":
                for k in range(3):
                    snd.key(at + moment - 0.24 + 0.12 * k)
            else:
                getattr(snd, name)(at + moment)


def film_line(p, s, y, a, px, color, style="Medium"):
    I.Film.tagline(None, p, s, y, a, px, color, style)


# ---------------------------------------------------------------- the feature clips

class Capture(Clip):
    title, icon = "Capture any area", "crop"
    problem = "Getting exactly the right area often takes a few tries."
    why = "The screen freezes and a magnifier shows every pixel, so it's right the first time."
    outro, keys = "Capture any area", "⌃⇧4"
    demo_len = 10.6
    steps = ((0.1, 2.3, "Press the shortcut", "⌃⇧4"), (2.4, 5.0, "Line up a corner with the magnifier", None),
             (5.1, 7.4, "Drag over the area, then let go", None), (7.7, 10.6, "=Your capture is ready on the left", None))
    sounds = ((1.1, "keys"), (5.1, "tick"), (7.1, "shutter"), (7.6, "pop"))
    AREA = QRectF(400, 202, 1120, 630)      # exactly the app without its title bar

    def prepare(self):
        self.big = kit.app_desktop
        self.bg = smooth(self.big)
        self.sel = LiveSelector(self.big, "screenshot")
        self.shot = crop(self.big, self.AREA)
        self.card = CardView(self.shot)
        a, b = self.AREA.topLeft(), self.AREA.bottomRight()
        self.ptr = Pointer([(0, QPointF(1240, 860)), (1.3, QPointF(1240, 860)), (3.3, a), (5.1, a), (6.9, b)], (5.1,))

    def demo(self, p, s):
        if 1.1 <= s < 7.1:
            self.sel.paint(p, self.ptr.pos(s), self.AREA.topLeft() if s >= 5.1 else None)
            I.cursor(p, self.ptr.pos(s), "cross")
            return
        p.drawImage(0, 0, self.bg)
        flash(p, s, 7.1)
        self.card.slide(p, s, 7.55)
        self.ptr.draw(p, s)


class QuickAccess(Clip):
    title, icon = "Quick Access cards", "rectangle.stack"
    problem = "Screenshots pile up on your Desktop, and then you have to go and find them."
    why = "Every capture waits at the left of the screen until you use it."
    outro = "Copy it, save it or drag it"
    demo_len = 10.4
    steps = ((0.1, 2.5, "Point at the card", None), (2.6, 4.9, "Copy or save it with one click", None),
             (5.0, 7.6, "Or drag it into any app", None), (7.7, 10.4, "=Sent. The card tidies itself away", None))
    sounds = ((0.4, "pop"), (3.3, "tick"), (5.7, "tick"), (7.4, "pop"), (9.0, "pop"))
    CHAT = QRectF(1010, 130, 660, 760)

    def prepare(self):
        self.shot = crop(kit.app_desktop, SEL)
        self.card = CardView(self.shot)
        self.copied = self.card.status("Copied")
        self.bg = smooth(desktop(self.chat, app="Chat"))
        self.drop = QPointF(1330, 560)
        grab, aside = self.card.rect.center() + QPointF(0, -78), self.card.rect.center() + QPointF(118, 50)
        self.ptr = Pointer([(0, QPointF(760, 620)), (0.8, QPointF(760, 620)), (1.8, grab), (2.6, grab),
                            (3.1, self.card.spot("copy_btn")), (3.4, self.card.spot("copy_btn")),
                            (3.8, aside), (4.7, aside), (5.4, grab),
                            (5.8, grab), (7.2, self.drop), (8.2, self.drop), (9.2, QPointF(900, 760))], (3.3, 5.7))

    def bubble(self, p, r, words, mine):
        box(p, r, 22, BLUE if mine else "#E9E9EE")
        p.setPen(QColor("white") if mine else INK)
        p.setFont(font(22, "Medium"))
        p.drawText(r, Qt.AlignCenter, words)

    def chat(self, p):
        r = window(p, self.CHAT, "Design team")
        self.bubble(p, QRectF(r.x() + 28, r.y() + 34, 400, 58), "Can you send the new numbers?", False)
        self.bubble(p, QRectF(r.right() - 28 - 190, r.y() + 110, 190, 58), "Sure, one sec", True)
        box(p, QRectF(r.x() + 24, r.bottom() - 74, r.width() - 48, 50), 25, "white", QPen(QColor("#D8D8DE"), 1.5))
        text(p, r.x() + 50, r.bottom() - 42, "Message", 20, QColor("#A0A0A8"), "Medium")
        p.restore()

    def demo(self, p, s):
        p.drawImage(0, 0, self.bg)
        chat = self.CHAT.adjusted(0, 44, 0, 0)
        size = QRectF(0, 0, 440, 440 * SEL.height() / SEL.width())
        if s >= 7.35:
            a = ease_out(prog(s, 7.35, 7.7))
            r = QRectF(chat.right() - 28 - size.width(), chat.y() + 196, size.width(), size.height())
            draw_image(p, self.shot, r, a)
            p.setPen(QPen(QColor("#D8D8DE"), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRect(r)
        if s >= 8.9:
            p.save()
            p.setOpacity(ease_out(prog(s, 8.9, 9.2)))
            self.bubble(p, QRectF(chat.x() + 28, chat.y() + 476, 260, 58), "Perfect, thanks!", False)
            p.restore()
        elif 5.8 < s < 7.35:
            p.setPen(QPen(BLUE, 4))
            p.setBrush(QColor(10, 132, 255, int(26 * prog(s, 6.6, 6.9))))
            if s > 6.6:
                p.drawRoundedRect(self.CHAT.adjusted(3, 3, -3, -3), 13, 13)
        img = self.card.idle if s < 1.65 else self.copied if 3.35 <= s < 4.7 else self.card.hover
        self.card.slide(p, s, 0.35, img, out=7.4)
        pos = self.ptr.pos(s)
        if 5.8 <= s < 7.4:
            k = 0.5
            r = self.card.rect
            draw_image(p, self.shot, QRectF(pos.x() - r.width() * k / 2, pos.y() - r.height() * k / 2, r.width() * k,
                                            r.height() * k), 0.88)
        self.ptr.draw(p, s)


class EditorClip(Clip):
    """Shared by the two Markup clips: the editor grows out of its card and goes back into it."""
    ED = 1.1

    def open_editor(self, img: QImage):
        from pyshot.editor import Editor
        ed = Editor(img, 2.0)
        ed.resize(1100, 720)
        ed.show()
        APP.processEvents()
        ed.canvas.fit()
        APP.processEvents()
        _keep.append(ed)
        self.ed = ed
        w, h = ed.width() * self.ED, ed.height() * self.ED
        self.ed_rect = QRectF(W / 2 - w / 2, 492 - h / 2, w, h)
        return ed

    def on_image(self, px: QPointF) -> QPointF:
        return self.on_editor(self.ed.canvas.viewport().mapTo(self.ed, self.ed.canvas.mapFromScene(px)))

    def on_editor(self, pt) -> QPointF:
        return QPointF(self.ed_rect.x() + pt.x() * self.ED, self.ed_rect.y() + pt.y() * self.ED)

    def button(self, b) -> QPointF:
        return self.on_editor(b.mapTo(self.ed, b.rect().center()))

    def paint_editor(self, p, s, opens, closes, img, back):
        o, c = ease_io(prog(s, opens, opens + 0.6)), ease_io(prog(s, closes, closes + 0.55))
        a = o * (1 - c)
        if a <= 0:
            return
        draw_image(p, back, QRectF(0, 0, W, H), a)
        p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(70 * a)))
        r = lerp_rect(self.card.rect, self.ed_rect, a)
        op = clamp(o * 3) * (1 - clamp((c - 0.65) / 0.35))
        shadow(p, r, 26 * r.width() / self.ed_rect.width(), op * 1.6, 20)
        draw_image(p, img, r, op)


class Markup(EditorClip):
    title, icon = "Markup editor", "pencil.tip.crop.circle"
    problem = "A plain screenshot doesn't show people where to look."
    why = "Boxes, arrows and text make your point, without opening another app."
    outro = "Point at what matters"
    demo_len = 13.6
    steps = ((0.1, 2.1, "Click the pencil on the card", None), (2.3, 6.5, "Pick a tool and draw", None),
             (6.6, 8.1, "Changed your mind? Undo", "⌘Z"), (8.2, 9.4, "And bring it back", "⌘Y"),
             (9.5, 11.0, "Click Done", None), (11.3, 13.6, "=Ready to share", None))
    sounds = ((1.5, "tick"), (1.7, "whoosh"), (3.0, "tick"), (3.8, "pop"), (4.9, "pop"), (6.0, "pop"), (7.2, "key"),
              (8.7, "key"), (10.3, "tick"), (10.4, "whoosh"), (11.2, "whoosh"))

    def prepare(self):
        a = kit.film.a
        self.a = a
        shot = crop(kit.app_desktop, SEL)
        self.card = CardView(shot)
        self.result = QImage(str(TMP / "annotated.png"))
        self.result.setDevicePixelRatio(2)
        self.after = CardView(self.result).idle
        self.bg, self.back = a.desktop, a.blurred
        self.bg = smooth(kit.app_desktop)
        ed = self.open_editor(shot)
        pencil, shapes = self.card.spot("edit_btn"), self.button(ed.shapes_btn)
        words, done_btn = self.button(ed.tool_buttons["text"]), self.button(ed.done_btn)
        m = [(self.on_editor(x), self.on_editor(y)) for x, y in a.editor_moves]
        self.ptr = Pointer([(0, QPointF(760, 620)), (1.3, pencil), (2.0, pencil), (2.9, shapes), (3.1, shapes),
                            (3.4, m[0][0]), (3.9, m[0][1]), (4.4, m[1][0]), (4.9, m[1][1]), (5.4, words), (5.6, words),
                            (6.0, m[2][0]), (6.8, m[2][0] + QPointF(-60, 70)), (9.4, m[2][0] + QPointF(-60, 70)),
                            (10.1, done_btn), (10.6, done_btn), (11.6, QPointF(1000, 640))], (1.5, 3.0, 5.5, 6.0, 10.3))

    def demo(self, p, s):
        p.drawImage(0, 0, self.bg)
        if s < 10.9:
            img = self.card.hover if s >= 1.15 else self.card.idle
        else:
            img = self.after
        self.card.slide(p, s, -1, img)
        now = 0
        for at, i in ((3.7, 1), (4.7, 2), (6.0, 3), (7.2, 2), (8.7, 3)):
            if s >= at:
                now = i
        self.paint_editor(p, s, 1.6, 10.4, self.a.editor_steps[now], self.back)
        grow(p, s, 11.15, self.card.rect, self.result, self.back)
        if s < 11.1:
            self.ptr.draw(p, s)


class Private(EditorClip):
    title, icon = "Hide private details", "eye.slash"
    problem = "Your screenshot shows a name, an email address or a phone number."
    why = "Pixelate it before you share, so people see only what they need."
    outro, keys = "Pixelate it before you share", "X"
    demo_len = 11.8
    steps = ((0.1, 2.0, "Open the capture in Markup", None), (2.3, 4.2, "Choose Pixelate", "X"),
             (4.3, 7.0, "Drag over anything private", None), (7.1, 8.8, "Click Done", None),
             (9.2, 11.8, "=The rest is still easy to read", None))
    sounds = ((1.4, "tick"), (1.6, "whoosh"), (3.4, "key"), (4.6, "tick"), (6.3, "pop"), (8.0, "tick"), (8.1, "whoosh"), (9.0, "whoosh"))
    BOX = QRectF(420, 190, 1080, 620)

    def record(self, p):
        r = window(p, self.BOX, "Customers")
        x, y = r.x() + 56, r.y() + 50
        box(p, QRectF(x, y, 96, 96), 48, "#E3E8FF")
        text(p, x + 27, y + 63, "AM", 34, QColor("#3557E0"))
        text(p, x + 128, y + 46, "Alex Morgan", 36)
        text(p, x + 128, y + 82, "Customer since 2024", 21, QColor("#8E8E93"), "Medium")
        rows = (("Email", "alex.morgan@example.com"), ("Phone", "+1 555 0100"), ("Plan", "Team, 12 seats"),
                ("Status", "Asked for a refund on order 1042"))
        for i, (k, v) in enumerate(rows):
            yy = y + 178 + i * 82
            p.fillRect(QRectF(x, yy - 46, r.width() - 112, 1.5), QColor("#ECECF0"))
            text(p, x, yy, k, 23, QColor("#8E8E93"), "Medium")
            text(p, x + 190, yy, v, 27)
        p.restore()

    def prepare(self):
        from pyshot.markup_items import AddCmd, PixelateItem
        big = desktop(self.record, app="Customers")
        self.bg = smooth(big)
        self.back = blurred(self.bg)
        shot = crop(big, self.BOX)
        self.card = CardView(shot)
        ed = self.open_editor(shot)
        self.stages = [shoot(ed)]
        a, b = QPointF(470, 488), QPointF(1250, 738)
        it = PixelateItem(a, ed.base_image, 2.0)
        ed.scene.addItem(it)
        it.setSelected(True)
        for k in range(1, 25):
            it.set_end(lerp_pt(a, b, k / 24))
            self.stages.append(shoot(ed))
        it.setSelected(False)
        ed.undo.push(AddCmd(ed, it))
        self.stages.append(shoot(ed))
        self.result = ed.render()
        self.result.setDevicePixelRatio(2)
        self.after = CardView(self.result).idle
        pencil, done = self.card.spot("edit_btn"), self.button(ed.done_btn)
        s0, s1 = self.on_image(a), self.on_image(b)
        self.ptr = Pointer([(0, QPointF(960, 700)), (1.2, pencil), (2.0, pencil), (3.2, QPointF(1200, 560)),
                            (3.6, QPointF(1200, 560)), (4.4, s0), (4.6, s0), (6.2, s1), (6.9, s1), (7.8, done), (8.3, done),
                            (9.2, QPointF(1000, 640))], (1.4, 4.6, 8.0))

    def demo(self, p, s):
        p.drawImage(0, 0, self.bg)
        self.card.slide(p, s, -1, self.after if s >= 8.6 else self.card.hover if s >= 1.05 else self.card.idle)
        x = ease_io(prog(s, 4.6, 6.2))
        img = self.stages[-1] if s >= 6.3 else self.stages[int(24 * x)]
        self.paint_editor(p, s, 1.5, 8.1, img, self.back)
        grow(p, s, 8.95, self.card.rect, self.result, self.back)
        if s < 8.9:
            self.ptr.draw(p, s, "cross" if 4.0 < s < 6.6 else "arrow")


class Window(Clip):
    title, icon = "Window capture", "macwindow"
    problem = "Cropping a window by hand leaves bits of the desktop around it."
    why = "One click gives you clean edges, and a backdrop if you want one."
    outro, keys = "Capture a window", "⌃⇧5"
    demo_len = 11.4
    steps = ((0.1, 3.4, "Pick a background in Preferences → Wallpaper", None), (3.9, 5.6, "Press the shortcut", "⌃⇧5"),
             (5.7, 7.5, "Click a window", None), (8.2, 11.4, "=Clean edges, ready to post", None))
    sounds = ((1.7, "tick"), (4.9, "keys"), (6.6, "shutter"), (7.0, "pop"), (7.8, "whoosh"))

    def prepare(self):
        from pyshot.capture import backdrop
        self.bg = smooth(kit.app_desktop)
        self.back = blurred(self.bg)
        self.prefs = Prefs("wallpaper-none", "wallpaper-gradient")
        shot = crop(kit.app_desktop, WIN, 14)
        shot.setDevicePixelRatio(1)
        self.shot = backdrop(shot, "gradient", 0, 64, True, None, 2.0)
        self.shot.setDevicePixelRatio(2)
        self.card = CardView(self.shot)
        self.camera = I.sf_image("camera.fill", 60, INK)
        spot = self.prefs.spot("background")
        self.ptr = Pointer([(0, QPointF(1240, 760)), (1.3, spot), (2.2, spot), (4.6, QPointF(1660, 760)),
                            (5.2, QPointF(1660, 760)), (6.2, QPointF(1010, 500)), (7.0, QPointF(1010, 500))], (1.7,))

    def demo(self, p, s):
        p.drawImage(0, 0, self.bg)
        if s < 3.8:
            blend_out = 1 - ease_io(prog(s, 3.4, 3.8))
            draw_image(p, self.back, QRectF(0, 0, W, H), blend_out)
            p.save()
            p.setOpacity(blend_out)
            self.prefs.paint(p, s, (1.75,))
            p.restore()
        picking = 4.9 <= s < 6.6
        pos = self.ptr.pos(s)
        if picking and WIN.contains(pos):
            box(p, WIN, 14, QColor(10, 132, 255, 92))
        flash(p, s, 6.6)
        self.card.slide(p, s, 6.95)
        grow(p, s, 7.7, self.card.rect, self.shot, self.back)
        if picking:                                  # macOS shows a camera while you choose a window
            r = QRectF(pos.x() - 24, pos.y() - 24, 48, 48)
            box(p, r.adjusted(-5, -5, 5, 5), 14, QColor(255, 255, 255, 225))
            draw_image(p, self.camera, r)
        elif s < 7.6:
            self.ptr.draw(p, s)


class Scrolling(Clip):
    title, icon = "Scrolling capture", "scroll"
    problem = "A long page takes many screenshots, and someone has to put them in order."
    why = "You get the whole page as one image."
    outro, keys = "Capture a long page", "⌃⇧7"
    demo_len = 13.4
    steps = ((0.1, 3.4, "Press the shortcut and drag over the page", "⌃⇧7"),
             (3.5, 7.9, "Click Start, then scroll slowly", None), (8.0, 9.6, "Click Done", None),
             (9.9, 13.4, "=The whole page, in one image", None))
    sounds = ((1.0, "keys"), (1.5, "tick"), (4.3, "tick"), (8.8, "tick"), (9.0, "shutter"), (9.3, "pop"), (9.8, "whoosh"))
    BOX = QRectF(440, 70, 1040, 800)
    VIEW = QRectF(440, 114, 1040, 756)
    AREA = QRectF(452, 122, 1016, 736)
    LONG = 2500
    ZOOM = 1.4                          # the panel is drawn a little larger than life

    def page(self) -> QImage:
        big, p = canvas(self.VIEW.width() * 2, self.LONG * 2)
        p.scale(2, 2)
        p.fillRect(QRectF(0, 0, self.VIEW.width(), self.LONG), QColor("white"))
        x, w = 110, self.VIEW.width() - 220
        text(p, x, 110, "How to grow tomatoes", 54)
        text(p, x, 156, "A guide from seed to harvest", 25, QColor("#8E8E93"), "Medium")
        parts = (("1. Start the seeds", "#FF8A5C", "Sow them indoors six to eight weeks before the last frost.",
                  "Keep the soil warm and slightly damp until they come up."),
                 ("2. Plant them out", "#5BB974", "Wait until the nights stay above ten degrees.",
                  "Plant them deep, so that more roots grow from the stem."),
                 ("3. Water and feed", "#4F9CF9", "Water the soil and not the leaves, early in the morning.",
                  "Feed them every two weeks once the first flowers open."),
                 ("4. Tie them up", "#B388EB", "Tie the stems loosely to a stake as they grow.",
                  "Pinch out the side shoots, so the plant puts its energy into fruit."),
                 ("5. Pick them", "#E5484D", "Pick them when they're red all over and slightly soft.",
                  "Keep them out of the fridge. They taste better."))
        for i, (head, col, one, two) in enumerate(parts):
            y = 210 + i * 450
            g = QLinearGradient(x, y, x + w, y + 220)
            g.setColorAt(0, QColor(col))
            g.setColorAt(1, QColor(col).lighter(150))
            p.setPen(Qt.NoPen)
            p.setBrush(g)
            p.drawRoundedRect(QRectF(x, y, w, 220), 20, 20)
            p.setBrush(QColor(255, 255, 255, 70))
            for k in range(4 + i):
                p.drawEllipse(QPointF(x + 110 + k * (w - 220) / (3 + i), y + 110 + (26 if k % 2 else -26)), 34, 34)
            text(p, x, y + 276, head, 34)
            text(p, x, y + 322, one, 24, QColor("#3A3A3C"), "Medium")
            text(p, x, y + 358, two, 24, QColor("#3A3A3C"), "Medium")
        p.end()
        return big

    def offset(self, s):
        return (self.LONG - self.VIEW.height()) * ease_io(prog(s, 4.7, 8.0))

    def prepare(self):
        from pyshot.scrolling import ScrollPanel, Stitcher, array_to_qimage, qimage_to_array
        self.long = self.page()
        self.page_1x = smooth(self.long, self.VIEW.width(), self.LONG)

        def app(p):
            window(p, self.BOX, "Garden notes")
            p.restore()
        self.bg = smooth(desktop(app, app="Garden notes"))
        self.back = blurred(self.bg)
        self.sel = LiveSelector(None, "scroll")
        self.frame_ = RegionView(self.AREA)
        panel = ScrollPanel()
        panel.adjustSize()
        panel.show()
        _keep.append(panel)
        self.start_img = shoot(panel)
        self.start_pt = QPointF(panel.start_btn.geometry().center())
        size = panel.size()
        panel.start_btn.hide()
        panel.done_btn.show()
        # the real stitcher works on what it would see, about eight times a second
        st = Stitcher()
        self.labels = []
        s = 4.3
        while s < 8.75:
            y = self.offset(s) + self.AREA.y() - self.VIEW.y()
            view = self.long.copy(QRect(int((self.AREA.x() - self.VIEW.x()) * 2), int(round(y * 2)),
                                        int(self.AREA.width() * 2), int(self.AREA.height() * 2)))
            if st.add(qimage_to_array(view)) == "lost":
                raise SystemExit("scrolling clip: the page moves too fast for the stitcher")
            panel.label.setText(f"Captured {st.height // 2} pt — keep scrolling")
            panel.resize(max(size.width(), panel.sizeHint().width()), size.height())
            self.labels.append((s, shoot(panel), panel.width(), QPointF(panel.done_btn.geometry().center())))
            s += 0.12
        self.result = array_to_qimage(st.result())
        self.result.setDevicePixelRatio(2)
        self.card = CardView(self.result)
        self.panel_h = size.height()
        r0, r1 = self.panel_rect(self.start_img), self.panel_rect(self.labels[-1][1])
        start = r0.topLeft() + self.start_pt * self.ZOOM
        done = r1.topLeft() + self.labels[-1][3] * self.ZOOM
        a, b = self.AREA.topLeft(), self.AREA.bottomRight()
        middle = QPointF(1180, 560)
        self.ptr = Pointer([(0, QPointF(1240, 620)), (0.9, QPointF(1240, 620)), (1.5, a), (1.6, a), (2.9, b), (3.2, b),
                            (4.1, start), (4.4, start), (4.8, middle), (8.1, middle), (8.6, done), (9.0, done)],
                           (4.3, 8.8))

    def panel_rect(self, img):
        d = img.devicePixelRatio()
        w, h = img.width() / d * self.ZOOM, img.height() / d * self.ZOOM
        return QRectF(self.AREA.center().x() - w / 2, self.AREA.bottom() + 12, w, h)

    def demo(self, p, s):
        p.drawImage(0, 0, self.bg)
        clip = QPainterPath()
        clip.addRoundedRect(self.BOX, 14, 14)
        p.save()
        p.setClipPath(clip)
        p.setClipRect(self.VIEW, Qt.IntersectClip)
        p.drawImage(QPointF(self.VIEW.x(), self.VIEW.y() - self.offset(s)), self.page_1x)
        p.restore()
        pos = self.ptr.pos(s)
        if 1.0 <= s < 3.1:
            self.sel.paint(p, pos, self.AREA.topLeft() if s >= 1.6 else None)
        elif 3.1 <= s < 9.0:
            self.frame_.paint(p, "#FF453A" if s >= 4.3 else "#FFFFFF")
            img = self.start_img
            for at, im, _w, _d in self.labels:
                if s >= at:
                    img = im
            r = self.panel_rect(img)
            shadow(p, r, 16, 0.8)
            draw_image(p, img, r)
        flash(p, s, 9.0)
        self.card.slide(p, s, 9.2)
        grow(p, s, 9.75, self.card.rect, self.result, self.back, QRectF(500, 60, 920, 860))
        if s < 9.7:
            self.ptr.draw(p, s, "cross" if 1.0 <= s < 3.1 else "arrow")


class Timer(Clip):
    title, icon = "Self-timer", "timer"
    problem = "Some menus close as soon as you press a key, so you can't capture them."
    why = "You get five seconds to open the menu before the picture is taken."
    outro, keys = "Start the self-timer", "⌃⇧8"
    demo_len = 13.0
    steps = ((0.1, 3.0, "Press the shortcut and drag over an area", "⌃⇧8"),
             (3.1, 8.0, "Open the menu you want to show", None), (9.3, 13.0, "=The open menu is in your picture", None))
    sounds = ((1.0, "keys"), (1.6, "tick"), (3.1, "tick"), (4.1, "tick"), (5.1, "tick"), (5.2, "pop"), (6.1, "tick"),
              (7.1, "tick"), (8.35, "shutter"), (8.7, "pop"), (9.1, "whoosh"))
    AREA = QRectF(620, 200, 890, 450)
    BTN = QRectF(1308, 224, 180, 42)

    def app(self, p, opened=0.0, hover=-1):
        I.sample_app(p)
        box(p, self.BTN, 9, "#EEF1FF" if opened else "white", QPen(QColor("#C9D3FF" if opened else "#DADAE0"), 1.5))
        text(p, self.BTN.x() + 18, self.BTN.y() + 28, "Last 7 days", 18, QColor("#3A3A3C"))
        text(p, self.BTN.right() - 32, self.BTN.y() + 27, "⌄", 18, QColor("#3A3A3C"))
        if opened:
            r = QRectF(self.BTN.right() - 260, self.BTN.bottom() + 8, 260, 262)
            p.save()
            p.setOpacity(opened)
            shadow(p, r, 14, 1.2)
            box(p, r, 14, "white", QPen(QColor(0, 0, 0, 34), 1))
            for i, name in enumerate(("Today", "Last 7 days", "Last 30 days", "This year", "Custom range…")):
                rr = QRectF(r.x() + 8, r.y() + 10 + i * 48, r.width() - 16, 46)
                if i == hover:
                    box(p, rr, 9, "#4F7CFF")
                text(p, rr.x() + 18, rr.y() + 30, name, 20, QColor("white") if i == hover else INK, "Medium")
            p.restore()

    def prepare(self):
        from pyshot.widgets import Countdown
        self.closed = smooth(desktop(self.app))
        big = desktop(lambda p: self.app(p, 1.0, 2))
        self.opened = smooth(big)
        self.back = blurred(self.opened)
        self.sel = LiveSelector(None, "timer")
        self.shot = crop(big, self.AREA)
        self.card = CardView(self.shot)
        cd = Countdown(5, self.AREA.toRect())
        cd.show()
        _keep.append(cd)
        self.numbers = []
        for n in range(5, 0, -1):
            cd._n = n
            cd.update()
            self.numbers.append(shoot(cd))
        item = QPointF(self.BTN.right() - 170, self.BTN.bottom() + 8 + 10 + 2 * 48 + 26)
        self.ptr = Pointer([(0, QPointF(1240, 760)), (0.9, QPointF(1240, 760)), (1.6, self.AREA.topLeft()),
                            (2.8, self.AREA.bottomRight()), (3.4, self.AREA.bottomRight()), (4.9, self.BTN.center()),
                            (5.3, self.BTN.center()), (6.2, item), (8.4, item)], (5.2,))

    def demo(self, p, s):
        p.drawImage(0, 0, self.opened if s >= 5.25 else self.closed)
        pos = self.ptr.pos(s)
        picking = 1.0 <= s < 2.95
        if picking:
            self.sel.paint(p, pos, self.AREA.topLeft() if s >= 1.6 else None)
        n = int(s - 3.1)
        if 3.1 <= s < 8.1 and n < 5:
            img = self.numbers[n]
            size = 150
            c = self.AREA.center()
            draw_image(p, img, QRectF(c.x() - size / 2, c.y() - size / 2, size, size))
        flash(p, s, 8.35)
        self.card.slide(p, s, 8.65)
        grow(p, s, 9.1, self.card.rect, self.shot, self.back)
        if s < 9.0:
            self.ptr.draw(p, s, "cross" if picking else "arrow")


class Record(Clip):
    title, icon = "Record and trim", "record.circle"
    problem = "Some things take a paragraph to explain, but only seconds to show."
    why = "Send a short video or GIF, with the slow start and end cut off."
    outro, keys = "Start or stop recording", "⌃⇧6"
    demo_len = 15.0
    steps = ((0.1, 2.7, "Press the shortcut and drag over an area", "⌃⇧6"), (2.8, 4.7, "Choose GIF or Video", None),
             (5.4, 7.6, "Click the timer to stop", None), (8.2, 10.0, "Double-click the card to trim it", None),
             (10.1, 13.4, "Drag the yellow ends, then click Trim", None), (13.6, 15.0, "=Short and to the point", None))
    sounds = ((1.0, "keys"), (1.5, "tick"), (4.0, "tick"), (4.3, "tick"), (4.6, "tick"), (4.9, "tick"), (7.35, "tick"),
              (8.05, "pop"), (9.3, "tick"), (9.45, "tick"), (9.6, "whoosh"), (13.0, "tick"), (13.2, "whoosh"))
    START, SPEED = 2.75, 0.85

    def recording(self, path: Path):
        """A three-second GIF of the area, as PyShot would have recorded it."""
        frames = TMP / "gif"
        frames.mkdir(exist_ok=True)
        base = kit.app_desktop
        area = smooth(crop(base, REC), REC.width(), REC.height())
        area.setDevicePixelRatio(1)
        a, b, c = (QPointF(*xy) - REC.topLeft() for xy in ((650, 646), (860, 430), (1120, 566)))
        ptr = Pointer([(0, a), (0.6, a), (1.4, b), (1.7, b), (2.4, c), (3, c)], (1.5, 2.5))
        for i in range(45):
            img, p = canvas(REC.width(), REC.height())
            p.drawImage(0, 0, area)
            ptr.draw(p, i / 15)
            p.end()
            img.save(str(frames / f"{i:03d}.png"))
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", "15", "-i", str(frames / "%03d.png"), "-vf",
                        "split[a][b];[a]palettegen[p];[b][p]paletteuse", str(path)], check=True)

    def prepare(self):
        from pyshot.record_ui import TrimDialog
        f = self.film = kit.film
        intro = f.pointer               # carry on from where the drag ended
        f.pointer = lambda t, pill: lerp_pt(REC.bottomRight(), intro(t, pill), ease_io(prog(t, 16.4, 17.1)))
        self.bg = f.a.desktop
        self.sel = LiveSelector(None, "record")
        gif = TMP / "recording.gif"
        self.recording(gif)
        dlg = TrimDialog(gif)
        dlg.show()
        _keep.append(dlg)
        k = 1.12
        size = QRectF(0, 0, dlg.width() * k, dlg.height() * k + 44)
        self.dlg = QRectF(W / 2 - size.width() / 2, 480 - size.height() / 2, size.width(), size.height())

        def spot(w, pt):
            c = w.mapTo(dlg, pt)
            return QPointF(self.dlg.x() + c.x() * k, self.dlg.y() + 44 + c.y() * k)

        def state(a, b, at):
            dlg.bar.start, dlg.bar.end = a, b
            dlg.seek(at)
            dlg._update_label(a, b)
            dlg.bar.update()
            return shoot(dlg)
        total, mid = dlg.duration, dlg.bar.height() // 2
        self.states = [state(total * 0.2 * i / 12, total, total * 0.2 * i / 12) for i in range(13)]
        self.states += [state(total * 0.2, total * (1 - 0.15 * i / 12), total * (1 - 0.15 * i / 12)) for i in range(1, 13)]

        def handle(t):
            return spot(dlg.bar, QPoint(int(dlg.bar._x(t)), mid))
        trim = next(b for b in dlg.findChildren(QPushButton) if b.text() == "Trim")
        card = f.card_rect.center()
        self.ptr = Pointer([(0, QPointF(1240, 860)), (0.9, QPointF(1240, 860)), (1.5, REC.topLeft()),
                            (2.6, REC.bottomRight()), (2.75, REC.bottomRight())], ())
        self.ptr2 = Pointer([(8.0, QPointF(1340, 60)), (9.2, card), (9.6, card), (10.5, handle(0)), (10.7, handle(0)),
                             (11.4, handle(total * 0.2)), (12.0, handle(total)), (12.1, handle(total)),
                             (12.6, handle(total * 0.85)), (12.95, spot(trim, trim.rect().center())),
                             (13.3, spot(trim, trim.rect().center())), (14.2, QPointF(1000, 640))], (9.3, 9.45, 13.05))

    def demo(self, p, s):
        if s < self.START:
            p.drawImage(0, 0, self.bg)
            I.menubar(p, kit.mark, None, kit.menu_icons)
            picking = s >= 1.0
            if picking:
                self.sel.paint(p, self.ptr.pos(s), REC.topLeft() if s >= 1.5 else None)
            self.ptr.draw(p, s, "cross" if picking else "arrow")
            return
        t = min(20.98, 16.3 + (s - self.START) * self.SPEED + 0.05)
        self.film.desktop_scene(p, t, stage_only=s >= 8.0, captions=False, cards=t > 18)
        if s < 8.0:
            return
        o, c = ease_io(prog(s, 9.55, 10.1)), ease_io(prog(s, 13.15, 13.7))
        a = o * (1 - c)
        if a > 0:
            draw_image(p, self.film.a.blurred, QRectF(0, 0, W, H), a)
            p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(70 * a)))
            x = prog(s, 10.7, 11.4) * 12 if s < 11.6 else 12 + prog(s, 12.1, 12.6) * 12
            p.save()
            p.setOpacity(clamp(a * 1.6))
            r = lerp_rect(self.film.card_rect, self.dlg, a)
            inner = window(p, r, "PyShot — Trim", dark=True, bar=44 * r.width() / self.dlg.width())
            draw_image(p, self.states[int(x)], inner)
            p.restore()
            p.restore()
        self.ptr2.draw(p, s)


class Pin(Clip):
    title, icon = "Pin to screen", "pin"
    problem = "You keep switching windows to look up the same numbers."
    why = "A pinned capture stays on top of everything while you work."
    outro, keys = "Pin the last capture", "⌃⇧9"
    demo_len = 13.2
    steps = ((0.1, 2.5, "Click the pin on a card", "⌃⇧9"), (2.6, 5.0, "Drag it where you need it", None),
             (5.1, 7.2, "Scroll over it to resize it", None), (7.6, 13.2, "=It stays on top while you work", None))
    sounds = ((1.8, "tick"), (1.95, "pop"), (3.2, "tick"), (7.4, "whoosh"))
    AREA = QRectF(630, 288, 866, 146)
    DOC = QRectF(330, 120, 1240, 760)
    LINES = ("Revenue went up to $48.2k, 24% more than last week.", "We now have 12,480 active users.",
             "Conversion reached 3.9%.")

    def doc(self, p):
        r = window(p, self.DOC, "Weekly update")
        text(p, r.x() + 90, r.y() + 110, "Weekly update", 46)
        text(p, r.x() + 90, r.y() + 152, "December 22", 22, QColor("#8E8E93"), "Medium")
        p.restore()

    def prepare(self):
        from pyshot.pin import PinWindow
        self.bg = smooth(kit.app_desktop)
        self.doc_bg = smooth(desktop(self.doc, app="Notes"))
        shot = crop(kit.app_desktop, self.AREA)
        self.card = CardView(shot)
        pin = PinWindow(shot, 2.0)
        pin.zoom = 1.0
        pin.resize(pin.base_size())
        pin.show()
        _keep.append(pin)
        self.pin = shoot(pin)
        pin.close_btn.show()
        self.pin_hover = shoot(pin)
        self.start = QPointF(960, 540)
        self.end = QPointF(1330, 700)
        hold = QPointF(-160, 24)
        self.ptr = Pointer([(0, QPointF(760, 620)), (1.5, self.card.spot("pin_btn")), (2.0, self.card.spot("pin_btn")),
                            (3.0, self.start + hold), (3.2, self.start + hold), (4.5, self.end + hold),
                            (7.4, self.end + hold), (8.3, QPointF(1180, 470))], (1.8, 3.2))
        self.typed = []
        for i, line in enumerate(self.LINES):
            self.typed += [(8.4 + 1.5 * i + 1.25 * k / len(line), i, k + 1) for k in range(len(line))]

    def demo(self, p, s):
        x = ease_io(prog(s, 7.3, 7.8))
        p.drawImage(0, 0, self.bg)
        draw_image(p, self.doc_bg, QRectF(0, 0, W, H), x)
        if s >= 8.2:
            shown = [0, 0, 0]
            for at, i, k in self.typed:
                if s >= at:
                    shown[i] = k
            y = self.DOC.y() + 44 + 226
            p.setFont(font(27, "Medium"))
            last = max((i for i in range(3) if shown[i]), default=0)
            for i, line in enumerate(self.LINES):
                text(p, self.DOC.x() + 90, y + i * 56, line[:shown[i]], 27, QColor("#2C2C2E"), "Medium")
            cx = self.DOC.x() + 92 + text_w(font(27, "Medium"), self.LINES[last][:shown[last]])
            if int(s * 2) % 2 == 0 or s < 13:
                p.fillRect(QRectF(cx, y + last * 56 - 25, 2.5, 32), BLUE)
        self.card.slide(p, s, -1, self.card.hover if 1.2 <= s < 2.6 else self.card.idle, out=7.0)
        if s >= 1.9:
            a = ease_out(prog(s, 1.9, 2.1))
            c = lerp_pt(self.start, self.end, ease_io(prog(s, 3.2, 4.5)))
            z = lerp(1.0, 0.8, ease_io(prog(s, 5.5, 6.7)))
            r = QRectF(c.x() - self.AREA.width() * z / 2, c.y() - self.AREA.height() * z / 2, self.AREA.width() * z,
                       self.AREA.height() * z)
            shadow(p, r, 8, 1.5 * a, 12)
            draw_image(p, self.pin_hover if 2.8 < s < 7.6 else self.pin, r, a)
        self.ptr.draw(p, s)

    def demo_sounds(self, snd, at):
        super().demo_sounds(snd, at)
        for moment, _i, k in self.typed:
            if k % 2:
                snd.key(at + moment, 0.35)


class Desktop(Clip):
    title, icon = "Hide desktop icons", "menubar.dock.rectangle"
    problem = "Your messy desktop ends up in every screenshot and recording."
    why = "One shortcut clears the screen. Your files stay where they are."
    outro, keys = "Hide or show desktop icons", "⌃⇧0"
    demo_len = 8.6
    steps = ((0.1, 2.6, "Press the shortcut", "⌃⇧0"), (2.8, 5.0, "=Now capture a clean screen", None),
             (5.1, 8.6, "Press it again to bring the icons back", "⌃⇧0"))
    sounds = ((1.4, "keys"), (3.6, "shutter"), (6.5, "keys"))

    def mess(self, p):
        names = ("Report", "Notes", "Photos", "Old", "IMG 2041", "Invoice", "Untitled", "Draft 3", "Backup", "Final",
                 "Final 2", "Budget", "Screenshot", "Music", "Trip", "Todo", "Slides", "Copy", "Archive", "Logo",
                 "Scan", "Video", "Recipes", "New folder", "Plan", "Taxes", "Ideas", "Export", "Demo", "Temp", "Mix",
                 "Misc")
        kinds = {0: ("folder.fill", "#56B0F5"), 1: ("doc.text.fill", "#FFFFFF"), 2: ("photo.fill", "#F6C66B")}
        art = {k: I.sf_image(n, 180, QColor(c)) for k, (n, c) in kinds.items()}
        spots = [(W - 100 - 128 * c, 100 + 128 * r) for c in range(3) for r in range(7)]
        spots += [(90 + 124 * c, 110 + 130 * r) for c, r in ((0, 0), (1, 0), (0, 1), (2, 1), (1, 2), (0, 3), (0, 4), (2, 4),
                                                            (1, 5), (0, 5), (2, 6))]
        for i, ((x, y), name) in enumerate(zip(spots, names)):
            k = (i * 7 + i // 3) % 3
            draw_image(p, art[k], QRectF(x - 32, y - 32, 64, 64))
            p.setFont(font(16))
            r = QRectF(x - 62, y + 34, 124, 24)
            p.setPen(QColor(0, 0, 0, 120))
            p.drawText(r.translated(0, 1.2), Qt.AlignCenter, name)
            p.setPen(QColor("white"))
            p.drawText(r, Qt.AlignCenter, name)

    def app(self, p):
        p.save()
        p.translate(W / 2, 500)
        p.scale(0.86, 0.86)
        p.translate(-WIN.center().x(), -WIN.center().y())
        I.sample_app(p)
        p.restore()

    def prepare(self):
        self.messy = smooth(desktop(self.app, self.mess))
        self.clean = smooth(desktop(self.app))

    def demo(self, p, s):
        p.drawImage(0, 0, self.clean if 1.4 <= s < 6.5 else self.messy)
        flash(p, s, 3.6)


class Share(Clip):
    title, icon = "Share with a link", "link"
    problem = "Big images and videos are awkward to send, and you can't fix them afterwards."
    why = "Send a link from your own Google Drive. You can edit the file or turn the link off later."
    outro = "Click the cloud, paste the link"
    PREFS = 3.8
    demo_len = PREFS + 13.8
    steps = ((0.1, 3.6, "Sign in with Google once, in Preferences → Cloud", None),
             (3.9, 6.6, "Click the cloud on a card", None), (6.7, 8.3, "Paste the link anywhere", "⌘V"),
             (8.8, 14.7, "Edit it later. The link stays the same", None), (14.8, 17.3, "Turn the link off any time", None))

    def prepare(self):
        self.film = kit.film
        self.prefs = Prefs("cloud-out", "cloud-in")
        spot = self.prefs.spot("sign-in")
        self.ptr = Pointer([(0, QPointF(1240, 760)), (1.4, spot), (3.4, spot), (self.PREFS, QPointF(1240, 700))], (1.8,))

    def demo(self, p, s):
        if s < self.PREFS:
            a = 1 - ease_io(prog(s, self.PREFS - 0.4, self.PREFS))
            self.film.desktop_scene(p, I.SHARE_AT, stage_only=True)
            draw_image(p, self.film.a.blurred, QRectF(0, 0, W, H), a)
            p.save()
            p.setOpacity(a)
            self.prefs.paint(p, s, (2.3,))
            p.restore()
            self.ptr.draw(p, s)
        else:
            self.film.share_scene(p, s - self.PREFS, captions=False)

    def demo_sounds(self, snd, at):
        snd.tick(at + 1.8)
        snd.chime(at + 2.3, I.note_hz(84), 0.05, 0.6)
        at += self.PREFS
        for m in (1.0, 5.98, 7.05, 9.15, 11.2, 12.0):
            snd.tick(at + m)
        snd.whoosh(at + 1.6, 1.2, 0.025)
        snd.chime(at + 2.9, I.note_hz(84), 0.07, 0.7)
        snd.whoosh(at + 4.45, 0.6, 0.035)
        snd.pop(at + 8.25, 0.06)
        snd.chime(at + 9.75, I.note_hz(86), 0.05, 0.6)


class Optimize(Clip):
    title, icon = "Smaller uploads", "arrow.down.right.and.arrow.up.left"
    problem = "Large screenshots and recordings upload slowly and fill up your Drive."
    why = "PyShot shrinks only the copy it uploads. The original on your Mac doesn't change."
    outro = "Preferences → Cloud"
    demo_len = 13.0
    steps = ((0.1, 2.2, "Open Preferences → Cloud", None), (2.3, 4.7, "Set Optimize images to “Same quality”", None),
             (5.1, 8.2, "Share as usual", None), (8.6, 13.0, "=Same picture, much less to upload", None))
    sounds = ((2.9, "tick"), (6.0, "tick"), (8.0, "pop"), (8.5, "whoosh"))

    def prepare(self):
        from pyshot.net import Job
        from pyshot.optimize import prepared
        self.bg = smooth(kit.app_desktop)
        self.back = blurred(self.bg)
        self.prefs = Prefs("cloud-in", "cloud-same")
        shot = TMP / "sample.png"
        crop(kit.app_desktop, WIN).save(str(shot))
        self.sizes = [("Original", shot.stat().st_size)]
        for level, name in (("same", "Same quality"), ("small", "Smallest file")):
            with prepared(shot, level, Job()) as ready:
                self.sizes.append((name, ready.path.stat().st_size))
        saved = round(100 * (1 - self.sizes[1][1] / self.sizes[0][1]))
        self.card = CardView(QImage(str(shot)))
        self.optimizing = [self.card.status("Optimizing…", k / 12) for k in range(13)]
        self.uploading = [self.card.status("Uploading…", k / 12) for k in range(13)]
        self.copied = self.card.status(f"Link copied · {saved}% smaller")
        spot, cloud = self.prefs.spot("optimize"), self.card.spot("cloud_btn")
        self.ptr = Pointer([(0, QPointF(1240, 860)), (0.8, QPointF(1240, 860)), (2.5, spot), (3.6, spot), (5.8, cloud),
                            (8.4, cloud)], (2.9, 6.0))

    def demo(self, p, s):
        p.drawImage(0, 0, self.bg)
        if s < 5.0:
            a = 1 - ease_io(prog(s, 4.6, 5.0))
            draw_image(p, self.back, QRectF(0, 0, W, H), a)
            p.save()
            p.setOpacity(a)
            self.prefs.paint(p, s, (2.95,))
            p.restore()
        if s >= 4.8:
            img = self.card.idle
            if s >= 7.95:
                img = self.copied
            elif s >= 6.7:
                img = self.uploading[int(12 * prog(s, 6.7, 7.9))]
            elif s >= 6.05:
                img = self.optimizing[int(12 * prog(s, 6.05, 6.65))]
            elif s >= 5.6:
                img = self.card.hover
            self.card.slide(p, s, 4.8, img)
        x = ease_io(prog(s, 8.5, 9.0))
        if x > 0:
            draw_image(p, self.back, QRectF(0, 0, W, H), x)
            r = QRectF(410, 210 + (1 - x) * 30, 1100, 600)
            p.save()
            p.setOpacity(x)
            shadow(p, r, 30, 1.4, 16)
            box(p, r, 30, "white")
            text(p, r.x() + 70, r.y() + 92, "One sample screenshot", 34)
            full = self.sizes[0][1]
            for i, (name, size) in enumerate(self.sizes):
                y = r.y() + 170 + i * 134
                text(p, r.x() + 70, y, name, 28, INK if i < 2 else GRAY, "Medium")
                w = (r.width() - 320) * size / full * ease_out(prog(s, 9.0 + 0.25 * i, 9.7 + 0.25 * i))
                box(p, QRectF(r.x() + 70, y + 20, max(8, w), 44), 10, ("#C7C7CC", "#0A84FF", "#8EC5FF")[i])
                text(p, r.x() + 70 + max(8, w) + 20, y + 52, f"{size / 1000:,.0f} KB", 28)
            p.restore()
        if s < 8.5:
            self.ptr.draw(p, s)


# ---------------------------------------------------------------- installing and first steps

class Setup(Clip):
    """The one clip with another shape: a terminal, one permission, and a first capture."""
    title, icon = "Install PyShot", "arrow.down.circle"
    outro = "You're ready"
    TERM = QRectF(300, 110, 1320, 780)
    # (start, "$" for something you type or "" for output, text)
    TERMINAL = ((0.8, "$", "git clone https://github.com/pypy-studio-universe/PyShot.git"), (3.4, "", "Cloning into 'PyShot'..."),
                (4.2, "$", "cd PyShot"),
                (6.6, "$", "python3 -m venv .venv"), (8.4, "$", ".venv/bin/pip install -r requirements.txt"),
                (10.8, "", "Successfully installed PySide6 numpy pyobjc ..."),
                (12.8, "$", "./scripts/make_app.sh"), (14.4, "", "Building dist/PyShot.app"), (15.2, "", "Done."),
                (16.2, "$", "open dist/PyShot.app"))
    INTRO, TERM_LEN, ALLOW, MENU = 6.0, 18.4, 9.2, 5.2
    SPEED = 34                      # characters a second

    def prepare(self):
        self.capture, self.quick = Capture(), QuickAccess()
        self.before = smooth(desktop(app="Terminal", pyshot=False))
        self.empty = smooth(desktop(app="System Settings"))
        self.app_icon = QImage(str(ROOT / "assets/brand/pyshot-app-icon.png")).scaled(168, 168, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        m = kit.spots["menu"]
        self.menu_size = m * 1.35
        bounds = [self.INTRO, self.TERM_LEN, self.ALLOW, self.MENU, 9.4, 4.5]
        self.at = [sum(bounds[:i]) for i in range(len(bounds) + 1)]
        self.total = self.at[-1] + 4.0
        self.toggle = QPointF(1390, 477)
        self.quit_btn = QPointF(1130, 640)
        self.ptr_allow = Pointer([(0, QPointF(1240, 860)), (1.6, self.toggle), (2.6, self.toggle), (4.6, self.quit_btn),
                                  (9, self.quit_btn)], (2.0, 5.3))
        img, p = canvas()
        self.mark_at = I.menubar(p, kit.mark, None, kit.menu_icons)[0].center()
        p.end()
        first = QPointF(self.menu_rect.x() + 90, self.menu_rect.y() + kit.spots["menu-first"].y() * 1.35)
        self.ptr_menu = Pointer([(0, QPointF(1130, 640)), (1.4, self.mark_at), (2.4, self.mark_at), (3.4, first), (6, first)],
                                (1.8,))

    @property
    def dur(self):
        return self.total

    @cached_property
    def menu_rect(self):
        return QRectF(min(self.mark_at.x() - 20, W - self.menu_size.x() - 20), 40, self.menu_size.x(), self.menu_size.y())

    # ---- scenes, each on its own clock
    def welcome(self, p, t):
        p.fillRect(QRectF(0, 0, W, H), PAPER)
        a = ease_out(prog(t, 0, 0.5))
        p.save()
        p.setOpacity(a)
        draw_image(p, kit.big_mark, QRectF(300, 180, 110, 110))
        text(p, 446, 262, "Install PyShot", 76)
        p.setPen(QPen(QColor(17, 17, 17, 46), 2))
        p.drawLine(QPointF(300, 352), QPointF(300 + 1320 * a, 352))
        p.restore()
        rows = (("You need", "A Mac, Python 3.11 or newer, and Git"),
                ("For recording", "ffmpeg: brew install ffmpeg"),
                ("How", "Three steps in Terminal, then one permission"))
        for i, (k, v) in enumerate(rows):
            a = ease_out(prog(t, 0.6 + 0.7 * i, 1.1 + 0.7 * i))
            p.save()
            p.setOpacity(a)
            y = 452 + i * 160 + (1 - a) * 16
            text(p, 300, y, k, 30, GRAY)
            text(p, 300, y + 58, v, 44)
            p.restore()

    def terminal(self, p, t):
        p.drawImage(0, 0, self.before)
        r = window(p, self.TERM, "Terminal", dark=True, body="#17171A")
        f = QFont("Menlo")
        f.setPixelSize(27)
        p.setFont(f)
        y, last = r.y() + 58, None
        for at, kind, words in self.TERMINAL:
            if t < at:
                break
            x = r.x() + 40
            if kind:
                p.setPen(QColor("#34C759"))
                p.drawText(QPointF(x, y), "%")
                x += 34
                words = words[: int((t - at) * self.SPEED) + 1]
                last = QPointF(x + text_w(f, words) + 4, y)
            p.setPen(QColor("white") if kind else QColor("#9A9AA2"))
            p.drawText(QPointF(x, y), words)
            y += 54 if kind else 58
        if last is not None and (int(t * 2) % 2 == 0):
            p.fillRect(QRectF(last.x(), last.y() - 23, 14, 30), QColor("#D0D0D6"))
        p.restore()
        step(p, t, 0.2, 5.9, 1, "Get the code")
        step(p, t, 6.0, 12.1, 2, "Install what it needs")
        step(p, t, 12.2, self.TERM_LEN, 3, "Build the app and open it")

    def allow(self, p, t):
        p.drawImage(0, 0, self.empty)
        r = window(p, QRectF(430, 170, 1060, 640), "Privacy & Security")
        text(p, r.x() + 60, r.y() + 80, "Screen & System Audio Recording", 36)
        text(p, r.x() + 60, r.y() + 122, "Choose which apps may see your screen.", 23, QColor("#8E8E93"), "Medium")
        row = QRectF(r.x() + 50, r.y() + 210, r.width() - 100, 106)
        box(p, row, 18, "#F4F4F7")
        draw_image(p, self.app_icon, QRectF(row.x() + 20, row.y() + 13, 80, 80))
        text(p, row.x() + 120, row.y() + 64, "PyShot", 30)
        on = ease_out(prog(t, 2.05, 2.3))
        knob = QRectF(self.toggle.x() - 36, self.toggle.y() - 21, 72, 42)
        box(p, knob, 21, QColor(int(lerp(209, 52, on)), int(lerp(209, 199, on)), int(lerp(214, 89, on))))
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(lerp(knob.x() + 21, knob.right() - 21, on), knob.center().y()), 18, 18)
        a = ease_out(prog(t, 3.1, 3.5))
        if a > 0:                                    # macOS asks for this itself
            p.setOpacity(a)
            text(p, r.x() + 60, r.y() + 368, "PyShot can record your screen after you quit it and open it again.", 24,
                 QColor("#3A3A3C"), "Medium")
            for x, name, main in ((880, "Later", False), (1030, "Quit & Reopen", True)):
                b = QRectF(x, 612, 130 if not main else 200, 56)
                box(p, b, 13, BLUE if main else "#E9E9EE")
                p.setPen(QColor("white") if main else INK)
                p.setFont(font(22))
                p.drawText(b, Qt.AlignCenter, name)
        p.restore()
        step(p, t, 0.2, 3.2, 4, "Allow screen recording for PyShot")
        step(p, t, 3.3, self.ALLOW, None, "Then quit PyShot and open it again")
        self.ptr_allow.draw(p, t)

    def menu(self, p, t):
        p.drawImage(0, 0, self.capture.bg)
        a = ease_out(prog(t, 1.85, 2.0))
        if a > 0:
            r = self.menu_rect
            shadow(p, r, 12, 1.3 * a)
            draw_image(p, kit.photo("menu-area" if t >= 3.2 else "menu"), r, a)
        step(p, t, 0.2, self.MENU, None, "PyShot lives in your menu bar")
        self.ptr_menu.draw(p, t)

    def first_capture(self, p, t):
        self.capture.demo(p, t + 0.6)
        step(p, t, 0.1, 4.3, None, "Take your first screenshot", "⌃⇧4")
        step(p, t, 4.4, 6.8, None, "Drag over the area, then let go")
        step(p, t, 6.9, 9.4, None, "It appears on the left")

    def use_it(self, p, t):
        s = t + 0.9
        p.drawImage(0, 0, self.capture.bg)
        q = self.quick
        img = q.copied if 3.35 <= s < 4.9 else q.card.hover if s >= 1.65 else q.card.idle
        q.card.slide(p, 9, 0, img)
        step(p, t, 0.1, 4.5, None, "Copy it, save it, mark it up or share it")
        q.ptr.draw(p, min(s, 4.5))

    def last(self, p, t):
        self.closing(p, t)

    def frame(self, t) -> QImage:
        scenes = (self.welcome, self.terminal, self.allow, self.menu, self.first_capture, self.use_it, self.last)
        i = max(k for k in range(len(scenes)) if t >= self.at[k])
        img, p = canvas()
        scenes[i](p, t - self.at[i])
        if i and t - self.at[i] < 0.4:
            before = self.at[i] - self.at[i - 1] - 0.001
            blend(p, lambda q: scenes[i - 1](q, before), 1 - ease_io(prog(t, self.at[i], self.at[i] + 0.4)))
        p.end()
        return img

    def closing(self, p, e):
        super().closing(p, e)
        film_line(p, "There's a short clip for every feature in the guide.", 640, ease_out(prog(e, 0.4, 0.9)), 34, GRAY)

    def score(self, snd):
        snd.chime(0.05, I.note_hz(79), 0.07)
        for k in range(3):
            snd.pop(0.65 + 0.7 * k, 0.04)
        term = self.at[1]
        for at, kind, words in self.TERMINAL:
            if kind:
                for k in range(0, len(words), 2):
                    snd.key(term + at + k / self.SPEED, 0.3)
        allow, menu, shot, use, end = self.at[2:7]
        for m in (allow + 2.0, allow + 5.3, menu + 1.8, use + 2.4):
            snd.tick(m)
        for m, name in ((1.1, "keys"), (5.1, "tick"), (7.1, "shutter"), (7.6, "pop")):
            if name == "keys":
                for k in range(3):
                    snd.key(shot + m - 0.84 + 0.12 * k)
            else:
                getattr(snd, name)(shot + m - 0.6)
        for i, m in enumerate((76, 79, 84)):
            snd.chime(end + 0.15 + 0.11 * i, I.note_hz(m), 0.06, 1.1)


CLIPS = {"setup": Setup, "capture": Capture, "quick-access": QuickAccess, "markup": Markup, "private": Private,
         "window": Window, "scrolling": Scrolling, "timer": Timer, "record": Record, "pin": Pin, "desktop": Desktop,
         "share": Share, "optimize": Optimize}


# ---------------------------------------------------------------- main

def render(name: str):
    clip = CLIPS[name]()
    mp4, gif = ROOT / "media" / "guides" / f"{name}.mp4", ROOT / "docs" / "images" / "guides" / f"{name}.gif"
    for f in (mp4, gif):
        f.parent.mkdir(parents=True, exist_ok=True)
    wav = TMP / "sound.wav"
    clip.sound(wav)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-framerate",
           str(FPS), "-i", "-", "-i", str(wav), "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-preset", "medium",
           "-crf", "22", "-pix_fmt", "yuv420p", "-profile:v", "high", "-c:a", "aac", "-b:a", "128k", "-movflags",
           "+faststart", "-shortest", str(mp4)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for i in range(round(clip.dur * FPS)):
        img = clip.frame(i / FPS)        # keep it: constBits() doesn't, and the pixels would be freed mid-copy
        proc.stdin.write(bytes(img.constBits()))
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit(f"{name}: ffmpeg failed")
    if name != "setup":                              # the guide page shows the steps; its text explains the rest
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(CARD_S), "-t", str(clip.demo_len), "-i", str(mp4),
                        "-vf", "fps=10,scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];"
                        "[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle", str(gif)], check=True)
    print(f"{name}: {clip.dur:.1f} s", flush=True)


def render_all(names):
    env = {**os.environ, "PYSHOT_GUIDE_PHOTOS": str(photograph(TMP / "photos"))}
    waiting, running = list(names), {}
    while waiting or running:
        while waiting and len(running) < WORKERS:
            name = waiting.pop(0)
            running[name] = subprocess.Popen([sys.executable, __file__, "--one", name], env=env)
        time.sleep(0.1)
        for name, proc in list(running.items()):
            if proc.poll() is not None:
                del running[name]
                if proc.returncode:
                    for other in running.values():
                        other.terminate()
                    raise SystemExit(f"{name} could not be rendered")


def render_stills(out: Path, name: str, times):
    out.mkdir(parents=True, exist_ok=True)
    clip = CLIPS[name]()
    for t in times:
        clip.frame(t).save(str(out / f"{name}-{t:05.2f}.png"))


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--photos"]:
        take_photos(Path(args[1]))
    elif args[:1] == ["--one"]:
        render(args[1])
    elif args[:1] == ["--stills"]:
        render_stills(Path(args[1]), args[2], [float(x) for x in args[3:]])
    else:
        unknown = [a for a in args if a not in CLIPS]
        if unknown:
            raise SystemExit(f"No clip called {', '.join(unknown)}. There are: {', '.join(CLIPS)}")
        render_all(args or list(CLIPS))
