"""PyShot's logo, drawn from geometry so every size stays crisp.

The mark follows the PyPy Studio line style: parallel monoline strokes with round caps.
Four "vignette" corners frame the shot (each line scoops inward at the corner) around
concentric hexagon rings. Smaller sizes use fewer, bolder lines.
"""
from __future__ import annotations

import math

INK = "#111111"
VIEW = 1000           # the mark is designed on a 1000 × 1000 grid, centred at (500, 500)

LEVELS = {
    #          corner lines, spacing, corner radius, arm end, ring radii,            stroke
    "full":   dict(n=3, sp=38, r=120, arm=170, rings=(66, 110, 154, 198), w=16),
    "medium": dict(n=2, sp=58, r=126, arm=168, rings=(78, 146, 214), w=27),
    "simple": dict(n=1, sp=0, r=136, arm=150, rings=(104, 212), w=50),
}


def level_for(px: float) -> str:
    """Detail level for a mark drawn `px` device pixels wide."""
    return "full" if px >= 220 else "medium" if px >= 72 else "simple"


def _n(v: float) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    return dx / length, dy / length


def rounded_polygon(pts, r: float) -> str:
    """Closed polygon with circular-arc corners, as SVG path data."""
    n = len(pts)
    corners = []
    for i in range(n):
        p, a, b = pts[i], pts[i - 1], pts[(i + 1) % n]
        u1, u2 = _unit(p, a), _unit(p, b)
        ang = math.acos(max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1])))
        t = r / math.tan(ang / 2)
        cross = (p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0])
        corners.append(((p[0] + u1[0] * t, p[1] + u1[1] * t), (p[0] + u2[0] * t, p[1] + u2[1] * t),
                        1 if cross > 0 else 0))
    d = f"M{_n(corners[0][1][0])},{_n(corners[0][1][1])}"
    for i in list(range(1, n)) + [0]:
        s, e, sweep = corners[i]
        d += f"L{_n(s[0])},{_n(s[1])}A{_n(r)},{_n(r)} 0 0 {sweep} {_n(e[0])},{_n(e[1])}"
    return d + "Z"


def hexagon(cx: float, cy: float, radius: float):
    """Pointy-top hexagon corners."""
    return [(cx + radius * math.cos(math.radians(-90 + 60 * i)), cy + radius * math.sin(math.radians(-90 + 60 * i)))
            for i in range(6)]


def vignette_corners(cx, cy, half, r, n, sp, arm):
    """Four corners; every line runs along the sides and scoops inward at the corner."""
    out = []
    for k in range(n):
        h, rk = half - k * sp, r - k * sp
        c = half - r
        for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            p0 = (cx + sx * arm, cy + sy * h)
            p1 = (cx + sx * c, cy + sy * h)
            p2 = (cx + sx * h, cy + sy * c)
            p3 = (cx + sx * h, cy + sy * arm)
            sweep = 1 if sx * sy > 0 else 0
            out.append(f"M{_n(p0[0])},{_n(p0[1])}L{_n(p1[0])},{_n(p1[1])}"
                       f"A{_n(rk)},{_n(rk)} 0 0 {sweep} {_n(p2[0])},{_n(p2[1])}L{_n(p3[0])},{_n(p3[1])}")
    return out


def mark_paths(level: str = "full") -> tuple[list[str], float]:
    g = LEVELS[level]
    paths = vignette_corners(500, 500, 380, g["r"], g["n"], g["sp"], g["arm"])
    paths += [rounded_polygon(hexagon(500, 500, R), 8 + R * 0.12) for R in g["rings"]]
    return paths, g["w"]


def stroke_group(paths, width, color=INK) -> str:
    return (f'<g fill="none" stroke="{color}" stroke-width="{_n(width)}" stroke-linecap="round" '
            f'stroke-linejoin="round">' + "".join(f'<path d="{d}"/>' for d in paths) + "</g>")


def mark_svg(color: str = INK, level: str = "full", background: str | None = None) -> str:
    paths, width = mark_paths(level)
    bg = f'<rect width="{VIEW}" height="{VIEW}" fill="{background}"/>' if background else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {VIEW} {VIEW}" width="{VIEW}" height="{VIEW}">'
            f'{bg}{stroke_group(paths, width, color)}</svg>')


# ---------------------------------------------------------------- "Ps" monogram (double-line, like the PyPy "Py")

