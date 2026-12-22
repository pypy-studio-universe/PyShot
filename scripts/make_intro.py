"""Render PyShot's ~47 s intro video (1920×1080, 30 fps, with sound).

    python scripts/make_intro.py [out.mp4]          # full video (default: media/pyshot-intro.mp4)
    python scripts/make_intro.py --stills DIR t1 t2  # single frames as PNG, for review

Everything is drawn in code: the logo comes from pyshot/logo.py, and the app windows in the video
are real PyShot widgets (Quick Access card, Markup editor, record panel, HUD, Google Drive window)
rendered without showing them. The Drive window is filled with sample files; nothing goes online.
"""
from __future__ import annotations

import math
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "2")          # widgets render at Retina resolution
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import numpy as np  # noqa: E402
from PySide6.QtCore import QPointF, QRect, QRectF, QSettings, Qt  # noqa: E402
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter,  # noqa: E402
                           QPainterPath, QPen, QPolygonF, QRadialGradient, QTransform)
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication([])
_TMP = tempfile.TemporaryDirectory()
QSettings.setDefaultFormat(QSettings.IniFormat)        # never touch the user's real PyShot settings
QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, _TMP.name)

import make_logo  # noqa: E402
from pyshot import config, logo, macos  # noqa: E402

config.CAPTURES_DIR = Path(_TMP.name) / "captures"

W, H, FPS = 1920, 1080, 30
SHARE_AT, SHARE_LEN = 16.2, 14.0     # the sharing chapter is cut into the original 33 s story here
DUR = 33.0 + SHARE_LEN
WORKERS = 4                          # the frames are rendered by this many processes


def at(t):
    """A moment of the original story on the final timeline."""
    return t if t <= SHARE_AT else t + SHARE_LEN


INK = QColor("#111111")
PAPER = QColor("#FBFBFA")
GRAY = QColor("#6E6E73")
RED = QColor("#FF3B30")
YELLOW = QColor("#FFD43B")


# ---------------------------------------------------------------- helpers

def clamp(x, a=0.0, b=1.0):
    return max(a, min(b, x))


def prog(t, a, b):
    return clamp((t - a) / (b - a)) if b > a else float(t >= a)


def ease_out(x):
    return 1 - (1 - x) ** 3


def ease_io(x):
    return 4 * x ** 3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2


def ease_back(x, s=1.5):
    return 1 + (s + 1) * (x - 1) ** 3 + s * (x - 1) ** 2


def lerp(a, b, x):
    return a + (b - a) * x


def lerp_pt(a, b, x):
    return QPointF(lerp(a.x(), b.x(), x), lerp(a.y(), b.y(), x))


def lerp_rect(a: QRectF, b: QRectF, x):
    return QRectF(lerp(a.x(), b.x(), x), lerp(a.y(), b.y(), x), lerp(a.width(), b.width(), x),
                  lerp(a.height(), b.height(), x))


def font(px, style="Demi Bold"):
    f = QFont("Avenir Next")
    f.setStyleName(style)
    f.setPixelSize(int(px))
    return f


def text_w(f, s):
    return QFontMetricsF(f).horizontalAdvance(s)


def sf_image(name, px, color=INK):
    png = macos.sf_symbol_png(name, (color.red(), color.green(), color.blue(), 255), px * 0.8, px, 2)
    img = QImage()
    if png:
        img.loadFromData(png)
    return img


def shadow(p: QPainter, rect: QRectF, radius, strength=1.0, dy=10):
    """Soft drop shadow made of stacked translucent rounded rects."""
    p.save()
    p.setPen(Qt.NoPen)
    for i in range(12, 0, -1):
        g = i * 2.2
        p.setBrush(QColor(0, 0, 0, int((2 + 0.9 * (12 - i)) * strength)))
        p.drawRoundedRect(rect.adjusted(-g, -g + dy, g, g + dy), radius + g, radius + g)
    p.restore()


def draw_image(p: QPainter, img: QImage, rect: QRectF, opacity=1.0):
    if opacity <= 0.001 or img.isNull():
        return
    p.save()
    p.setOpacity(p.opacity() * opacity)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    p.drawImage(rect, img)
    p.restore()


def logical(img: QImage) -> QRectF:
    d = img.devicePixelRatio() or 1.0
    return QRectF(0, 0, img.width() / d, img.height() / d)


# ---------------------------------------------------------------- logo as polylines (for the draw-on animation)

def svg_polylines(d: str, steps=28):
    """My logo paths only use M, L, A (circular, no rotation) and Z: turn them into point lists."""
    tok = re.findall(r"[MLAZ]|-?\d+(?:\.\d+)?", d)
    out, cur, start, i = [], [], None, 0
    while i < len(tok):
        c = tok[i]
        if c == "M":
            if cur:
                out.append(cur)
            start = (float(tok[i + 1]), float(tok[i + 2]))
            cur = [start]
            i += 3
        elif c == "L":
            cur.append((float(tok[i + 1]), float(tok[i + 2])))
            i += 3
        elif c == "A":
            r = float(tok[i + 1])
            large, sweep = int(float(tok[i + 4])), int(float(tok[i + 5]))
            x2, y2 = float(tok[i + 6]), float(tok[i + 7])
            x1, y1 = cur[-1]
            dx2, dy2 = (x1 - x2) / 2, (y1 - y2) / 2
            r = max(r, math.hypot(dx2, dy2))
            den = dx2 * dx2 + dy2 * dy2
            sq = max(0.0, (r * r - den) / den) if den else 0.0
            coef = math.sqrt(sq) * (-1 if large == sweep else 1)
            cx, cy = coef * dy2 + (x1 + x2) / 2, -coef * dx2 + (y1 + y2) / 2
            a1 = math.atan2(y1 - cy, x1 - cx)
            da = math.atan2(y2 - cy, x2 - cx) - a1
            if sweep and da < 0:
                da += 2 * math.pi
            if not sweep and da > 0:
                da -= 2 * math.pi
            n = max(4, int(abs(da) / (math.pi / 2) * steps))
            cur += [(cx + r * math.cos(a1 + da * k / n), cy + r * math.sin(a1 + da * k / n)) for k in range(1, n + 1)]
            i += 8
        elif c == "Z":
            cur.append(start)
            i += 1
        else:
            i += 1
    if cur:
        out.append(cur)
    return out


