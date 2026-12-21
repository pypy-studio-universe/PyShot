"""Screen recording, GIF export and trimming — all driven through ffmpeg."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QObject, QProcess, QRect, Signal
from PySide6.QtGui import QImage

from .config import settings


def _find(tool: str) -> str | None:
    for cand in (shutil.which(tool), f"/opt/homebrew/bin/{tool}", f"/usr/local/bin/{tool}"):
        if cand and os.path.exists(cand):
            return cand
    return None


FFMPEG = _find("ffmpeg")
FFPROBE = _find("ffprobe")


def have_ffmpeg() -> bool:
    return FFMPEG is not None


@lru_cache(maxsize=1)
def avfoundation_devices() -> tuple[tuple[tuple[int, str], ...], tuple[tuple[int, str], ...]]:
    """((video idx, name)...), ((audio idx, name)...) as ffmpeg's avfoundation sees them."""
    if not FFMPEG:
        return (), ()
    try:
        out = subprocess.run([FFMPEG, "-hide_banner", "-f", "avfoundation", "-list_devices", "true", "-i", ""],
                             capture_output=True, text=True, timeout=15).stderr
    except Exception:
        return (), ()
    video, audio, cur = [], [], None
    for line in out.splitlines():
        if "video devices" in line:
            cur = video
        elif "audio devices" in line:
            cur = audio
        else:
            m = re.search(r"\]\s*\[(\d+)\]\s*(.+)$", line)
            if m and cur is not None:
                cur.append((int(m.group(1)), m.group(2).strip()))
    return tuple(video), tuple(audio)


def screen_device(screen_index: int) -> int | None:
    video, _ = avfoundation_devices()
    screens = [idx for idx, name in video if name.lower().startswith("capture screen")]
    for idx, name in video:
        if name.lower() == f"capture screen {screen_index}":
            return idx
    return screens[0] if screens else None


def audio_devices() -> list[str]:
    return [name for _idx, name in avfoundation_devices()[1]]


def audio_device_index(name: str) -> int | None:
    for idx, n in avfoundation_devices()[1]:
        if n == name:
            return idx
    return None


_thumb_cache: dict[tuple[str, float], QImage] = {}


def video_thumbnail(path: Path) -> QImage:
    path = Path(path)
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return QImage()
    if key in _thumb_cache:
        return _thumb_cache[key]
    img = QImage()
    if FFMPEG:
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path), "-frames:v", "1",
                            tmp], capture_output=True, timeout=20)
            img = QImage(tmp)
        except Exception:
            pass
        finally:
            os.unlink(tmp)
    _thumb_cache[key] = img
    return img


def media_duration(path: Path) -> float:
    if not FFPROBE:
        return 0.0
    try:
        out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of",
                              "default=nw=1:nk=1", str(path)], capture_output=True, text=True, timeout=15).stdout
        return float(out.strip())
    except Exception:
        return 0.0


def filmstrip(path: Path, count: int = 10, height: int = 60) -> list[QImage]:
    """Evenly spaced frames for the trimmer's timeline."""
    dur = media_duration(path)
    if not FFMPEG or dur <= 0:
        return []
    tmpdir = Path(tempfile.mkdtemp(prefix="pyshot-strip-"))
    try:
        fps = count / dur
        subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf",
                        f"fps={fps:.5f},scale=-2:{height * 2}", "-frames:v", str(count), str(tmpdir / "f%02d.png")],
                       capture_output=True, timeout=60)
        return [QImage(str(p)) for p in sorted(tmpdir.glob("f*.png"))]
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------- ffmpeg jobs

class FFJob(QObject):
    """Runs one ffmpeg command, reporting progress (0..1) from `-progress pipe:1`."""

    progress = Signal(float)
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self, args: list[str], output: Path, duration: float = 0.0):
        super().__init__()
        self.output = Path(output)
        self.duration = duration
        self.proc = QProcess(self)
        self.proc.setProgram(FFMPEG or "ffmpeg")
        self.proc.setArguments(["-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
                                *args, str(self.output)])
        self.proc.readyReadStandardOutput.connect(self._read)
        self.proc.finished.connect(self._done)
        self._err = b""
        self.proc.readyReadStandardError.connect(lambda: self._collect_err())
        self._cancelled = False

    def _collect_err(self):
        self._err += bytes(self.proc.readAllStandardError())

    def start(self):
        if not FFMPEG:
            self.failed.emit("ffmpeg is not installed (brew install ffmpeg)")
            return
        self.proc.start()

    def cancel(self):
        self._cancelled = True
        self.proc.kill()

    def _read(self):
        data = bytes(self.proc.readAllStandardOutput()).decode(errors="ignore")
        for m in re.finditer(r"out_time_us=(\d+)", data):
            if self.duration > 0:
                self.progress.emit(min(1.0, int(m.group(1)) / 1e6 / self.duration))

    def _done(self, code, _status):
        if self._cancelled:
            self.output.unlink(missing_ok=True)
            self.failed.emit("cancelled")
        elif code == 0 and self.output.exists() and self.output.stat().st_size > 0:
            self.finished.emit(str(self.output))
        else:
            self.failed.emit(self._err.decode(errors="ignore").strip()[-400:] or f"ffmpeg exited with {code}")