def monogram_paths() -> tuple[list[str], float]:
    """A double-line P with a smaller double-line S hanging below its bowl, on the 1000 grid."""
    w, g = 30, 60                      # stroke, distance between the two parallel lines
    out = []
    # P: two stems, each turning into a bowl that ends short of the inner stem
    stem_x, top, bottom = 240, 110, 680
    bowl_cx, bowl_r = 460, 170         # outer bowl radius; inner = bowl_r - g
    term_x = stem_x + g + 70
    for k, corner in ((0, 26), (1, 10)):
        x, y_top, rad = stem_x + k * g, top + k * g, bowl_r - k * g
        y_bot = top + 2 * bowl_r - k * g
        out.append(f"M{x},{bottom}L{x},{y_top + corner}A{corner},{corner} 0 0 1 {x + corner},{y_top}"
                   f"L{bowl_cx},{y_top}A{rad},{rad} 0 0 1 {bowl_cx},{y_bot}L{term_x},{y_bot}")
    # S: two stacked arcs, each drawn twice (inside and outside of the centre line)
    r = 84
    sx, sy1 = 650, 520 + r + g / 2     # centre of the upper loop
    sy2 = sy1 + 2 * r
    a0, a1 = math.radians(-35), math.radians(145)

    def pt(cy, rad, a):
        return sx + rad * math.cos(a), cy + rad * math.sin(a)
    for top_r, bot_r in ((r - g / 2, r + g / 2), (r + g / 2, r - g / 2)):
        s = pt(sy1, top_r, a0)
        j = (sx, sy1 + top_r)
        e = pt(sy2, bot_r, a1)
        out.append(f"M{_n(s[0])},{_n(s[1])}A{_n(top_r)},{_n(top_r)} 0 1 0 {_n(j[0])},{_n(j[1])}"
                   f"A{_n(bot_r)},{_n(bot_r)} 0 1 1 {_n(e[0])},{_n(e[1])}")
    return out, w


def monogram_svg(color: str = INK, background: str | None = None) -> str:
    paths, width = monogram_paths()
    bg = f'<rect width="{VIEW}" height="{VIEW}" fill="{background}"/>' if background else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {VIEW} {VIEW}" width="{VIEW}" height="{VIEW}">'
            f'{bg}{stroke_group(paths, width, color)}</svg>')


# ---------------------------------------------------------------- rendering (Qt)

def render_svg(svg: str, width: int, height: int | None = None):
    """Rasterise an SVG string into a transparent QImage."""
    from PySide6.QtCore import QByteArray, QRectF
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer
    height = height or width
    img = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    QSvgRenderer(QByteArray(svg.encode())).render(p, QRectF(0, 0, width, height))
    p.end()
    return img


def mark_pixmap(size: int, color: str = INK, dpr: float = 2.0):
    """The mark as a QPixmap of `size` points, sharp at the given device pixel ratio."""
    from PySide6.QtGui import QPixmap
    px = int(round(size * dpr))
    pm = QPixmap.fromImage(render_svg(mark_svg(color, level_for(px)), px))
    pm.setDevicePixelRatio(dpr)
    return pm


def app_icon_image(size: int = 1024):
    """macOS app icon: white squircle with a soft shadow and the black mark."""
    from PySide6.QtCore import QPointF, QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen

    img = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    s = size / 1024.0
    body = QRectF(100 * s, 100 * s, 824 * s, 824 * s)
    radius = 185 * s
    if size >= 64:                       # soft drop shadow, as on every macOS app icon
        p.setPen(Qt.NoPen)
        steps = 14
        for i in range(steps, 0, -1):
            grow = i * 2.0 * s
            p.setBrush(QColor(0, 0, 0, int(3 + 0.8 * (steps - i))))
            p.drawRoundedRect(body.adjusted(-grow, -grow + 12 * s, grow, grow + 12 * s), radius + grow, radius + grow)
    path = QPainterPath()
    path.addRoundedRect(body, radius, radius)
    grad = QLinearGradient(QPointF(0, body.top()), QPointF(0, body.bottom()))
    grad.setColorAt(0, QColor("#FFFFFF"))
    grad.setColorAt(1, QColor("#F2F2F4"))
    p.fillPath(path, grad)
    p.setPen(QPen(QColor(0, 0, 0, 36), max(1.0, 2 * s)))
    p.drawPath(path)
    inner = int(round(824 * s * 0.80))
    mark = render_svg(mark_svg(INK, level_for(inner)), inner)
    off = (size - inner) / 2
    p.drawImage(QPointF(off, off), mark)
    p.end()
    return img