class Stroke:
    def __init__(self, pts):
        self.pts = pts
        self.cum = [0.0]
        for a, b in zip(pts, pts[1:]):
            self.cum.append(self.cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self.length = self.cum[-1]

    def path(self, frac: float) -> QPainterPath | None:
        if frac <= 0:
            return None
        target = self.length * min(1.0, frac)
        p = QPainterPath(QPointF(*self.pts[0]))
        for k in range(1, len(self.pts)):
            if self.cum[k] >= target:
                a, b = self.pts[k - 1], self.pts[k]
                seg = self.cum[k] - self.cum[k - 1]
                x = (target - self.cum[k - 1]) / seg if seg else 1
                p.lineTo(lerp(a[0], b[0], x), lerp(a[1], b[1], x))
                return p
            p.lineTo(*self.pts[k])
        return p


class Logo:
    def __init__(self):
        g = logo.LEVELS["full"]
        paths, self.width = logo.mark_paths("full")
        n_corner = 4 * g["n"]
        self.corners = [Stroke(pl) for d in paths[:n_corner] for pl in svg_polylines(d)]
        self.corner_line = [k // 4 for k in range(n_corner)]          # which of the 3 parallel lines
        self.rings = [Stroke(pl) for d in paths[n_corner:] for pl in svg_polylines(d)]
        f = make_logo.word_font(60)
        glyphs = [make_logo.glyph(ch, f) for ch in make_logo.WORD]
        gap = 0.50 * f.pixelSize()
        total = sum(a for _, a in glyphs) + gap * (len(glyphs) - 1)
        self.letters = []
        s = -total / 2
        for gl, adv in glyphs:
            theta = (s + adv / 2) / 566
            t = QTransform()
            t.translate(500 + 566 * math.sin(theta), 500 + 566 * math.cos(theta))
            t.rotate(-math.degrees(theta))
            t.translate(-adv / 2, 0)
            self.letters.append((t.map(gl), theta))
            s += adv + gap

    def draw(self, p: QPainter, center: QPointF, scale: float, t: float, color=INK, start=0.0, speed=1.0,
             word=True):
        """Draw the logo `t` seconds into its animation (lines draw on, then the name rises in)."""
        tt = (t - start) * speed
        p.save()
        p.translate(center)
        p.scale(scale, scale)
        p.translate(-500, -500)
        pen = QPen(color, self.width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)
        for st, k in zip(self.corners, self.corner_line):
            path = st.path(ease_io(prog(tt, 0.25 + 0.14 * k, 1.35 + 0.14 * k)))
            if path is not None:
                p.drawPath(path)
        for i, st in enumerate(self.rings):
            path = st.path(ease_io(prog(tt, 0.55 + 0.16 * i, 1.55 + 0.16 * i)))
            if path is not None:
                p.drawPath(path)
        if word:
            p.setPen(Qt.NoPen)
            for j, (gl, theta) in enumerate(self.letters):
                a = ease_out(prog(tt, 1.85 + 0.08 * j, 2.35 + 0.08 * j))
                if a <= 0:
                    continue
                p.save()
                p.setOpacity(a)
                rise = (1 - a) * 26
                p.translate(math.sin(theta) * rise, math.cos(theta) * rise)   # start further out, settle in
                p.setBrush(color)
                p.drawPath(gl)
                p.restore()
        p.restore()


# ---------------------------------------------------------------- the desktop and the "app" being captured

WIN = QRectF(400, 150, 1120, 700)                 # the sample app window (logical px)
SEL = QRectF(626, 284, 880, 512)                  # the area captured in the video
REC = QRectF(560, 236, 800, 480)                  # the area recorded


def wallpaper(p: QPainter, w, h):
    g = QLinearGradient(0, 0, w, h)
    g.setColorAt(0, QColor("#D9E4FF"))
    g.setColorAt(0.55, QColor("#E8E0FF"))
    g.setColorAt(1, QColor("#FFE2D4"))
    p.fillRect(QRectF(0, 0, w, h), g)
    for cx, cy, r, col in ((0.16, 0.22, 0.48, "#8FB0FF"), (0.88, 0.82, 0.55, "#FFAE96"),
                           (0.72, 0.12, 0.36, "#C6A4FF"), (0.30, 0.95, 0.40, "#A8E0FF")):
        rg = QRadialGradient(QPointF(cx * w, cy * h), r * w)
        c = QColor(col)
        c.setAlpha(170)
        rg.setColorAt(0, c)
        c2 = QColor(col)
        c2.setAlpha(0)
        rg.setColorAt(1, c2)
        p.fillRect(QRectF(0, 0, w, h), rg)


def chart_points(rect: QRectF):
    vals = [0.32, 0.38, 0.35, 0.47, 0.44, 0.58, 0.55, 0.66, 0.62, 0.78, 0.74, 0.92]
    return [QPointF(rect.left() + rect.width() * i / (len(vals) - 1), rect.bottom() - rect.height() * v)
            for i, v in enumerate(vals)]


def sample_app(p: QPainter):
    """A made-up analytics app, drawn in logical coordinates at WIN."""
    shadow(p, WIN, 14, 1.4, 18)
    body = QPainterPath()
    body.addRoundedRect(WIN, 14, 14)
    p.fillPath(body, QColor("white"))
    p.save()
    p.setClipPath(body)
    x0, y0 = WIN.left(), WIN.top()
    p.fillRect(QRectF(x0, y0, WIN.width(), 52), QColor("#F6F6F8"))
    p.fillRect(QRectF(x0, y0 + 52, 210, WIN.height() - 52), QColor("#F2F2F5"))
    p.fillRect(QRectF(x0, y0 + 51, WIN.width(), 1), QColor("#E2E2E6"))
    for i, col in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(col))
        p.drawEllipse(QPointF(x0 + 24 + 22 * i, y0 + 26), 7, 7)
    p.setPen(QColor("#3A3A3C"))
    p.setFont(font(15))
    p.drawText(QRectF(x0, y0, WIN.width(), 52), Qt.AlignCenter, "Analytics")
    # sidebar
    p.setFont(font(15, "Medium"))
    for i, name in enumerate(("Overview", "Reports", "Customers", "Campaigns", "Settings")):
        r = QRectF(x0 + 12, y0 + 72 + i * 42, 186, 34)
        if i == 0:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#E3E8FF"))
            p.drawRoundedRect(r, 8, 8)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#4F7CFF") if i == 0 else QColor("#C7C7CC"))
        p.drawRoundedRect(QRectF(r.left() + 12, r.top() + 10, 14, 14), 4, 4)
        p.setPen(QColor("#3557E0") if i == 0 else QColor("#3A3A3C"))
        p.drawText(r.adjusted(38, 0, 0, 0), Qt.AlignVCenter, name)
    # header
    cx = x0 + 242
    p.setPen(INK)
    p.setFont(font(30))
    p.drawText(QPointF(cx, y0 + 104), "Overview")
    p.setPen(QColor("#8E8E93"))
    p.setFont(font(15, "Medium"))
    p.drawText(QPointF(cx, y0 + 128), "Week of December 14")
    # KPI cards
    cw = (WIN.right() - 32 - cx - 36) / 3
    kpis = (("Revenue", "$48.2k", "+24%"), ("Active users", "12,480", "+8.1%"), ("Conversion", "3.9%", "+0.6 pt"))
    for i, (label, value, delta) in enumerate(kpis):
        r = QRectF(cx + i * (cw + 18), y0 + 150, cw, 120)
        p.setPen(QPen(QColor("#E5E5EA"), 1))
        p.setBrush(QColor("white"))
        p.drawRoundedRect(r, 14, 14)
        p.setPen(QColor("#8E8E93"))
        p.setFont(font(14, "Medium"))
        p.drawText(QPointF(r.left() + 20, r.top() + 34), label)
        p.setPen(INK)
        p.setFont(font(32))
        p.drawText(QPointF(r.left() + 20, r.top() + 78), value)
        p.setPen(QColor("#1FA34A"))
        p.setFont(font(14))
        p.drawText(QPointF(r.left() + 20, r.top() + 102), "▲ " + delta + " vs last week")
    # line chart
    lc = QRectF(cx, y0 + 290, (WIN.right() - 32 - cx) * 0.62, 340)
    p.setPen(QPen(QColor("#E5E5EA"), 1))
    p.setBrush(QColor("white"))
    p.drawRoundedRect(lc, 14, 14)
    p.setPen(INK)
    p.setFont(font(17))
    p.drawText(QPointF(lc.left() + 20, lc.top() + 34), "Revenue")
    plot = lc.adjusted(24, 64, -24, -36)
    p.setPen(QPen(QColor("#EFEFF2"), 1))
    for k in range(5):
        y = plot.top() + plot.height() * k / 4
        p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
    pts = chart_points(plot)
    line = QPainterPath(pts[0])
    for a, b in zip(pts, pts[1:]):
        mx = (a.x() + b.x()) / 2
        line.cubicTo(QPointF(mx, a.y()), QPointF(mx, b.y()), b)
    area = QPainterPath(line)
    area.lineTo(plot.bottomRight())
    area.lineTo(plot.bottomLeft())
    area.closeSubpath()
    grad = QLinearGradient(0, plot.top(), 0, plot.bottom())
    grad.setColorAt(0, QColor(79, 124, 255, 90))
    grad.setColorAt(1, QColor(79, 124, 255, 0))
    p.fillPath(area, grad)
    p.setPen(QPen(QColor("#4F7CFF"), 3.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)
    p.drawPath(line)
    p.setPen(QPen(QColor("white"), 3))
    p.setBrush(QColor("#4F7CFF"))
    p.drawEllipse(pts[-1], 6, 6)
    # bar chart
    bc = QRectF(lc.right() + 18, lc.top(), WIN.right() - 32 - lc.right() - 18, 340)
    p.setPen(QPen(QColor("#E5E5EA"), 1))
    p.setBrush(QColor("white"))
    p.drawRoundedRect(bc, 14, 14)
    p.setPen(INK)
    p.setFont(font(17))
    p.drawText(QPointF(bc.left() + 20, bc.top() + 34), "Signups")
    vals = (0.42, 0.55, 0.48, 0.70, 0.62, 0.86, 0.74)
    bw = (bc.width() - 48) / len(vals)
    p.setFont(font(12, "Medium"))
    for i, v in enumerate(vals):
        bh = (bc.height() - 110) * v
        r = QRectF(bc.left() + 24 + i * bw + bw * 0.18, bc.bottom() - 40 - bh, bw * 0.64, bh)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#7C5CFF") if i == 5 else QColor("#C9C2FF"))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QColor("#8E8E93"))
        p.drawText(QRectF(r.left() - 6, bc.bottom() - 34, r.width() + 12, 20), Qt.AlignCenter, "MTWTFSS"[i])
    p.restore()
    p.setPen(QPen(QColor(0, 0, 0, 40), 1))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(WIN, 14, 14)
    return plot, pts


def menubar(p: QPainter, mark: QImage, rec_secs: float | None = None, icons_img=None, app="Analytics"):
    p.save()
    p.fillRect(QRectF(0, 0, W, 34), QColor(255, 255, 255, 150))
    p.fillRect(QRectF(0, 34, W, 1), QColor(0, 0, 0, 22))
    p.setPen(QColor("#1D1D1F"))
    p.setFont(font(16))
    p.drawText(QPointF(22, 23), app)
    p.setFont(font(16, "Medium"))
    x = 22 + text_w(font(16), app) + 26
    for m in ("File", "Edit", "View", "Window", "Help"):
        p.drawText(QPointF(x, 23), m)
        x += text_w(font(16, "Medium"), m) + 24
    clock = "Tue Dec 22  9:41 AM"
    cw = text_w(font(16, "Medium"), clock)
    p.drawText(QPointF(W - 22 - cw, 23), clock)
    x = W - 22 - cw - 18
    for img in icons_img or []:
        x -= 26
        draw_image(p, img, QRectF(x, 5, 24, 24))
        x -= 12
    x -= 24
    mark_rect = QRectF(x, 6, 22, 22)
    draw_image(p, mark, mark_rect)
    rec_rect = None
    if rec_secs is not None:
        label = f"◼ 0:{int(rec_secs):02d}"
        tw = text_w(font(15), label)
        rec_rect = QRectF(x - 16 - tw - 20, 6, tw + 20, 22)
        p.setPen(Qt.NoPen)
        p.setBrush(RED)
        p.drawRoundedRect(rec_rect, 6, 6)
        p.setPen(QColor("white"))
        p.setFont(font(15))
        p.drawText(rec_rect, Qt.AlignCenter, label)
    p.restore()
    return mark_rect, rec_rect


def cursor(p: QPainter, pos: QPointF, kind="arrow", press=0.0):
    p.save()
    p.translate(pos)
    p.setRenderHint(QPainter.Antialiasing)
    if kind == "cross":
        for col, w in ((QColor(255, 255, 255, 230), 4.0), (INK, 1.6)):
            p.setPen(QPen(col, w, Qt.SolidLine, Qt.RoundCap))
            p.drawLine(QPointF(-16, 0), QPointF(-5, 0))
            p.drawLine(QPointF(5, 0), QPointF(16, 0))
            p.drawLine(QPointF(0, -16), QPointF(0, -5))
            p.drawLine(QPointF(0, 5), QPointF(0, 16))
    else:
        s = 1.15 * (1 - 0.12 * press)
        p.scale(s, s)
        poly = QPolygonF([QPointF(*xy) for xy in ((0, 0), (0, 25), (6.2, 19.4), (10.4, 29), (14.6, 27.2),
                                                  (10.6, 18), (18.4, 18))])
        p.setPen(QPen(QColor("white"), 2.2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.setBrush(INK)
        p.drawPolygon(poly)
    p.restore()


def click_ring(p: QPainter, pos: QPointF, x: float, color=INK):
    if not 0 < x < 1:
        return
    p.save()
    p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), int(200 * (1 - x))), 3))
    p.setBrush(Qt.NoBrush)
    r = 10 + 26 * ease_out(x)
    p.drawEllipse(pos, r, r)
    p.restore()


