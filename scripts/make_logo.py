"""Write PyShot's logo files into assets/brand/:  python scripts/make_logo.py [out_dir]

SVGs are self-contained (the wordmark is converted to outlines, so no font is needed to view them),
and every SVG also gets a PNG export.
"""
import math
import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QTransform  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from pyshot import logo  # noqa: E402

APP = QApplication.instance() or QApplication([])
WORD = "PYSHOT"
FAMILY, STYLE = "Avenir Next", "Demi Bold"


def path_to_svg(path: QPainterPath) -> str:
    """QPainterPath (glyph outlines) → SVG path data."""
    out = []
    i, n = 0, path.elementCount()
    while i < n:
        e = path.elementAt(i)
        if e.type == QPainterPath.ElementType.MoveToElement:
            out.append(f"M{e.x:.1f},{e.y:.1f}")
        elif e.type == QPainterPath.ElementType.LineToElement:
            out.append(f"L{e.x:.1f},{e.y:.1f}")
        elif e.type == QPainterPath.ElementType.CurveToElement:
            c2, end = path.elementAt(i + 1), path.elementAt(i + 2)
            out.append(f"C{e.x:.1f},{e.y:.1f} {c2.x:.1f},{c2.y:.1f} {end.x:.1f},{end.y:.1f}")
            i += 2
        i += 1
    return "".join(out) + "Z"


def word_font(cap_height: float) -> QFont:
    f = QFont(FAMILY)
    f.setStyleName(STYLE)
    f.setPixelSize(100)
    cap = QFontMetricsF(f).capHeight()
    f.setPixelSize(max(1, round(100 * cap_height / cap)))
    return f


def glyph(ch: str, font: QFont) -> tuple[QPainterPath, float]:
    p = QPainterPath()
    p.addText(QPointF(0, 0), font, ch)
    return p, QFontMetricsF(font).horizontalAdvance(ch)


def straight_word(x: float, baseline: float, cap: float, tracking: float) -> QPainterPath:
    font = word_font(cap)
    out = QPainterPath()
    for ch in WORD:
        g, adv = glyph(ch, font)
        out.addPath(g.translated(x, baseline))
        x += adv + tracking * font.pixelSize()
    return out


def arc_word(cx: float, cy: float, radius: float, cap: float, tracking: float) -> QPainterPath:
    """Letters along the bottom of a circle, tops toward the centre, as in the PyPy Studio badge."""
    font = word_font(cap)
    glyphs = [glyph(ch, font) for ch in WORD]
    gap = tracking * font.pixelSize()
    total = sum(adv for _, adv in glyphs) + gap * (len(glyphs) - 1)
    out = QPainterPath()
    s = -total / 2
    for g, adv in glyphs:
        theta = (s + adv / 2) / radius          # angle from the bottom of the circle, positive to the right
        pos = QPointF(cx + radius * math.sin(theta), cy + radius * math.cos(theta))
        t = QTransform()
        t.translate(pos.x(), pos.y())
        t.rotate(-math.degrees(theta))
        t.translate(-adv / 2, 0)
        out.addPath(t.map(g))
        s += adv + gap
    return out


def svg_doc(width, height, body, view_y=0, background=None):
    bg = f'<rect y="{view_y}" width="{width}" height="{height}" fill="{background}"/>' if background else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 {view_y} {width} {height}" '
            f'width="{width}" height="{height}">{bg}{body}</svg>')


def build(color: str):
    paths, width = logo.mark_paths("full")
    mark = logo.stroke_group(paths, width, color)
    # stacked badge: mark + gently arched wordmark underneath
    word = arc_word(500, 500, 566, 60, 0.50)
    stacked = svg_doc(1000, 1030, mark + f'<path d="{path_to_svg(word)}" fill="{color}"/>', view_y=70)
    # horizontal lockup: mark on the left, wordmark on the right
    small = logo.stroke_group(paths, width, color)
    word_h = straight_word(1000, 500 + 120, 240, 0.16)
    r = word_h.boundingRect()
    lockup_w = int(r.right() + 90)
    lockup = svg_doc(lockup_w, 820, f'<g transform="translate(0,0)">{small}</g>'
                     f'<path d="{path_to_svg(word_h)}" fill="{color}"/>', view_y=90)
    return stacked, lockup


def save(svg: str, path: Path, png_width: int):
    path.write_text(svg)
    import re
    vb = [float(v) for v in re.search(r'viewBox="([^"]+)"', svg).group(1).split()]
    h = int(round(png_width * vb[3] / vb[2]))
    logo.render_svg(svg, png_width, h).save(str(path.with_suffix(".png")))


def main(out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    save(logo.mark_svg(logo.INK), out_dir / "pyshot-mark.svg", 1024)
    save(logo.mark_svg("#FFFFFF"), out_dir / "pyshot-mark-white.svg", 1024)
    for level in ("medium", "simple"):
        save(logo.mark_svg(logo.INK, level), out_dir / f"pyshot-mark-{level}.svg", 512)
    stacked, lockup = build(logo.INK)
    save(stacked, out_dir / "pyshot-logo.svg", 1600)
    save(lockup, out_dir / "pyshot-logo-horizontal.svg", 2400)
    stacked_w, lockup_w = build("#FFFFFF")
    save(stacked_w, out_dir / "pyshot-logo-white.svg", 1600)
    save(lockup_w, out_dir / "pyshot-logo-horizontal-white.svg", 2400)
    save(logo.monogram_svg(logo.INK), out_dir / "pyshot-monogram.svg", 1024)
    logo.app_icon_image(1024).save(str(out_dir / "pyshot-app-icon.png"))
    overview(out_dir)
    print("wrote", ", ".join(sorted(p.name for p in out_dir.iterdir())))


def overview(out_dir: Path):
    """One sheet with every variant, for review."""
    sheet = QImage(2400, 1500, QImage.Format_ARGB32)
    sheet.fill(QColor("#F4F4F6"))
    p = QPainter(sheet)
    p.setRenderHint(QPainter.SmoothPixmapTransform)

    def put(name, x, y, w, bg=None):
        img = QImage(str(out_dir / name))
        img = img.scaledToWidth(w, Qt.SmoothTransformation)
        if bg:
            p.fillRect(x - 30, y - 30, w + 60, img.height() + 60, QColor(bg))
        p.drawImage(x, y, img)
    put("pyshot-logo.png", 60, 60, 640)
    put("pyshot-logo-white.png", 820, 60, 640, "#111111")
    put("pyshot-app-icon.png", 1560, 40, 420)
    put("pyshot-monogram.png", 2000, 60, 340)
    put("pyshot-logo-horizontal.png", 60, 840, 1150)
    for i, size in enumerate((256, 128, 64, 32, 16)):
        img = logo.app_icon_image(size * 2)
        img.setDevicePixelRatio(2)
        p.drawImage(1400 + sum((256, 128, 64, 32, 16)[:i]) + i * 40, 1180 - size, img)
    p.end()
    sheet.save(str(out_dir / "overview.png"))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "assets" / "brand")
