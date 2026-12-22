"""Make a smaller copy of a capture for uploading. The original on this Mac is never touched.

Levels: off | same (images: every pixel identical; videos: no visible change) | small (also scaled down)
"""
from __future__ import annotations

import contextlib
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from . import recorder
from .net import Cancelled, Job

IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".heic"}
VIDEOS = {".mp4", ".mov", ".m4v"}
SMALL_WIDTH = 1920
WEBP_MAX = 16383                    # pixels per side; a long scrolling capture can be taller


@dataclass
class Ready:
    path: Path
    saved: int = 0                  # percent smaller than the original


def possible(path: Path) -> bool:
    return Path(path).suffix.lower() in IMAGES or recorder.have_ffmpeg()


def level_for(path: Path, images: str, videos: str) -> str:
    ext = Path(path).suffix.lower()
    return images if ext in IMAGES else videos if ext in VIDEOS or ext == ".gif" else "off"


@contextlib.contextmanager
def prepared(path: Path, level: str, job: Job) -> Iterator[Ready]:
    """The file to upload: a smaller copy that is removed afterwards, or the original if nothing is gained."""
    path = Path(path)
    if level not in ("same", "small"):
        yield Ready(path)
        return
    folder = None
    try:
        ready = Ready(path)
        try:
            folder = Path(tempfile.mkdtemp(prefix="pyshot-optimize-"))
            job.begin("optimizing")
            made = (_image if path.suffix.lower() in IMAGES else _video)(path, folder, level, job)
            before = path.stat().st_size
            best = min((p for p in made if p.exists() and p.stat().st_size), key=lambda p: p.stat().st_size,
                       default=None)
            if best is not None and best.stat().st_size < before * 0.97:
                ready = Ready(best, round(100 * (1 - best.stat().st_size / before)))
        except Cancelled:
            raise
        except (OSError, subprocess.SubprocessError):
            pass                              # e.g. no room for a copy on this Mac: send the original
        yield ready
    finally:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)


def _image(path: Path, folder: Path, level: str, job: Job) -> list[Path]:
    img = QImage(str(path))
    if img.isNull():
        return []
    description = img.text("Description")
    if level == "small" and img.width() > SMALL_WIDTH:
        img = img.scaledToWidth(SMALL_WIDTH, Qt.SmoothTransformation)
    job.check()
    if description or max(img.width(), img.height()) > WEBP_MAX:
        # WebP would lose the VoiceOver description, and cannot hold very long pages
        if level == "same":
            return []
        img.setText("Description", description)
        wanted = [("png", "PNG", -1)]
        if not img.hasAlphaChannel():
            wanted.append(("jpg", "JPEG", 80))
    elif level == "same":
        if path.suffix.lower() in (".jpg", ".jpeg", ".heic"):
            return []                         # already lossy: a lossless copy would only grow
        wanted = [("webp", "WEBP", 100)]      # Qt writes quality 100 as lossless WebP
    else:
        wanted = [("webp", "WEBP", 100), ("webp", "WEBP", 80)]
    made = []
    for i, (ext, fmt, quality) in enumerate(wanted):
        job.check()
        out = folder / str(i) / f"{path.stem}.{ext}"
        out.parent.mkdir()
        if img.save(str(out), fmt, quality):
            made.append(out)
    return made


def video_args(path: Path, level: str) -> list[str]:
    small = level == "small"
    if path.suffix.lower() == ".gif":
        size = "scale='min(640,iw)':-2:flags=lanczos," if small else ""
        fps, colors = (10, 64) if small else (15, 160)
        return ["-i", str(path), "-filter_complex",
                f"fps='min({fps},source_fps)',{size}split[a][b];[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
                "[b][p]paletteuse=dither=bayer:bayer_scale=3:diff_mode=rectangle", "-loop", "0"]
    args = ["-i", str(path)]
    if small:                                 # the long side fits in 1920, the short side stays even
        args += ["-vf", f"scale=w='if(gte(iw,ih),trunc(min({SMALL_WIDTH},iw)/2)*2,-2)':"
                        f"h='if(gte(iw,ih),-2,trunc(min({SMALL_WIDTH},ih)/2)*2)'", "-fpsmax", "30"]
    if _has_x264():
        args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "30" if small else "22"]
    else:
        args += ["-c:v", "h264_videotoolbox", "-q:v", "45" if small else "62"]
    return [*args, "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k" if small else "160k",
            "-movflags", "+faststart"]


_x264: bool | None = None


def _has_x264() -> bool:
    global _x264
    if _x264 is None:
        try:
            out = subprocess.run([recorder.FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=15).stdout
            _x264 = " libx264 " in out
        except (OSError, subprocess.SubprocessError):
            _x264 = False
    return _x264


def _video(path: Path, folder: Path, level: str, job: Job) -> list[Path]:
    if not recorder.have_ffmpeg():
        return []
    length = recorder.media_duration(path)
    out = folder / f"{path.stem}{'.gif' if path.suffix.lower() == '.gif' else '.mp4'}"
    proc = subprocess.Popen([recorder.FFMPEG, "-y", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats",
                             "-progress", "pipe:1", *video_args(path, level), str(out)],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    finished = threading.Event()

    def stop_when_cancelled():
        while not finished.wait(0.1):
            if job.cancelled.is_set():
                proc.kill()
                return
    threading.Thread(target=stop_when_cancelled, daemon=True).start()
    try:
        for line in proc.stdout:
            key, _, value = line.strip().partition("=")
            if key == "out_time_us" and value.isdigit() and length > 0:
                job.report(min(1.0, int(value) / 1e6 / length))
        code = proc.wait()
    finally:
        finished.set()
        proc.stdout.close()
    job.check()
    return [out] if code == 0 else []