def caption(p: QPainter, t, start, end, text, keys=None, y=1000):
    a = ease_out(prog(t, start, start + 0.35)) * (1 - prog(t, end - 0.25, end))
    if a <= 0:
        return
    f = font(30)
    kf = font(24)
    tw = text_w(f, text)
    kw = (text_w(kf, keys) + 28) if keys else 0
    w = tw + 64 + (kw + 18 if keys else 0)
    r = QRectF(W / 2 - w / 2, y - 34 + (1 - a) * 18, w, 68)
    p.save()
    p.setOpacity(a)
    shadow(p, r, 34, 0.8, 8)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(17, 17, 17, 235))
    p.drawRoundedRect(r, 34, 34)
    p.setPen(QColor("white"))
    p.setFont(f)
    p.drawText(QRectF(r.left() + 32, r.top(), tw + 4, r.height()), Qt.AlignVCenter, text)
    if keys:
        kr = QRectF(r.left() + 32 + tw + 18, r.top() + 15, kw, 38)
        p.setPen(QPen(QColor(255, 255, 255, 90), 1.5))
        p.setBrush(QColor(255, 255, 255, 30))
        p.drawRoundedRect(kr, 10, 10)
        p.setPen(QColor("white"))
        p.setFont(kf)
        p.drawText(kr, Qt.AlignCenter, keys)
    p.restore()


# ---------------------------------------------------------------- assets: real PyShot windows, rendered offscreen

class FakeApp:
    def __getattr__(self, _name):
        return lambda *a, **k: None


