"""Recording UI: region panel (mic · options · W × H · fullscreen · Record GIF / Video), and the trimmer."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QMovie, QPainter, QPainterPath, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QSpinBox, QToolButton,
                               QVBoxLayout, QWidget)

from . import icons, macos
from .capture import screen_index
from .config import CAPTURES_DIR, disk_full_text, new_capture_path, settings
from .recorder import FFJob, Recorder, audio_devices, filmstrip, gif_args, media_duration
from .scrolling import RegionFrame
from .selector import SelectionSession
from .widgets import DARK_QSS, Countdown, paint_glass

ROOM_TO_RECORD = 500 * 1000 * 1000        # about five minutes
ROOM_TO_FINISH = 200 * 1000 * 1000


class RecordPanel(QWidget):
    record = Signal(str)     # 'gif' | 'video'
    size_changed = Signal(int, int)
    fullscreen = Signal()
    cancel = Signal()

    def __init__(self, w: int, h: int):
        super().__init__(None)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_MacAlwaysShowToolWindow)
        self.setStyleSheet(DARK_QSS + """
            QPushButton#big { background: transparent; text-align: left; padding: 10px 14px; font-size: 16px;
                              font-weight: 600; border-radius: 8px; }
            QPushButton#big:hover { background: rgba(255,255,255,0.10); }
            QSpinBox { min-width: 58px; font-size: 14px; qproperty-alignment: AlignCenter; }
            QSpinBox::up-button, QSpinBox::down-button { width: 0px; }
        """)
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 10, 10, 10)
        root.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(4)
        self.mic_btn = self._icon_btn("mic" if settings().get("recording/audio") else "mic_off", "Microphone")
        self.mic_btn.clicked.connect(self._mic_menu)
        self.opt_btn = self._icon_btn("settings", "Recording options")
        self.opt_btn.clicked.connect(self._options_menu)
        self.w_spin, self.h_spin = QSpinBox(), QSpinBox()
        for sp, v in ((self.w_spin, w), (self.h_spin, h)):
            sp.setRange(16, 10000)
            sp.setValue(v)
            sp.setButtonSymbols(QSpinBox.NoButtons)
            sp.setKeyboardTracking(False)
            sp.valueChanged.connect(lambda _v: self.size_changed.emit(self.w_spin.value(), self.h_spin.value()))
        x = QLabel("×")
        x.setStyleSheet("color: rgba(255,255,255,0.5);")
        full = self._icon_btn("expand", "Record the full screen")
        full.clicked.connect(self.fullscreen)
        for wdg in (self.mic_btn, self.opt_btn):
            top.addWidget(wdg)
        top.addStretch(1)
        top.addWidget(self.w_spin)
        top.addWidget(x)
        top.addWidget(self.h_spin)
        top.addStretch(1)
        top.addWidget(full)
        root.addLayout(top)
        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet("background: rgba(255,255,255,0.10);")
        root.addWidget(sep)
        for kind, label, icon_name in (("gif", "Record GIF", None), ("video", "Record Video", "record")):
            b = QPushButton(label)
            b.setObjectName("big")
            b.setCursor(Qt.PointingHandCursor)
            b.setLayoutDirection(Qt.RightToLeft)
            b.setIcon(self._gif_icon() if kind == "gif" else icons.icon(icon_name, "#FFFFFF", 20))
            b.setIconSize(QSize(30, 18) if kind == "gif" else QSize(20, 20))
            b.clicked.connect(lambda _=False, k=kind: self.record.emit(k))
            root.addWidget(b)
        QShortcut(QKeySequence(Qt.Key_Escape), self, activated=self.cancel)
        self.setFixedWidth(330)

    @staticmethod
    def _gif_icon():
        from PySide6.QtGui import QIcon
        pm = QPixmap(60, 36)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("white"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(2, 4, 56, 28), 7, 7)
        f = QFont()
        f.setPixelSize(18)
        f.setWeight(QFont.Black)
        p.setFont(f)
        p.setPen(QColor("#1C1C20"))
        p.drawText(QRectF(2, 4, 56, 28), Qt.AlignCenter, "GIF")
        p.end()
        pm.setDevicePixelRatio(2)
        return QIcon(pm)

    def _icon_btn(self, name, tip):
        b = QToolButton()
        b.setIcon(icons.icon(name, "#FFFFFF", 18))
        b.setIconSize(QSize(18, 18))
        b.setFixedSize(34, 30)
        b.setToolTip(tip)
        return b

    def _mic_menu(self):
        m = QMenu(self)
        cur = settings().get("recording/audio")
        a = m.addAction("No microphone", lambda: self._set_mic(""))
        a.setCheckable(True)
        a.setChecked(not cur)
        for name in audio_devices():
            a = m.addAction(name, lambda n=name: self._set_mic(n))
            a.setCheckable(True)
            a.setChecked(cur == name)
        m.exec(self.mic_btn.mapToGlobal(self.mic_btn.rect().bottomLeft()))

    def _set_mic(self, name):
        settings().set("recording/audio", name)
        self.mic_btn.setIcon(icons.icon("mic" if name else "mic_off", "#FFFFFF", 18))

    def _options_menu(self):
        s = settings()
        m = QMenu(self)
        for key, label in (("recording/cursor", "Show cursor"), ("recording/clicks", "Highlight clicks"),
                           ("recording/retina_1x", "Scale Retina to 1x")):
            a = m.addAction(label, lambda k=key: s.set(k, not s.get(k)))
            a.setCheckable(True)
            a.setChecked(s.get(key))
        cd = m.addMenu("Countdown")
        for n in (0, 3, 5):
            a = cd.addAction("Off" if n == 0 else f"{n} seconds", lambda n=n: s.set("recording/countdown", n))
            a.setCheckable(True)
            a.setChecked(s.get("recording/countdown") == n)
        fps = m.addMenu("Video FPS")
        for n in (15, 24, 30, 60):
            a = fps.addAction(str(n), lambda n=n: s.set("recording/video_fps", n))
            a.setCheckable(True)
            a.setChecked(s.get("recording/video_fps") == n)
        m.exec(self.opt_btn.mapToGlobal(self.opt_btn.rect().bottomLeft()))

    def set_size(self, w, h):
        for sp, v in ((self.w_spin, w), (self.h_spin, h)):
            sp.blockSignals(True)
            sp.setValue(v)
            sp.blockSignals(False)

    def paintEvent(self, _):
        p = QPainter(self)
        paint_glass(p, QRectF(self.rect()).adjusted(1, 1, -1, -1), 14)


class RecordController:
    """Region → panel → countdown → recording → (GIF export) → Quick Access card."""

    def __init__(self, app):
        self.app = app
        self.recorder = Recorder()
        self.recorder.started.connect(self._on_started)
        self.recorder.finished.connect(self._on_finished)
        self.recorder.failed.connect(self._on_failed)
        self.region: QRect | None = None
        self.screen = None
        self.dpr = 2.0
        self.frame: RegionFrame | None = None
        self.panel: RecordPanel | None = None
        self.countdown: Countdown | None = None
        self.mode = "video"
        self.job: FFJob | None = None
        self.tick = QTimer(interval=1000, timeout=self._tick)

    @property
    def recording(self) -> bool:
        return self.recorder.active

    @property
    def busy(self) -> bool:
        return self.recording or self.panel is not None or self.countdown is not None

    def begin(self):
        if self.busy:
            return
        full = disk_full_text(CAPTURES_DIR, ROOM_TO_RECORD)
        if full:
            self.app.error("Not enough storage to record", full)
            return
        SelectionSession("record", self._region_chosen, freeze=False).start()

    def _region_chosen(self, rect: QRect, screen, _img, dpr):
        self.region, self.screen, self.dpr = rect, screen, dpr
        self.frame = RegionFrame(rect, screen)
        self.frame.show_frame()
        self.panel = RecordPanel(rect.width(), rect.height())
        self.panel.record.connect(self._start)
        self.panel.size_changed.connect(self._resize_region)
        self.panel.fullscreen.connect(lambda: self._set_region(self.screen.geometry()))
        self.panel.cancel.connect(self.cancel)
        self.panel.adjustSize()
        self._place_panel()
        self.panel.show()
        macos.float_window(self.panel, "popup", exclude_from_capture=True, shadow=True)
        macos.activate_app()
        self.panel.activateWindow()

    def _place_panel(self):
        r, geo, pn = self.region, self.screen.geometry(), self.panel
        if r.width() > pn.width() + 40 and r.height() > pn.height() + 40:
            x, y = r.center().x() - pn.width() // 2, r.center().y() - pn.height() // 2
        else:
            x, y = r.center().x() - pn.width() // 2, r.bottom() + 16
            if y + pn.height() > geo.bottom():
                y = r.top() - pn.height() - 16
        x = max(geo.left() + 8, min(x, geo.right() - pn.width() - 8))
        y = max(geo.top() + 30, min(y, geo.bottom() - pn.height() - 8))
        pn.move(x, y)

    def _set_region(self, rect: QRect):
        geo = self.screen.geometry()
        self.region = rect.intersected(geo)
        self.frame.set_region(self.region)
        self.panel.set_size(self.region.width(), self.region.height())
        self._place_panel()

    def _resize_region(self, w, h):
        r = QRect(self.region.topLeft(), QSize(w, h))
        geo = self.screen.geometry()
        if r.right() > geo.right():
            r.moveRight(geo.right())
        if r.bottom() > geo.bottom():
            r.moveBottom(geo.bottom())
        self._set_region(r)

    def _start(self, mode: str):
        self.mode = mode
        self.panel.close()
        self.panel = None
        self.frame.set_color("#FF453A")
        self.countdown = Countdown(settings().get("recording/countdown"), self.region)
        self.countdown.finished.connect(self._go)
        self.countdown.start()

    def _go(self):
        self.countdown = None
        out = new_capture_path("mp4", prefix="Recording" if self.mode == "video" else "GIF source")
        audio = settings().get("recording/audio") if self.mode == "video" else None
        self.recorder.start(self.region, self.screen.geometry(), screen_index(self.screen), self.dpr, out,
                            audio or None)

    def _on_started(self):
        self.app.set_recording(True, 0)
        self.tick.start()

    def _tick(self):
        self.app.set_recording(True, int(self.recorder.elapsed()))
        if disk_full_text(CAPTURES_DIR, ROOM_TO_FINISH):       # stop while the file can still be completed
            self.stop()
            self.app.error("Recording stopped", "Your Mac is almost out of storage, so PyShot stopped and kept what "
                                                "it had recorded.")

    def stop(self):
        if self.recording:
            self.recorder.stop()
            self.tick.stop()
            self.app.hud.progress("Saving…", None)
        elif self.countdown is not None:
            self.countdown.cancel()
            self.countdown = None
            self.cancel()

    def cancel(self):
        if self.recording:
            self.recorder.cancel()
        if self.panel:
            self.panel.close()
            self.panel = None
        if self.frame:
            self.frame.close()
            self.frame = None
        self.tick.stop()
        self.app.set_recording(False)

    def _on_finished(self, path: str):
        self.app.set_recording(False)
        if self.frame:
            self.frame.close()
            self.frame = None
        if self.mode == "gif":
            self._export_gif(Path(path))
        else:
            self.app.hud.hide()
            self.app.add_media(Path(path), "video")

    def _export_gif(self, src: Path):
        dst = new_capture_path("gif")
        self.job = FFJob(gif_args(src), dst, media_duration(src))
        hud = self.app.hud
        hud.progress("Creating GIF…", 0.0)
        self.job.progress.connect(lambda v: hud.progress("Creating GIF…", v))

        def done(p):
            src.unlink(missing_ok=True)
            hud.hide()
            self.job = None
            self.app.add_media(Path(p), "gif")

        def failed(msg):
            self.job = None
            hud.hide()
            if msg != "cancelled":
                self.app.error("Could not create the GIF", msg)

        self.job.finished.connect(done)
        self.job.failed.connect(failed)
        hud.on_cancel = lambda: self.job and self.job.cancel()
        self.job.start()

    def _on_failed(self, msg: str):
        self.tick.stop()
        self.app.set_recording(False)
        self.app.hud.hide()
        if self.frame:
            self.frame.close()
            self.frame = None
        self.app.error("Recording failed", msg)


# ---------------------------------------------------------------- trimmer

class TrimBar(QWidget):
    changed = Signal(float, float)
    seek = Signal(float)

    def __init__(self, duration: float, thumbs):
        super().__init__()
        self.duration = max(0.01, duration)
        self.start, self.end, self.pos = 0.0, self.duration, 0.0
        self.thumbs = [QPixmap.fromImage(t) for t in thumbs if not t.isNull()]
        self._drag: str | None = None
        self.setMinimumHeight(64)
        self.setMouseTracking(True)

    def _x(self, t):
        return 12 + (self.width() - 24) * t / self.duration

    def _t(self, x):
        return max(0.0, min(self.duration, (x - 12) / max(1, self.width() - 24) * self.duration))

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        strip = QRectF(12, 6, self.width() - 24, self.height() - 12)
        clip = QPainterPath()
        clip.addRoundedRect(strip, 6, 6)
        p.save()
        p.setClipPath(clip)
        p.fillRect(strip, QColor("#2A2A2F"))
        if self.thumbs:
            tw = strip.width() / len(self.thumbs)
            for i, t in enumerate(self.thumbs):
                p.drawPixmap(QRectF(strip.left() + i * tw, strip.top(), tw + 1, strip.height()), t,
                             QRectF(t.rect()))
        xs, xe = self._x(self.start), self._x(self.end)
        p.fillRect(QRectF(strip.left(), strip.top(), xs - strip.left(), strip.height()), QColor(0, 0, 0, 160))
        p.fillRect(QRectF(xe, strip.top(), strip.right() - xe, strip.height()), QColor(0, 0, 0, 160))
        p.restore()
        sel = QRectF(xs, strip.top(), xe - xs, strip.height())
        p.setPen(QPen(QColor(icons.PY_YELLOW), 3))
        p.setBrush(Qt.NoBrush)
        p.drawRoundedRect(sel, 5, 5)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(icons.PY_YELLOW))
        for x in (xs, xe):
            p.drawRoundedRect(QRectF(x - 5, strip.top(), 10, strip.height()), 3, 3)
        xp = self._x(self.pos)
        p.setBrush(QColor("white"))
        p.drawRoundedRect(QRectF(xp - 1.5, 0, 3, self.height()), 1.5, 1.5)

    def mousePressEvent(self, e):
        x = e.position().x()
        if abs(x - self._x(self.start)) < 12:
            self._drag = "start"
        elif abs(x - self._x(self.end)) < 12:
            self._drag = "end"
        else:
            self._drag = "pos"
            self.seek.emit(self._t(x))

    def mouseMoveEvent(self, e):
        x = e.position().x()
        near = abs(x - self._x(self.start)) < 12 or abs(x - self._x(self.end)) < 12
        self.setCursor(Qt.SizeHorCursor if near or self._drag in ("start", "end") else Qt.ArrowCursor)
        if not self._drag:
            return
        t = self._t(x)
        if self._drag == "start":
            self.start = min(t, self.end - 0.1)
            self.seek.emit(self.start)
        elif self._drag == "end":
            self.end = max(t, self.start + 0.1)
            self.seek.emit(self.end)
        else:
            self.seek.emit(t)
        self.changed.emit(self.start, self.end)
        self.update()

    def mouseReleaseEvent(self, _):
        self._drag = None

    def set_pos(self, t):
        self.pos = t
        self.update()


class TrimDialog(QDialog):
    """Preview + film-strip trimmer. Emits trimmed(start, end) on Trim."""

    trimmed = Signal(float, float)

    def __init__(self, path: Path):
        super().__init__(None)
        self.setWindowTitle("PyShot — Trim")
        self.setStyleSheet(DARK_QSS + "QDialog { background: #1C1C20; }")
        self.path = Path(path)
        self.is_gif = self.path.suffix.lower() == ".gif"
        self.duration = media_duration(self.path)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 14, 14, 14)
        self.player = None
        self.movie = None
        if self.is_gif:
            self.view = QLabel()
            self.view.setAlignment(Qt.AlignCenter)
            self.movie = QMovie(str(self.path))
            self.movie.setCacheMode(QMovie.CacheAll)
            self.view.setMovie(self.movie)
            self.movie.frameChanged.connect(self._gif_frame)
            lay.addWidget(self.view, 1)
        else:
            from PySide6.QtMultimedia import QMediaPlayer
            from PySide6.QtMultimediaWidgets import QVideoWidget
            from PySide6.QtCore import QUrl
            self.view = QVideoWidget()
            self.player = QMediaPlayer(self)
            self.player.setVideoOutput(self.view)
            self.player.setSource(QUrl.fromLocalFile(str(self.path)))
            self.player.positionChanged.connect(self._video_pos)
            lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.play_btn = QToolButton()
        self.play_btn.setIcon(icons.icon("play", "#FFFFFF", 18))
        self.play_btn.setFixedSize(36, 36)
        self.play_btn.clicked.connect(self.toggle)
        row.addWidget(self.play_btn)
        self.bar = TrimBar(self.duration, filmstrip(self.path))
        self.bar.seek.connect(self.seek)
        self.bar.changed.connect(self._update_label)
        row.addWidget(self.bar, 1)
        col = QVBoxLayout()
        trim = QPushButton("Trim")
        trim.setObjectName("primary")
        trim.clicked.connect(self._trim)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        col.addWidget(trim)
        col.addWidget(cancel)
        row.addLayout(col)
        lay.addLayout(row)
        self.label = QLabel()
        self.label.setStyleSheet("color: rgba(255,255,255,0.6);")
        lay.addWidget(self.label)
        self._update_label(0, self.duration)
        self.resize(860, 600)
        if self.movie:
            self.movie.start()
            self.movie.setPaused(True)

    def _update_label(self, s, e):
        self.label.setText(f"Keep {s:.1f}s → {e:.1f}s  ({e - s:.1f}s of {self.duration:.1f}s)")

    def playing(self) -> bool:
        if self.player:
            from PySide6.QtMultimedia import QMediaPlayer
            return self.player.playbackState() == QMediaPlayer.PlayingState
        return self.movie.state() == QMovie.Running

    def toggle(self):
        if self.playing():
            self.player.pause() if self.player else self.movie.setPaused(True)
            self.play_btn.setIcon(icons.icon("play", "#FFFFFF", 18))
        else:
            if self.bar.pos >= self.bar.end - 0.05:
                self.seek(self.bar.start)
            self.player.play() if self.player else self.movie.setPaused(False)
            self.play_btn.setIcon(icons.icon("pause", "#FFFFFF", 18))

    def seek(self, t: float):
        if self.player:
            self.player.setPosition(int(t * 1000))
        elif self.movie and self.movie.frameCount() > 0:
            self.movie.jumpToFrame(int(t / self.duration * (self.movie.frameCount() - 1)))
        self.bar.set_pos(t)

    def _video_pos(self, ms):
        t = ms / 1000
        self.bar.set_pos(t)
        if t >= self.bar.end and self.playing():
            self.toggle()

    def _gif_frame(self, n):
        if self.movie.frameCount() > 1:
            t = n / (self.movie.frameCount() - 1) * self.duration
            self.bar.set_pos(t)
            if t >= self.bar.end and self.playing():
                self.toggle()

    def _trim(self):
        if self.player:
            self.player.stop()
        if self.bar.start <= 0.05 and self.bar.end >= self.duration - 0.05:
            self.reject()
            return
        self.trimmed.emit(self.bar.start, self.bar.end)
        self.accept()
