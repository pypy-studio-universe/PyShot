"""Screen grabbing (via macOS `screencapture`) and post-processing."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QLinearGradient, QPainter, QPainterPath

from . import macos
from .config import disk_full_text, new_capture_path, settings

SCREENCAPTURE = "/usr/sbin/screencapture"

GRADIENTS = [
    ("Twilight", "#4F7CFF", "#9B5CFF"),
    ("Python", "#3776AB", "#FFD43B"),
    ("Sunset", "#FF7A59", "#FF3D7F"),
    ("Mint", "#1FD1A5", "#2A8CFF"),
    ("Graphite", "#3A3D46", "#16171B"),
    ("Peach", "#FFD3A5", "#FD6585"),
]


class CaptureError(RuntimeError):
    pass


def screen_index(screen) -> int:
    screens = QGuiApplication.screens()
    try:
        return screens.index(screen)
    except ValueError:
        return 0


def _run(args: list[str], out: Path, timeout: float | None = 30) -> Path | None:
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run([SCREENCAPTURE, *args, str(out)], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    if out.exists() and out.stat().st_size > 0:
        return out
    err = (proc.stderr or "").strip()
    if proc.returncode != 0 and err:
        if "could not create image" in err.lower() or not macos.has_screen_permission():
            raise CaptureError("permission")
        raise CaptureError(err)
    return None  # user cancelled an interactive capture


def _tmp_png() -> Path:
    fd, name = tempfile.mkstemp(prefix="pyshot-", suffix=".png")
    os.close(fd)
    os.unlink(name)
    return Path(name)


def grab_screen(screen, cursor: bool = False) -> QImage:
    """Full-resolution image of one display (used for the frozen selector)."""
    path = _tmp_png()
    args = ["-x", "-t", "png", "-D", str(screen_index(screen) + 1)]
    if cursor:
        args.insert(0, "-C")
    if _run(args, path) is None:
        raise CaptureError("Could not capture the screen")
    img = QImage(str(path))
    path.unlink(missing_ok=True)
    return img


def grab_rect(rect: QRect) -> QImage:
    """Live capture of a global rect (points)."""
    path = _tmp_png()
    args = ["-x", "-t", "png", "-R", f"{rect.x()},{rect.y()},{rect.width()},{rect.height()}"]
    if settings().get("advanced/cursor"):
        args.insert(0, "-C")
    if _run(args, path) is None:
        raise CaptureError("Could not capture the area")
    img = QImage(str(path))
    path.unlink(missing_ok=True)
    return img


def capture_window_interactive() -> QImage | None:
    """Let the user click a window (native picker). Returns None when cancelled."""
    path = _tmp_png()
    s = settings()
    args = ["-i", "-W", "-x", "-t", "png"]
    if s.get("wallpaper/mode") != "none" or not s.get("wallpaper/shadow"):
        args.append("-o")  # no native shadow: either unwanted, or we draw our own on the backdrop
    if _run(args, path, timeout=None) is None:
        return None
    img = QImage(str(path))
    path.unlink(missing_ok=True)
    return img


# ---------------------------------------------------------------- post-processing

def downscale_retina(img: QImage, dpr: float) -> QImage:
    if dpr <= 1.01:
        return img
    return img.scaled(int(img.width() / dpr), int(img.height() / dpr), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)


def add_border(img: QImage) -> QImage:
    out = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setPen(QColor(0, 0, 0, 60))
    p.drawRect(0, 0, out.width() - 1, out.height() - 1)
    p.end()
    return out


def backdrop(img: QImage, mode: str, gradient: int = 0, padding: int = 64, shadow: bool = True,
             screen=None, dpr: float = 2.0) -> QImage:
    """Place a window capture on a gradient or the desktop wallpaper, with a soft shadow."""
    if mode == "none":
        return img
    pad = int(padding * dpr)
    w, h = img.width() + pad * 2, img.height() + pad * 2
    out = QImage(w, h, QImage.Format_ARGB32_Premultiplied)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    drawn = False
    if mode == "desktop" and screen is not None:
        wp = macos.wallpaper_for(screen)
        bg = load_image_any(wp) if wp else QImage()
        if not bg.isNull():
            scaled = bg.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            p.drawImage(QPointF((w - scaled.width()) / 2, (h - scaled.height()) / 2), scaled)
            drawn = True
    if not drawn:
        _, c1, c2 = GRADIENTS[gradient % len(GRADIENTS)]
        g = QLinearGradient(0, 0, w, h)
        g.setColorAt(0, QColor(c1))
        g.setColorAt(1, QColor(c2))
        p.fillRect(out.rect(), g)
    target = QRectF(pad, pad, img.width(), img.height())
    if shadow:
        for i in range(18, 0, -1):  # cheap layered soft shadow
            spread = i * 1.6 * dpr
            path = QPainterPath()
            path.addRoundedRect(target.adjusted(-spread, -spread + 10 * dpr, spread, spread + 10 * dpr),
                                12 * dpr + spread, 12 * dpr + spread)
            p.fillPath(path, QColor(0, 0, 0, 7))
    p.drawImage(target.topLeft(), img)
    p.end()
    return out


def load_image_any(path: str) -> QImage:
    """QImage loader with a `sips` fallback for HEIC wallpapers."""
    img = QImage(path)
    if not img.isNull():
        return img
    tmp = _tmp_png()
    try:
        subprocess.run(["sips", "-s", "format", "png", path, "--out", str(tmp)], capture_output=True, timeout=20)
        img = QImage(str(tmp))
    except Exception:
        img = QImage()
    finally:
        tmp.unlink(missing_ok=True)
    return img


def finish(img: QImage, dpr: float, kind: str = "area", screen=None) -> Path:
    """Apply user preferences and write the capture into PyShot's capture folder."""
    s = settings()
    if kind == "window":
        img = backdrop(img, s.get("wallpaper/mode"), s.get("wallpaper/gradient"), s.get("wallpaper/padding"),
                       s.get("wallpaper/shadow"), screen, dpr)
    if s.get("advanced/retina_1x"):
        img = downscale_retina(img, dpr)
    if s.get("advanced/border") and kind != "window":
        img = add_border(img)
    fmt = s.get("general/format")
    ext = "jpg" if fmt == "jpg" else "png"
    path = new_capture_path(ext)
    if not img.save(str(path), "JPG" if ext == "jpg" else "PNG", 92 if ext == "jpg" else -1):
        path.unlink(missing_ok=True)          # a half-written file
        raise CaptureError(disk_full_text(path.parent) or f"Could not write {path}")
    return path