class Assets:
    def __init__(self):
        from pyshot import markup_items as M
        from pyshot.editor import Editor
        from pyshot.overlay import Capture, QuickAccess
        from pyshot.record_ui import RecordPanel
        from pyshot.widgets import HUD

        self.logo = Logo()
        # desktop at 2× (wallpaper + sample app), then the 1× frame background and a blurred copy
        big = QImage(W * 2, H * 2, QImage.Format_RGB32)
        p = QPainter(big)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        p.scale(2, 2)
        wallpaper(p, W, H)
        self.plot, self.chart = sample_app(p)
        p.end()
        self.desktop = big.scaled(W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        self.blurred = (big.scaled(W // 14, H // 14, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                        .scaled(W, H, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        self.shot = big.copy(QRect(int(SEL.x() * 2), int(SEL.y() * 2), int(SEL.width() * 2), int(SEL.height() * 2)))
        self.shot.setDevicePixelRatio(2)
        self.mark = logo.render_svg(logo.mark_svg("#1D1D1F", "simple"), 44)
        self.menu_icons = [sf_image("battery.75percent", 48, QColor("#1D1D1F")), sf_image("wifi", 48, QColor("#1D1D1F"))]

        # Quick Access cards
        tmp = Path(_TMP.name)
        shot_path = tmp / "shot.png"
        self.shot.save(str(shot_path))
        qa = QuickAccess(FakeApp())
        card = qa.add(Capture(shot_path, "image", dpr=2.0))
        card.show()
        APP.processEvents()
        self.card_idle = card.grab().toImage()
        card.enterEvent(None)
        APP.processEvents()
        self.card_hover = card.grab().toImage()
        self.card_edit_pos = QPointF(card.edit_btn.geometry().center())
        self.card_logical = QRectF(0, 0, card.width(), card.height())

        # Markup editor, one render per annotation step
        ed = Editor(self.shot, 2.0)
        ed.resize(1100, 720)
        ed.show()
        APP.processEvents()
        ed.canvas.fit()
        APP.processEvents()
        self.editor_logical = QRectF(0, 0, ed.width(), ed.height())

        def to_img(pt: QPointF) -> QPointF:      # logical desktop → screenshot pixels
            return QPointF((pt.x() - SEL.x()) * 2, (pt.y() - SEL.y()) * 2)

        def to_editor(px: QPointF) -> QPointF:   # screenshot pixels → editor window (logical)
            vp = ed.canvas.mapFromScene(px)
            return QPointF(ed.canvas.viewport().mapTo(ed, vp))

        self.ed_pos = to_editor
        style = {"color": QColor("#FF375F"), "fill": None, "width": 4, "dash": "solid", "shadow": False}
        cx = WIN.left() + 242
        cw = (WIN.right() - 32 - cx - 36) / 3
        kpi = QRectF(cx, WIN.top() + 150, cw, 120)
        stages = []
        # 1 rectangle around the revenue card
        r1, r2 = to_img(kpi.topLeft() - QPointF(10, 10)), to_img(kpi.bottomRight() + QPointF(10, 10))
        stages.append(("rect", r1, r2))
        # 2 arrow to the newest point of the revenue line
        peak = to_img(self.chart[-1])
        a1 = peak + QPointF(-150, 250)
        a2 = peak + QPointF(-16, 24)
        stages.append(("arrow", a1, a2))
        # 3 text under the arrow
        t_pos = a1 + QPointF(-385, -14)
        stages.append(("text", t_pos, t_pos))
        # 4 counters on the other two cards
        c1 = to_img(QPointF(kpi.left() + cw + 18 + cw - 26, kpi.top() + 26))
        c2 = to_img(QPointF(kpi.left() + 2 * (cw + 18) + cw - 26, kpi.top() + 26))
        stages.append(("counter", c1, c2))
        # 5 highlighter across the users delta
        h1 = to_img(QPointF(kpi.left() + cw + 18 + 18, kpi.top() + 97))
        h2 = to_img(QPointF(kpi.left() + cw + 18 + 160, kpi.top() + 97))
        stages.append(("highlighter", h1, h2))
        self.editor_steps = [ed.grab().toImage()]
        self.editor_moves = []
        for kind, s, e in stages:
            if kind in ("rect", "arrow"):
                it = M.ShapeItem(kind, s, style, 2.0)
                it.set_end(e)
                items = [it]
            elif kind == "text":
                it = M.TextItem(s, {**ed.text_style, "color": QColor("#FF375F"), "size": 26, "bold": True,
                                    "outline": True}, 2.0)
                it.setPlainText("Best week yet!")
                items = [it]
            elif kind == "counter":
                items = [M.CounterItem(s, 1, QColor("#FF375F"), 30, 2.0), M.CounterItem(e, 2, QColor("#FF375F"), 30, 2.0)]
            else:
                it = M.ShapeItem("highlighter", s, {**style, "color": QColor("#FFCC00")}, 2.0)
                for k in range(1, 21):
                    it.add_point(lerp_pt(s, e, k / 20))
                items = [it]
            for it in items:
                it.setZValue(ed.next_z())
                ed.scene.addItem(it)
                ed.undo.push(M.AddCmd(ed, it))
                it.setSelected(False)
            APP.processEvents()
            self.editor_steps.append(ed.grab().toImage())
            self.editor_moves.append((to_editor(s), to_editor(e)))
        self.done_pos = QPointF(ed.done_btn.mapTo(ed, ed.done_btn.rect().center()))
        annotated = ed.render()
        ed._done = True
        ed.close()
        ann_path = tmp / "annotated.png"
        annotated.save(str(ann_path))
        card2 = QuickAccess(FakeApp()).add(Capture(ann_path, "image", dpr=2.0))
        card2.show()
        APP.processEvents()
        self.card_annotated = card2.grab().toImage()

        # sharing: the same card on its way to Google Drive, and the Drive window
        from pyshot.net import Job
        from pyshot.optimize import prepared
        with prepared(ann_path, "same", Job()) as ready:
            self.saved = ready.saved                       # the real figure for this very screenshot
        self.card_cloud_pos = QPointF(card2.cloud_btn.geometry().center())
        card2.enterEvent(None)
        APP.processEvents()
        self.card_annotated_hover = card2.grab().toImage()
        self.card_optimizing, self.card_uploading = [], []
        for k in range(21):
            for text, frames in (("Optimizing…", self.card_optimizing), ("Uploading…", self.card_uploading)):
                card2.set_status(text, k / 20)
                frames.append(card2.grab().toImage())
        card2.set_status(f"Link copied · {self.saved}% smaller")
        self.card_copied = card2.grab().toImage()
        # the edit of a file that is already on Google Drive
        ed = Editor(annotated, 2.0)
        ed.resize(1100, 720)
        ed.show()
        APP.processEvents()
        ed.canvas.fit()
        APP.processEvents()
        self.redo_before = ed.grab().toImage()
        spot = to_img(QPointF(self.chart[0].x() + 70, self.chart[0].y() - 120))
        stamp = M.TextItem(spot, {**ed.text_style, "color": QColor("#1FA34A"), "size": 48, "bold": True, "outline": True},
                           2.0)
        stamp.setPlainText("Approved")
        stamp.setZValue(ed.next_z())
        ed.scene.addItem(stamp)
        ed.undo.push(M.AddCmd(ed, stamp))
        stamp.setSelected(False)
        APP.processEvents()
        self.redo_after = ed.grab().toImage()
        self.redo_pos = QPointF(ed.canvas.viewport().mapTo(ed, ed.canvas.mapFromScene(spot)))
        approved = ed.render()
        ed._done = True
        ed.close()
        self.drive_window(tmp, big, annotated, approved)

        # record panel + HUD
        panel = RecordPanel(int(REC.width()), int(REC.height()))
        panel.show()
        APP.processEvents()
        self.panel = panel.grab().toImage()
        gif_btn = next(b for b in panel.findChildren(QPushButton) if b.text() == "Record GIF")
        self.panel_gif_pos = QPointF(gif_btn.mapTo(panel, gif_btn.rect().center()))
        self.panel_logical = QRectF(0, 0, panel.width(), panel.height())
        hud = HUD()
        self.hud_steps = []
        for v in (0.15, 0.4, 0.65, 0.9):
            hud.progress("Creating GIF…", v)
            APP.processEvents()
            self.hud_steps.append(hud.grab().toImage())
        hud.message("Updated, same link")
        APP.processEvents()
        self.hud_updated = hud.grab().toImage()
        self.hud_logical = QRectF(0, 0, hud.width(), hud.height())

        self.link_icon = sf_image("link", 64, QColor("#3557E0"))
        self.features = [(sf_image(n, 120), a, b) for n, a, b in (
            ("scroll", "Scrolling capture", "Long pages in one image"),
            ("macwindow", "Window capture", "With a clean backdrop"),
            ("pin", "Pin to screen", "Keep a shot on top"),
            ("timer", "Self-timer", "Catch menus and hovers"),
            ("eye.slash", "Hide desktop icons", "A clean screen in one click"),
            ("arrow.down.right.and.arrow.up.left", "Smaller uploads", "Lossless for screenshots"))]


    def drive_window(self, tmp: Path, big: QImage, annotated: QImage, approved: QImage):
        """Photograph the real Google Drive window. A second process does it, to get the native macOS look."""
        lib = tmp / "library"
        lib.mkdir()
        annotated.save(str(lib / "0.png"))
        approved.save(str(lib / "approved.png"))
        crops = (WIN, QRectF(self.plot.left() - 24, self.plot.top() - 64, self.plot.width() + 48, 340),
                 QRectF(self.plot.right() + 42, self.plot.top() - 64, 300, 340), REC,
                 QRectF(WIN.left() + 242, WIN.top() + 60, 846, 230))
        for i, r in enumerate(crops, 1):
            big.copy(QRect(int(r.x() * 2), int(r.y() * 2), int(r.width() * 2), int(r.height() * 2))).save(
                str(lib / f"{i}.png"))
        env = {**os.environ, "QT_QPA_PLATFORM": "cocoa", "QT_SCALE_FACTOR": "1"}
        subprocess.run([sys.executable, __file__, "--drive-window", str(lib)], env=env, check=True)
        self.lib = {n: QImage(str(lib / f"window-{n}.png")) for n in ("open", "picked", "edited", "second", "off")}
        self.menus = [QImage(str(lib / f"menu{k}.png")) for k in (0, 1)]
        spots = [float(x) for x in (lib / "spots.txt").read_text().split()]
        self.lib_logical = QRectF(0, 0, *spots[:2])
        self.lib_tile, self.lib_edit, self.lib_tile2, self.menu_off = (QPointF(*spots[k:k + 2]) for k in (2, 4, 6, 8))
        self.menu_logical = QRectF(0, 0, *spots[10:12])


def photograph_drive_window(lib: Path):
    from PySide6.QtCore import QTimer
    from pyshot import gdrive
    from pyshot.drive_ui import DriveLibrary

    now = datetime.now().astimezone().replace(hour=9, minute=41)
    names = (("Weekly report.webp", 0, 212), ("Analytics overview.png", 0, 684), ("Revenue trend.webp", 1, 96),
             ("Signups.png", 1, 118), ("Onboarding demo.mp4", 3, 1310), ("Key numbers.webp", 4, 74))
    files = [gdrive.DriveFile(str(i), n, "video/mp4" if n.endswith("mp4") else "image/webp", f"https://drive/{i}",
                              kb * 1000, now - timedelta(days=d, minutes=7 * i), str(d), "", True)
             for i, (n, d, kb) in enumerate(names)]

    class SampleDrive:                       # stands in for Google: same calls, sample files
        client_id = "sample"

        def list(self, _page):
            return files, ""

        def thumbnail(self, f):
            return (lib / f"{f.id}.png").read_bytes()

        def set_public(self, _fid, _on):
            pass

    APP.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    config.settings().set("gdrive/email", "you@example.com")
    account = gdrive._account = gdrive.DriveAccount(store=None)
    account.drive = SampleDrive()
    win = DriveLibrary()
    win.setAttribute(Qt.WA_DontShowOnScreen)
    win.resize(900, 560)
    win.show()

    def wait(ready):
        end = time.monotonic() + 20
        while not ready():
            if time.monotonic() > end:
                raise SystemExit("the Drive window did not load")
            APP.processEvents()
            time.sleep(0.01)

    def shoot(name):
        APP.processEvents()
        win.grab().save(str(lib / f"window-{name}.png"))
    keep_alive = QTimer(interval=20, timeout=lambda: None)
    keep_alive.start()
    wait(lambda: win.grid.count() == len(files) and len(win._thumbs) == len(files))
    shoot("open")
    first, second = win._items["0"], win._items["3"]
    first.setSelected(True)
    shoot("picked")

    def spot(item):
        c = win.grid.visualItemRect(item).center()
        return win.grid.viewport().mapTo(win, c)
    e = win.edit_btn.mapTo(win, win.edit_btn.rect().center())
    pts = [win.width(), win.height(), spot(first).x(), spot(first).y(), e.x(), e.y(), spot(second).x(), spot(second).y()]
    win.file_replaced(files[0], QImage(str(lib / "approved.png")))
    shoot("edited")
    first.setSelected(False)
    second.setSelected(True)
    shoot("second")
    menu = win.file_menu()
    menu.ensurePolished()
    menu.adjustSize()
    off = next(a for a in menu.actions() if a.text() == "Turn Link Off")
    menu.grab().save(str(lib / "menu0.png"))
    menu.setActiveAction(off)
    menu.grab().save(str(lib / "menu1.png"))
    c = menu.actionGeometry(off).center()
    pts += [c.x(), c.y(), menu.width(), menu.height()]
    (lib / "spots.txt").write_text(" ".join(map(str, pts)))
    win.set_link(False)
    wait(lambda: "Link off" in second.text())
    shoot("off")


# ---------------------------------------------------------------- scenes

CARD_SCALE = 1.35
ED_SCALE = 1.1
LIB_SCALE = 1.36


class Film:
    def __init__(self, a: Assets):
        self.a = a
        cl = a.card_logical
        self.card_rect = QRectF(28, H - 28 - cl.height() * CARD_SCALE, cl.width() * CARD_SCALE,
                                cl.height() * CARD_SCALE)
        el = a.editor_logical
        self.ed_rect = QRectF(W / 2 - el.width() * ED_SCALE / 2, 500 - el.height() * ED_SCALE / 2,
                              el.width() * ED_SCALE, el.height() * ED_SCALE)
        ll = a.lib_logical
        self.lib_rect = QRectF(W / 2 - ll.width() * LIB_SCALE / 2, 505 - (ll.height() * LIB_SCALE + 44) / 2,
                               ll.width() * LIB_SCALE, ll.height() * LIB_SCALE + 44)
        pl = a.panel_logical
        self.panel_rect = QRectF(REC.center().x() - pl.width() * 1.15 / 2, REC.bottom() + 26, pl.width() * 1.15,
                                 pl.height() * 1.15)
        self.stage_t = [10.25, 10.95, 11.65, 12.35, 13.05]
        self.build_pointer()

    # ------------------------------------------------ pointer track
    def ed_pt(self, editor_pt: QPointF) -> QPointF:
        return QPointF(self.ed_rect.left() + editor_pt.x() * ED_SCALE, self.ed_rect.top() + editor_pt.y() * ED_SCALE)

    def build_pointer(self):
        a = self.a
        card_edit = QPointF(self.card_rect.left() + a.card_edit_pos.x() * CARD_SCALE,
                            self.card_rect.top() + a.card_edit_pos.y() * CARD_SCALE)
        keys = [(4.6, QPointF(1180, 640)), (5.1, QPointF(1180, 640)), (5.6, SEL.topLeft()), (5.75, SEL.topLeft()),
                (6.9, SEL.bottomRight()), (7.4, SEL.bottomRight()), (8.2, self.card_rect.center()),
                (8.55, self.card_rect.center()), (8.9, card_edit), (9.35, card_edit)]
        for (s, e), st in zip(a.editor_moves, self.stage_t):
            keys += [(st - 0.55, self.ed_pt(s)), (st - 0.1, self.ed_pt(e)), (st + 0.05, self.ed_pt(e))]
        keys += [(14.0, self.ed_pt(a.done_pos)), (14.55, self.ed_pt(a.done_pos)), (15.2, QPointF(1240, 700)),
                 (16.6, QPointF(1240, 700))]
        gif = QPointF(self.panel_rect.left() + a.panel_gif_pos.x() * 1.15,
                      self.panel_rect.top() + a.panel_gif_pos.y() * 1.15)
        keys += [(17.15, gif), (17.5, gif), (18.4, QPointF(820, 460)), (18.75, QPointF(860, 430)),
                 (19.2, QPointF(1080, 560)), (19.35, QPointF(1080, 560))]
        self.rec_click = [(18.75, QPointF(860, 430)), (19.35, QPointF(1080, 560))]
        keys += [(19.9, QPointF(0, 0)), (20.2, QPointF(0, 0))]       # replaced by the menu-bar pill position
        self.keys = keys
        self.clicks = [(8.92, card_edit), (14.55, self.ed_pt(a.done_pos)), (17.27, gif)] + \
                      [(st + 0.0, self.ed_pt(e)) for (_, e), st in zip(a.editor_moves, self.stage_t)]

    def pointer(self, t, rec_pill: QRectF | None):
        keys = list(self.keys)
        if rec_pill is not None:
            keys[-2] = (keys[-2][0], rec_pill.center())
            keys[-1] = (keys[-1][0], rec_pill.center())
        if t <= keys[0][0]:
            return keys[0][1]
        for (t0, p0), (t1, p1) in zip(keys, keys[1:]):
            if t0 <= t <= t1:
                return lerp_pt(p0, p1, ease_io(prog(t, t0, t1)))
        return keys[-1][1]

    # ------------------------------------------------ scene 1 / 7: logo on paper
    def logo_scene(self, p, t, outro=False):
        p.fillRect(QRectF(0, 0, W, H), PAPER)
        if outro:
            lt = t - 29.25
            sc = 0.56
            self.a.logo.draw(p, QPointF(W / 2, 445), sc, lt * 1.25)
            line_a = ease_out(prog(lt, 1.9, 2.5))
            self.tagline(p, "Screenshots for macOS, made with Python.", 875, line_a)
            small_a = ease_out(prog(lt, 2.3, 2.9))
            self.tagline(p, "Free and open source  ·  github.com/pypy-studio-universe/PyShot", 930, small_a, 26, GRAY,
                         "Medium")
        else:
            sc = lerp(0.54, 0.58, ease_out(prog(t, 0, 4.2)))
            self.a.logo.draw(p, QPointF(W / 2, 440), sc, t)
            self.tagline(p, "Capture  ·  Mark up  ·  Share", 900, ease_out(prog(t, 2.6, 3.2)))

    def tagline(self, p, text, y, a, px=34, color=None, style="Medium"):
        if a <= 0:
            return
        p.save()
        p.setOpacity(a)
        p.setPen(color or QColor("#3A3A3C"))
        p.setFont(font(px, style))
        p.drawText(QRectF(0, y - 30 + (1 - a) * 16, W, 60), Qt.AlignCenter, text)
        p.restore()

    # ------------------------------------------------ scenes 2–4: the desktop
    def desktop_scene(self, p, t, stage_only=False, captions=True, cards=True):
        """`stage_only`: just the desktop and its card, without pointer and captions."""
        a = self.a
        in_editor = 9.2 <= t < 15.4
        ed_open = ease_io(prog(t, 9.25, 9.85))
        ed_close = ease_io(prog(t, 14.85, 15.4))
        p.drawImage(0, 0, a.desktop)
        if in_editor:
            bg = ed_open * (1 - ed_close)
            draw_image(p, a.blurred, QRectF(0, 0, W, H), bg)
            p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(70 * bg)))
        recording = 18.3 <= t < 20.05
        rec_secs = (t - 18.3) * 1.0 if recording else None
        _, rec_pill = menubar(p, a.mark, rec_secs, a.menu_icons)
        # ---- capture
        if 5.0 <= t < 7.05:
            dim = 0.38 * ease_out(prog(t, 5.0, 5.3))
            drag = ease_io(prog(t, 5.75, 6.9))
            if t >= 5.75:
                sel = QRectF(SEL.topLeft(), lerp_pt(SEL.topLeft(), SEL.bottomRight(), drag)).normalized()
                outside = QPainterPath()
                outside.addRect(QRectF(0, 0, W, H))
                hole = QPainterPath()
                hole.addRect(sel)
                p.fillPath(outside.subtracted(hole), QColor(0, 0, 0, int(255 * dim)))
                p.setPen(QPen(QColor("white"), 1.5))
                p.setBrush(Qt.NoBrush)
                p.drawRect(sel)
                label = f"{int(sel.width())} × {int(sel.height())}"
                f = font(18)
                pr = QRectF(sel.right() - text_w(f, label) - 24, sel.bottom() + 12, text_w(f, label) + 24, 32)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(17, 17, 17, 220))
                p.drawRoundedRect(pr, 9, 9)
                p.setPen(QColor("white"))
                p.setFont(f)
                p.drawText(pr, Qt.AlignCenter, label)
            else:
                p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(255 * dim)))
        flash = 1 - prog(t, 7.0, 7.4)
        if 7.0 <= t < 7.4:
            p.fillRect(QRectF(0, 0, W, H), QColor(255, 255, 255, int(200 * flash)))
        # ---- recording region
        if 16.3 <= t < 20.4:
            fade = ease_out(prog(t, 16.3, 16.6)) * (1 - prog(t, 20.05, 20.4))
            outside = QPainterPath()
            outside.addRect(QRectF(0, 0, W, H))
            hole = QPainterPath()
            hole.addRect(REC)
            p.fillPath(outside.subtracted(hole), QColor(0, 0, 0, int(90 * fade)))
            p.save()
            p.setOpacity(fade)
            if recording:
                p.setPen(QPen(RED, 3))
                p.drawRect(REC.adjusted(-2, -2, 2, 2))
            else:
                p.setPen(QPen(QColor("white"), 3))
                p.drawRect(REC.adjusted(-2, -2, 2, 2))
                pen = QPen(INK, 3, Qt.CustomDashLine)
                pen.setDashPattern([4, 4])
                p.setPen(pen)
                p.drawRect(REC.adjusted(-2, -2, 2, 2))
            p.restore()
            pa = ease_out(prog(t, 16.45, 16.8)) * (1 - prog(t, 17.32, 17.5))
            if pa > 0:
                r = self.panel_rect.translated(0, (1 - pa) * 24)
                shadow(p, r, 14, pa)
                draw_image(p, a.panel, r, pa)
            for k, n in enumerate("321"):
                x = prog(t, 17.5 + k * 0.27, 17.5 + (k + 1) * 0.27)
                if 0 < x < 1:
                    p.save()
                    p.setOpacity(1 - x ** 3)
                    p.translate(REC.center())
                    s = lerp(0.7, 1.15, ease_out(x))
                    p.scale(s, s)
                    p.setPen(Qt.NoPen)
                    p.setBrush(QColor(17, 17, 17, 200))
                    p.drawEllipse(QPointF(0, 0), 92, 92)
                    p.setPen(QColor("white"))
                    p.setFont(font(96))
                    p.drawText(QRectF(-100, -100, 200, 200), Qt.AlignCenter, n)
                    p.restore()
            for ct, pos in self.rec_click:
                x = prog(t, ct, ct + 0.45)
                if 0 < x < 1:
                    p.save()
                    p.setPen(Qt.NoPen)
                    c = QColor(YELLOW)
                    c.setAlpha(int(150 * (1 - x)))
                    p.setBrush(c)
                    rr = 14 + 26 * ease_out(x)
                    p.drawEllipse(pos, rr, rr)
                    p.restore()
        # HUD while the GIF is written
        if 20.1 <= t < 20.75:
            i = min(3, int(prog(t, 20.1, 20.65) * 4))
            hr = QRectF(W / 2 - a.hud_logical.width() * 1.2 / 2, H / 2 - a.hud_logical.height() * 1.2 / 2,
                        a.hud_logical.width() * 1.2, a.hud_logical.height() * 1.2)
            draw_image(p, a.hud_steps[i], hr, ease_out(prog(t, 20.1, 20.2)) * (1 - prog(t, 20.65, 20.75)))
        # ---- Quick Access cards (left side)
        if cards:
            self.cards(p, t)
        # ---- editor
        if in_editor:
            if t < 14.85:
                r = lerp_rect(self.card_rect, self.ed_rect, ed_open)
            else:
                r = lerp_rect(self.ed_rect, self.card_rect, ed_close)
            op = clamp(ed_open * 3) * (1 - clamp((ed_close - 0.65) / 0.35))
            shadow(p, r, 26 * r.width() / self.ed_rect.width(), op * 1.6, 20)
            step = 0
            for i, st in enumerate(self.stage_t):
                if t >= st - 0.35:
                    step = i + 1
            base = a.editor_steps[max(0, step - 1)] if step else a.editor_steps[0]
            draw_image(p, base, r, op)
            if step:
                st = self.stage_t[step - 1]
                draw_image(p, a.editor_steps[step], r, op * ease_out(prog(t, st - 0.35, st)))
            if 14.45 <= t < 14.85:
                x = prog(t, 14.45, 14.75)
                c = self.ed_pt(a.done_pos)
                p.save()
                p.setPen(QPen(QColor(10, 132, 255, int(220 * (1 - x))), 3))
                p.setBrush(Qt.NoBrush)
                p.drawRoundedRect(QRectF(c.x() - 48 - 8 * x, c.y() - 20 - 6 * x, 96 + 16 * x, 40 + 12 * x), 12, 12)
                p.restore()
        if stage_only:
            return
        # ---- captions
        if captions:
            caption(p, t, 4.85, 7.45, "Capture any area", "⌃⇧4")
            caption(p, t, 7.7, 9.4, "Quick Access keeps every shot at hand")
            caption(p, t, 10.0, 14.8, "Mark it up with the tools you know")
            caption(p, t, 15.35, SHARE_AT, "Done. Now share it.")
            caption(p, t, 16.55, 20.9, "Record your screen as video or GIF", "⌃⇧6")
        # ---- pointer
        vis = prog(t, 4.6, 4.9) * (1 - prog(t, 20.85, 21.0))
        if vis > 0:
            pos = self.pointer(t, rec_pill)
            press = 0.0
            for ct, cpos in self.clicks + ([(20.2, rec_pill.center())] if rec_pill is not None else []):
                click_ring(p, cpos, prog(t, ct, ct + 0.4))
                press = max(press, 1 - abs(t - ct) / 0.12) if abs(t - ct) < 0.12 else press
            kind = "cross" if 5.0 <= t < 7.05 else "arrow"
            p.save()
            p.setOpacity(vis)
            cursor(p, pos, kind, press)
            p.restore()

    # ------------------------------------------------ the sharing chapter
    def share_scene(self, p, s, captions=True):
        """`s` seconds into the chapter. The desktop stands still; everything new is drawn on top."""
        a, r0 = self.a, self.card_rect
        self.desktop_scene(p, SHARE_AT, stage_only=True)
        cloud = QPointF(r0.left() + a.card_cloud_pos.x() * CARD_SCALE, r0.top() + a.card_cloud_pos.y() * CARD_SCALE)
        # ---- the card: hover, optimize, upload, done
        if s < 1.05:
            draw_image(p, a.card_annotated_hover, r0, ease_out(prog(s, 0.55, 0.7)))
        elif s < 1.6:
            draw_image(p, a.card_optimizing[int(20 * prog(s, 1.05, 1.55))], r0)
        elif s < 2.9:
            draw_image(p, a.card_uploading[int(20 * ease_io(prog(s, 1.65, 2.8)))], r0)
        elif s < 4.6:
            draw_image(p, a.card_copied, r0, 1 - prog(s, 4.3, 4.6))
        # ---- the link arrives next to the card
        la = ease_back(prog(s, 3.0, 3.45), 1.1) * (1 - ease_io(prog(s, 4.25, 4.55)))
        if la > 0:
            r = QRectF(r0.right() + 34 - (1 - la) * 40, r0.top() - 20, 560, 96)
            p.save()
            p.setOpacity(clamp(la))
            shadow(p, r, 24, 1.1, 10)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("white"))
            p.drawRoundedRect(r, 24, 24)
            p.setBrush(QColor("#E3E8FF"))
            p.drawEllipse(QPointF(r.left() + 52, r.center().y()), 28, 28)
            draw_image(p, a.link_icon, QRectF(r.left() + 36, r.center().y() - 16, 32, 32))
            p.setPen(INK)
            p.setFont(font(26))
            p.drawText(QPointF(r.left() + 98, r.top() + 46), "drive.google.com/file/d/1aB…")
            p.setPen(GRAY)
            p.setFont(font(20, "Medium"))
            p.drawText(QPointF(r.left() + 98, r.top() + 76), "Anyone with the link can view")
            p.restore()
        # ---- the Google Drive window
        tile, edit, tile2 = (QPointF(self.lib_rect.left() + q.x() * LIB_SCALE, self.lib_rect.top() + 44 + q.y() * LIB_SCALE)
                             for q in (a.lib_tile, a.lib_edit, a.lib_tile2))
        off = tile2 + QPointF(3 + min(60, a.menu_off.x()) * LIB_SCALE, 3 + a.menu_off.y() * LIB_SCALE)
        stamp, done = self.ed_pt(a.redo_pos), self.ed_pt(a.done_pos)
        up, down = ease_io(prog(s, 4.5, 5.05)), ease_io(prog(s, 13.3, 13.8))
        shown = up * (1 - down)
        if shown > 0:
            draw_image(p, a.blurred, QRectF(0, 0, W, H), shown)
            p.fillRect(QRectF(0, 0, W, H), QColor(0, 0, 0, int(70 * shown)))
            r = self.lib_rect
            m = 0.94 + 0.06 * shown
            frame = QRectF(r.center().x() - r.width() * m / 2, r.center().y() - r.height() * m / 2 + (1 - shown) * 30,
                           r.width() * m, r.height() * m)
            shadow(p, frame, 20, shown * 1.6, 20)
            p.save()
            p.setOpacity(clamp(shown * 1.4))
            body = QPainterPath()
            body.addRoundedRect(frame, 20, 20)
            p.setClipPath(body)
            bar = 44 * m
            p.fillRect(frame, QColor("#2B2B2D"))
            p.setPen(Qt.NoPen)
            for i, col in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
                p.setBrush(QColor(col))
                p.drawEllipse(QPointF(frame.left() + 26 + 24 * i, frame.top() + bar / 2), 7.5, 7.5)
            p.setPen(QColor("#DADADF"))
            p.setFont(font(18))
            p.drawText(QRectF(frame.left(), frame.top(), frame.width(), bar), Qt.AlignCenter, "PyShot — Google Drive")
            inside = frame.adjusted(0, bar, 0, 0)
            before = now = None
            for start, name in ((0, "open"), (6.0, "picked"), (9.3, "edited"), (11.2, "second"), (12.05, "off")):
                if s >= start:
                    before, now, x = now, name, ease_out(prog(s, start, start + 0.2))
            if x < 1 and before:
                draw_image(p, a.lib[before], inside)
            draw_image(p, a.lib[now], inside, x if before else 1)
            p.setClipping(False)
            p.setPen(QPen(QColor(255, 255, 255, 40), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(frame, 20, 20)
            p.restore()
            # the right-click menu
            ma = ease_out(prog(s, 11.25, 11.35)) * (1 - prog(s, 12.05, 12.2))
            if ma > 0:
                mr = QRectF(tile2.x() + 3, tile2.y() + 3, a.menu_logical.width() * LIB_SCALE,
                            a.menu_logical.height() * LIB_SCALE)
                shadow(p, mr, 12, ma)
                draw_image(p, a.menus[s >= 11.7], mr, ma)
            # the Markup editor grows out of the picture and shrinks back into it
            eo, ec = ease_io(prog(s, 7.15, 7.65)), ease_io(prog(s, 9.2, 9.7))
            if 0 < eo and ec < 1:
                small = QRectF(tile.x() - 95, tile.y() - 60, 190, 120)
                er = lerp_rect(small, self.ed_rect, eo * (1 - ec))
                op = clamp(eo * 3) * (1 - clamp((ec - 0.65) / 0.35))
                shadow(p, er, 26 * er.width() / self.ed_rect.width(), op * 1.6, 20)
                typed = ease_out(prog(s, 8.25, 8.45))
                draw_image(p, a.redo_before if typed < 1 else a.redo_after, er, op)
                if 0 < typed < 1:
                    draw_image(p, a.redo_after, er, op * typed)
            ha = ease_out(prog(s, 9.7, 9.9)) * (1 - prog(s, 10.75, 11.0))
            hr = QRectF(W / 2 - a.hud_logical.width() * 0.7, r.center().y() - a.hud_logical.height() * 0.7,
                        a.hud_logical.width() * 1.4, a.hud_logical.height() * 1.4)
            draw_image(p, a.hud_updated, hr, ha)
        # ---- captions
        if captions:
            caption(p, s, 0.1, 2.75, "Share it with your own Google Drive")
            caption(p, s, 2.95, 4.5, "The link is on your clipboard")
            caption(p, s, 4.95, 6.6, "Everything you shared, in one place")
            caption(p, s, 6.75, 10.95, "Edit it, and the link stays the same")
            caption(p, s, 11.1, 13.4, "Turn a link off or delete it any time")
        # ---- pointer
        keys = [(0.0, QPointF(1240, 700)), (0.75, cloud), (4.6, cloud), (5.85, tile), (6.25, tile), (6.9, edit),
                (7.3, edit), (8.05, stamp), (8.45, stamp), (9.0, done), (9.35, done), (10.9, tile2), (11.4, tile2),
                (11.8, off), (12.4, off), (13.8, QPointF(1240, 700))]
        pos = keys[-1][1]
        for (t0, p0), (t1, p1) in zip(keys, keys[1:]):
            if t0 <= s <= t1:
                pos = lerp_pt(p0, p1, ease_io(prog(s, t0, t1)))
                break
        press = 0.0
        for ct, c in ((1.0, cloud), (5.98, tile), (7.05, edit), (8.2, stamp), (9.15, done), (11.2, tile2), (12.0, off)):
            click_ring(p, c, prog(s, ct, ct + 0.4), INK if ct in (1.0, 8.2) else QColor("white"))
            press = max(press, 1 - abs(s - ct) / 0.12) if abs(s - ct) < 0.12 else press
        cursor(p, pos, "arrow", press)

    def cards(self, p, t):
        a = self.a
        r0 = self.card_rect
        # card 1: the fresh capture
        if 7.2 <= t < 9.6:
            x = ease_back(prog(t, 7.25, 7.75), 1.2)
            r = r0.translated(-(r0.right() + 40) * (1 - x), 0)
            op = 1 - prog(t, 9.25, 9.45)
            shadow(p, r, 18, op)
            hover = ease_out(prog(t, 8.3, 8.45))
            draw_image(p, a.card_idle, r, op * (1 - hover))
            draw_image(p, a.card_hover, r, op * hover)
        # card 2: after Done, then it slides away
        if 15.2 <= t < 16.9:
            op = ease_out(prog(t, 15.2, 15.4))
            x = ease_io(prog(t, 16.4, 16.85))
            r = r0.translated(-(r0.right() + 40) * x, 0)
            shadow(p, r, 18, op)
            draw_image(p, a.card_annotated, r, op)
        # card 3: the GIF
        if 20.6 <= t:
            x = ease_back(prog(t, 20.65, 21.1), 1.2)
            r = r0.translated(-(r0.right() + 40) * (1 - x), 0)
            shadow(p, r, 18)
            draw_image(p, a.card_idle, r)
            badge = QRectF(r.left() + 24, r.top() + 22, 62, 30)
            p.save()
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(17, 17, 17, 220))
            p.drawRoundedRect(badge, 8, 8)
            p.setPen(QColor("white"))
            p.setFont(font(17))
            p.drawText(badge, Qt.AlignCenter, "GIF")
            p.restore()

    # ------------------------------------------------ scene 5: features
    def features_scene(self, p, t):
        p.fillRect(QRectF(0, 0, W, H), PAPER)
        ta = ease_out(prog(t, 21.3, 21.8))
        p.save()
        p.setOpacity(ta)
        p.setPen(INK)
        p.setFont(font(58))
        p.drawText(QRectF(0, 225 + (1 - ta) * 20, W, 90), Qt.AlignCenter, "And everything else you need")
        p.restore()
        tw, th, gap = 420, 230, 36
        x0 = W / 2 - (3 * tw + 2 * gap) / 2
        for i, (icon, title, sub) in enumerate(self.a.features):
            a = ease_out(prog(t, 21.55 + 0.13 * i, 22.05 + 0.13 * i))
            if a <= 0:
                continue
            r = QRectF(x0 + (i % 3) * (tw + gap), 375 + (i // 3) * (th + gap) + (1 - a) * 30, tw, th)
            p.save()
            p.setOpacity(a)
            p.setPen(QPen(INK, 2.4))
            p.setBrush(QColor("white"))
            p.drawRoundedRect(r, 30, 30)
            p.setPen(QPen(QColor(17, 17, 17, 40), 1.2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(r.adjusted(9, 9, -9, -9), 22, 22)
            draw_image(p, icon, QRectF(r.left() + 40, r.top() + 38, 64, 64))
            p.setPen(INK)
            p.setFont(font(32))
            p.drawText(QPointF(r.left() + 40, r.top() + 154), title)
            p.setPen(GRAY)
            p.setFont(font(22, "Medium"))
            p.drawText(QPointF(r.left() + 40, r.top() + 192), sub)
            p.restore()

    # ------------------------------------------------ scene 6: shortcuts
    def keycap(self, p, r: QRectF, label, down=0.0, px=88):
        depth = 12
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(INK)
        p.drawRoundedRect(r.translated(0, depth), 30, 30)
        top = r.translated(0, depth * down)
        p.setPen(QPen(INK, 3.2))
        p.setBrush(QColor("white"))
        p.drawRoundedRect(top, 30, 30)
        p.setPen(QPen(QColor(17, 17, 17, 50), 1.4))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(top.adjusted(12, 12, -12, -12), 20, 20)
        p.setPen(INK)
        p.setFont(font(px))
        p.drawText(top, Qt.AlignCenter, label)
        p.restore()

    def shortcuts_scene(self, p, t):
        p.fillRect(QRectF(0, 0, W, H), PAPER)
        ta = ease_out(prog(t, 25.5, 26.0))
        p.save()
        p.setOpacity(ta)
        p.setPen(INK)
        p.setFont(font(58))
        p.drawText(QRectF(0, 150 + (1 - ta) * 20, W, 90), Qt.AlignCenter, "Always one shortcut away")
        p.restore()
        size, gap = 190, 34
        x0 = W / 2 - (3 * size + 2 * gap) / 2
        for i, k in enumerate(("⌃", "⇧", "4")):
            a = ease_out(prog(t, 25.6 + 0.08 * i, 26.0 + 0.08 * i))
            press_t = 26.25 + 0.16 * i
            down = ease_out(prog(t, press_t, press_t + 0.08)) * (1 - ease_out(prog(t, 27.0, 27.15)))
            p.save()
            p.setOpacity(a)
            self.keycap(p, QRectF(x0 + i * (size + gap), 320, size, size), k, down)
            p.restore()
        la = ease_out(prog(t, 26.75, 27.2))
        self.tagline(p, "Capture any area", 620, la, 44, INK, "Demi Bold")
        rows = (("⌃⇧3", "Full screen"), ("⌃⇧5", "Window"), ("⌃⇧6", "Record"), ("⌃⇧7", "Scrolling"))
        f_k, f_l = font(26), font(26, "Medium")
        widths = [text_w(f_k, k) + 30 + 14 + text_w(f_l, lab) for k, lab in rows]
        total = sum(widths) + 56 * (len(rows) - 1)
        x = W / 2 - total / 2
        for i, ((k, lab), w) in enumerate(zip(rows, widths)):
            a = ease_out(prog(t, 27.3 + 0.14 * i, 27.75 + 0.14 * i))
            p.save()
            p.setOpacity(a)
            kr = QRectF(x, 740 + (1 - a) * 14, text_w(f_k, k) + 30, 46)
            p.setPen(QPen(INK, 2))
            p.setBrush(QColor("white"))
            p.drawRoundedRect(kr, 11, 11)
            p.setPen(INK)
            p.setFont(f_k)
            p.drawText(kr, Qt.AlignCenter, k)
            p.setPen(QColor("#3A3A3C"))
            p.setFont(f_l)
            p.drawText(QRectF(kr.right() + 14, kr.top(), 300, kr.height()), Qt.AlignVCenter, lab)
            p.restore()
            x += w + 56
        self.tagline(p, "PyShot lives in your menu bar.", 880, ease_out(prog(t, 28.0, 28.5)), 30, GRAY)

    # ------------------------------------------------ the timeline
    def frame(self, t) -> QImage:
        """`t` is a time of the finished film; the older scenes keep their own clock."""
        if SHARE_AT <= t < SHARE_AT + SHARE_LEN:
            img = QImage(W, H, QImage.Format_RGB32)
            p = QPainter(img)
            p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
            self.share_scene(p, t - SHARE_AT)
            p.end()
            return img
        return self.story(t if t < SHARE_AT else t - SHARE_LEN)

    def story(self, t) -> QImage:
        img = QImage(W, H, QImage.Format_RGB32)
        p = QPainter(img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
        if t < 4.25:
            self.logo_scene(p, t)
        elif t < 21.0:
            self.desktop_scene(p, t)
            if t < 4.75:
                self.blend(p, lambda q: self.logo_scene(q, t), 1 - ease_io(prog(t, 4.25, 4.75)))
        elif t < 25.45:
            self.features_scene(p, t)
            if t < 21.6:   # paper grows out of the last card
                x = ease_io(prog(t, 21.0, 21.6))
                under = QImage(W, H, QImage.Format_RGB32)
                q = QPainter(under)
                q.setRenderHints(p.renderHints())
                self.desktop_scene(q, t)
                q.end()
                clip = QPainterPath()
                clip.addRect(QRectF(0, 0, W, H))
                hole = QPainterPath()
                c = self.card_rect.center()
                hole.addEllipse(c, 2300 * x, 2300 * x)
                p.save()
                p.setClipPath(clip.subtracted(hole))
                p.drawImage(0, 0, under)
                p.restore()
        elif t < 29.25:
            self.shortcuts_scene(p, t)
            if t < 25.85:
                self.blend(p, lambda q: self.features_scene(q, t), 1 - ease_io(prog(t, 25.45, 25.85)))
        else:
            self.logo_scene(p, t, outro=True)
            if t < 29.65:
                self.blend(p, lambda q: self.shortcuts_scene(q, t), 1 - ease_io(prog(t, 29.25, 29.65)))
            fade = prog(t, 32.3, 33.0)
            if fade > 0:
                p.fillRect(QRectF(0, 0, W, H), QColor(PAPER.red(), PAPER.green(), PAPER.blue(), int(255 * fade)))
        p.end()
        return img

    def blend(self, p, draw, alpha):
        if alpha <= 0:
            return
        img = QImage(W, H, QImage.Format_RGB32)
        q = QPainter(img)
        q.setRenderHints(p.renderHints())
        draw(q)
        q.end()
        p.save()
        p.setOpacity(alpha)
        p.drawImage(0, 0, img)
        p.restore()


# ---------------------------------------------------------------- sound

SR = 48000


def note_hz(midi):
    return 440.0 * 2 ** ((midi - 69) / 12)


class Sound:
    """A soft pad with small interface sounds on top, all synthesized."""

    def __init__(self, dur: float):
        self.dur, self.n = dur, int(dur * SR)
        self.t = np.arange(self.n) / SR
        self.out = np.zeros(self.n)
        self.rng = np.random.default_rng(7)

    def pad(self, chords):
        """[(start, midi notes)]: long chords that cross-fade into each other."""
        t = self.t
        for i, (start, notes) in enumerate(chords):
            end = chords[i + 1][0] if i + 1 < len(chords) else self.dur
            env = np.clip((t - start + 0.6) / 1.2, 0, 1) * np.clip((end + 0.6 - t) / 1.2, 0, 1)
            env = np.sin(env * np.pi / 2) ** 2
            for m in notes:
                f = note_hz(m)
                for det in (-0.0025, 0.0025):
                    self.out += env * 0.017 * np.sin(2 * np.pi * f * (1 + det) * t + self.rng.uniform(0, 6))
                self.out += env * 0.006 * np.sin(2 * np.pi * 2 * f * t)
        self.out *= 1 + 0.08 * np.sin(2 * np.pi * 0.18 * t)

    def place(self, start, sig):
        i = int(start * SR)
        j = min(self.n, i + len(sig))
        self.out[i:j] += sig[: j - i]

    def chime(self, start, f, amp=0.13, tau=0.9):
        tt = np.arange(int(2.5 * SR)) / SR
        s = (np.sin(2 * np.pi * f * tt) + 0.28 * np.sin(2 * np.pi * 2 * f * tt)
             + 0.1 * np.sin(2 * np.pi * 3.01 * f * tt))
        self.place(start, amp * s * np.exp(-tt / tau) * np.clip(tt / 0.004, 0, 1))

    def pop(self, start, amp=0.10):
        tt = np.arange(int(0.12 * SR)) / SR
        f = 820 * np.exp(-tt * 9)
        self.place(start, amp * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.035))

    def tick(self, start, amp=0.06, f=2100):
        tt = np.arange(int(0.05 * SR)) / SR
        self.place(start, amp * np.sin(2 * np.pi * f * tt) * np.exp(-tt / 0.008))

    def shutter(self, start):
        for k, d in enumerate((0.0, 0.07)):
            tt = np.arange(int(0.06 * SR)) / SR
            noise = np.convolve(self.rng.standard_normal(len(tt)), np.ones(6) / 6, mode="same")
            self.place(start + d, (0.32 - 0.1 * k) * noise * np.exp(-tt / 0.006))
            self.place(start + d, 0.18 * np.sin(2 * np.pi * 140 * tt) * np.exp(-tt / 0.025))

    def key(self, start, amp=1.0):
        tt = np.arange(int(0.04 * SR)) / SR
        noise = np.convolve(self.rng.standard_normal(len(tt)), np.ones(4) / 4, mode="same")
        self.place(start, amp * (0.16 * noise * np.exp(-tt / 0.004)
                                 + 0.05 * np.sin(2 * np.pi * 3200 * tt) * np.exp(-tt / 0.01)))

    def whoosh(self, start, dur=0.6, amp=0.05):
        m = int(dur * SR)
        spec = np.fft.rfft(self.rng.standard_normal(m))
        spec *= np.exp(-((np.fft.rfftfreq(m, 1 / SR) - 900) / 700) ** 2)
        s = np.fft.irfft(spec, m)
        s /= np.abs(s).max() + 1e-9
        self.place(start, amp * s * np.sin(np.linspace(0, np.pi, m)) ** 2)

    def save(self, path: Path):
        out = self.out * np.clip(self.t / 0.6, 0, 1) * np.clip((self.dur - self.t) / 1.4, 0, 1)
        out *= 0.89 / (np.abs(out).max() + 1e-9)
        pcm = (np.clip(np.stack([out, out], axis=1), -1, 1) * 32767).astype("<i2")
        with wave.open(str(path), "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())


def synth_audio(path: Path):
    snd = Sound(DUR)
    snd.pad([(0.0, (48, 55, 59, 62, 64)), (8.25, (45, 52, 55, 59, 60)), (SHARE_AT, (41, 48, 52, 55, 57)),
             (SHARE_AT + 4.6, (43, 50, 55, 59, 62)), (SHARE_AT + 9.4, (45, 52, 55, 59, 64)),
             (at(17.5), (41, 48, 52, 55, 57)), (at(24.75), (43, 50, 55, 59, 62)), (at(29.4), (36, 48, 55, 59, 64))])
    snd.chime(1.95, note_hz(79))
    snd.chime(2.12, note_hz(83), 0.09)
    snd.whoosh(4.2)
    snd.shutter(7.0)
    snd.pop(7.45)
    snd.tick(8.92)
    snd.whoosh(9.2, 0.7, 0.04)
    for st in (10.25, 10.95, 11.65, 12.35, 13.05):
        snd.pop(st - 0.05, 0.06)
    snd.tick(14.55)
    snd.whoosh(14.85, 0.6, 0.035)
    snd.pop(15.3)
    share = SHARE_AT
    snd.tick(share + 1.0)
    snd.whoosh(share + 1.6, 1.2, 0.025)
    snd.chime(share + 2.9, note_hz(84), 0.08, 0.7)
    snd.chime(share + 3.02, note_hz(88), 0.06, 0.7)
    snd.pop(share + 3.1, 0.06)
    snd.whoosh(share + 4.45, 0.6, 0.04)
    for click in (5.98, 7.05, 9.15, 11.2, 12.0):
        snd.tick(share + click, 0.055)
    snd.whoosh(share + 7.1, 0.6, 0.035)
    snd.pop(share + 8.25, 0.06)
    snd.whoosh(share + 9.15, 0.6, 0.03)
    snd.chime(share + 9.75, note_hz(86), 0.06, 0.6)
    snd.whoosh(share + 13.25, 0.55, 0.035)
    snd.tick(at(17.27))
    for k in range(3):
        snd.tick(at(17.5) + 0.27 * k, 0.07, 880)
    snd.tick(at(18.3), 0.09, 1320)
    snd.tick(at(18.75), 0.05)
    snd.tick(at(19.35), 0.05)
    snd.tick(at(20.2), 0.08, 990)
    snd.pop(at(20.8))
    snd.whoosh(at(20.95), 0.7, 0.05)
    for i in range(6):
        snd.tick(at(21.55) + 0.13 * i, 0.025, 1600)
    for i in range(3):
        snd.key(at(26.25) + 0.16 * i)
    for i, m in enumerate((72, 76, 79, 84)):
        snd.chime(at(29.6) + 0.12 * i, note_hz(m), 0.08, 1.4)
    snd.save(path)


# ---------------------------------------------------------------- main

def render_part(first: int, last: int, out: Path):
    film = Film(Assets())
    proc = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
                             "-framerate", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                             "-pix_fmt", "yuv420p", "-profile:v", "high", str(out)], stdin=subprocess.PIPE)
    for i in range(first, last):
        img = film.frame(i / FPS)        # keep it: constBits() doesn't, and the pixels would be freed mid-copy
        proc.stdin.write(bytes(img.constBits()))
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit("ffmpeg failed")


def render_video(out: Path):
    tmp = Path(_TMP.name)
    frames = round(DUR * FPS)
    cuts = [round(frames * k / WORKERS) for k in range(WORKERS + 1)]
    parts = [tmp / f"part{k}.mp4" for k in range(WORKERS)]
    jobs = [subprocess.Popen([sys.executable, __file__, "--part", str(a), str(b), str(part)])
            for a, b, part in zip(cuts, cuts[1:], parts)]
    synth_audio(tmp / "intro.wav")
    if any([job.wait() for job in jobs]):
        raise SystemExit("a part could not be rendered")
    (tmp / "parts.txt").write_text("".join(f"file '{part}'\n" for part in parts))
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(tmp / "parts.txt"),
                    "-i", str(tmp / "intro.wav"), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac", "-b:a",
                    "192k", "-movflags", "+faststart", "-shortest", str(out)], check=True)
    print("wrote", out)


def render_stills(out_dir: Path, times):
    film = Film(Assets())
    out_dir.mkdir(parents=True, exist_ok=True)
    for t in times:
        film.frame(t).save(str(out_dir / f"t{t:05.2f}.png"))
    print("wrote", len(times), "stills")


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--stills":
        render_stills(Path(args[1]), [float(x) for x in args[2:]])
    elif args and args[0] == "--drive-window":
        photograph_drive_window(Path(args[1]))
    elif args and args[0] == "--part":
        render_part(int(args[1]), int(args[2]), Path(args[3]))
    else:
        render_video(Path(args[0]) if args else ROOT / "media" / "pyshot-intro.mp4")