def gif_args(src: Path, start: float | None = None, length: float | None = None) -> list[str]:
    s = settings()
    fps = max(5, min(50, s.get("recording/gif_fps")))
    width = s.get("recording/gif_width")
    q = max(1, min(100, s.get("recording/gif_quality")))
    colors = int(32 + (256 - 32) * q / 100)
    dither = "sierra2_4a" if q >= 60 else "bayer:bayer_scale=3"
    scale = f",scale='min({width},iw)':-2:flags=lanczos" if width else ""
    pre = []
    if start is not None:
        pre += ["-ss", f"{start:.3f}"]
    if length is not None:
        pre += ["-t", f"{length:.3f}"]
    vf = (f"fps={fps}{scale},split[a][b];[a]palettegen=max_colors={colors}:stats_mode=diff[p];"
          f"[b][p]paletteuse=dither={dither}:diff_mode=rectangle")
    return [*pre, "-i", str(src), "-filter_complex", vf, "-loop", "0"]


def video_codec_args() -> list[str]:
    return ["-c:v", "h264_videotoolbox", "-b:v", "12M", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]


def trim_args(src: Path, start: float, end: float, is_gif: bool) -> list[str]:
    if is_gif:
        return gif_args(src, start, end - start)
    return ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", str(src), *video_codec_args(),
            "-c:a", "aac", "-b:a", "160k"]


# ---------------------------------------------------------------- live recording

class Recorder(QObject):
    started = Signal()
    finished = Signal(str)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.proc: QProcess | None = None
        self.output: Path | None = None
        self.clock = QElapsedTimer()
        self._err = b""
        self._stopping = False

    @property
    def active(self) -> bool:
        return self.proc is not None

    def elapsed(self) -> float:
        return self.clock.elapsed() / 1000 if self.clock.isValid() else 0.0

    def build_args(self, region: QRect, screen_geo: QRect, screen_index: int, dpr: float,
                   audio_name: str | None) -> list[str]:
        s = settings()
        dev = screen_device(screen_index)
        if dev is None:
            raise RuntimeError("No screen-capture device found (is Screen Recording permission granted?)")
        audio = audio_device_index(audio_name) if audio_name else None
        rx = (region.x() - screen_geo.x()) / screen_geo.width()
        ry = (region.y() - screen_geo.y()) / screen_geo.height()
        rw = region.width() / screen_geo.width()
        rh = region.height() / screen_geo.height()
        vf = (f"crop=w=trunc(in_w*{rw:.6f}/2)*2:h=trunc(in_h*{rh:.6f}/2)*2:"
              f"x=trunc(in_w*{rx:.6f}):y=trunc(in_h*{ry:.6f})")
        if s.get("recording/retina_1x") and dpr > 1.01:
            vf += f",scale=trunc(iw/{dpr:.3f}/2)*2:-2"
        args = ["-f", "avfoundation",
                "-capture_cursor", "1" if s.get("recording/cursor") else "0",
                "-capture_mouse_clicks", "1" if s.get("recording/clicks") else "0",
                "-framerate", str(s.get("recording/video_fps")),
                "-i", f"{dev}:{audio if audio is not None else 'none'}",
                "-vf", vf, *video_codec_args()]
        if audio is not None:
            args += ["-c:a", "aac", "-b:a", "160k"]
        return args

    def start(self, region: QRect, screen_geo: QRect, screen_index: int, dpr: float, output: Path,
              audio_name: str | None = None):
        if not FFMPEG:
            self.failed.emit("Screen recording needs ffmpeg. Install it with:  brew install ffmpeg")
            return
        try:
            args = self.build_args(region, screen_geo, screen_index, dpr, audio_name)
        except RuntimeError as exc:
            self.failed.emit(str(exc))
            return
        self.output = Path(output)
        self._err = b""
        self._stopping = False
        self.proc = QProcess(self)
        self.proc.setProgram(FFMPEG)
        self.proc.setArguments(["-y", "-hide_banner", "-loglevel", "error", *args, str(self.output)])
        self.proc.readyReadStandardError.connect(self._collect_err)
        self.proc.finished.connect(self._done)
        self.proc.started.connect(self._on_started)
        self.proc.start()

    def _on_started(self):
        self.clock.start()
        self.started.emit()

    def _collect_err(self):
        if self.proc:
            self._err += bytes(self.proc.readAllStandardError())

    def stop(self):
        if self.proc and not self._stopping:
            self._stopping = True
            self.proc.write(b"q")  # ffmpeg finalises the file on 'q'
            self.proc.closeWriteChannel()

    def cancel(self):
        if self.proc:
            self._cancelled = True
            self.proc.kill()

    def _done(self, code, _status):
        self.proc = None
        self.clock.invalidate()
        if getattr(self, "_cancelled", False):
            self._cancelled = False
            if self.output:
                self.output.unlink(missing_ok=True)
            return
        ok = self.output is not None and self.output.exists() and self.output.stat().st_size > 1024
        msg = self._err.decode(errors="ignore").strip()[-400:]
        if self._stopping and ok:
            self.finished.emit(str(self.output))
        elif self._stopping:
            self.failed.emit(msg or "Recording failed — nothing was written")
        else:
            self.failed.emit(msg or f"Recording stopped unexpectedly (ffmpeg exit {code})")
