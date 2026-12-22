"""What both upload targets share: background tasks, network problems in plain words, cancellable uploads."""
from __future__ import annotations

import errno
import http.client
import socket
import ssl
import threading
import time
from collections import deque
from pathlib import Path
from urllib import error

from PySide6.QtCore import QObject, Signal

STALLED_AFTER = 8.0                 # seconds without a byte leaving
SLOW_BYTES = 50 * 1000              # bytes per second
OFFLINE_ERRNOS = {errno.ENETUNREACH, errno.EHOSTUNREACH, errno.ENETDOWN, errno.EHOSTDOWN, errno.EADDRNOTAVAIL}


class Problem(Exception):
    """Something to tell the user. `kind` decides which ways out PyShot offers:

    offline | weak (network) | full (cloud storage) | too_big | signin | cancelled | other
    """

    def __init__(self, message: str, status: int = 0, reason: str = "", kind: str = "other"):
        super().__init__(message)
        self.status, self.reason, self.kind = status, reason, kind


class Cancelled(Problem):
    def __init__(self, message: str = "Cancelled."):
        super().__init__(message, kind="cancelled")


def network_problem(exc: Exception, where: str) -> Problem:
    """A failed connection, explained. `where` is who PyShot was talking to."""
    cause = exc.reason if isinstance(exc, error.URLError) and isinstance(exc.reason, Exception) else exc
    if isinstance(cause, ssl.SSLCertVerificationError):
        return Problem(f"PyShot could not make a secure connection to {where}. On a public Wi-Fi, open your browser "
                       "and sign in to the network first. Also check that your Mac's date is right.")
    if isinstance(cause, socket.gaierror) or getattr(cause, "errno", None) in OFFLINE_ERRNOS:
        return Problem(f"PyShot could not reach {where}. Check your internet connection.", kind="offline")
    return Problem(f"The connection to {where} is too slow or keeps dropping.", kind="weak")


NETWORK_ERRORS = (error.URLError, OSError, http.client.HTTPException)


def ssl_context() -> ssl.SSLContext:
    """Default certificates, or macOS's own bundle for Pythons that ship without any (python.org builds)."""
    ctx = ssl.create_default_context()
    if not ctx.cert_store_stats()["x509_ca"] and Path("/etc/ssl/cert.pem").exists():
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    return ctx


class Job:
    """What long work needs from whoever started it: progress, a way to stop, and patience."""

    def __init__(self):
        self.cancelled = threading.Event()
        self._moves: deque[tuple[float, int]] = deque()
        self._total = 0
        self._stage = ""

    def cancel(self):
        self.cancelled.set()

    def check(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def wait(self, seconds: float):
        if self.cancelled.wait(seconds):
            raise Cancelled()

    def begin(self, stage: str):
        """stage: optimizing | uploading | finishing"""
        self._stage = stage
        self._moves.clear()
        if stage == "uploading":
            self._moves.append((time.monotonic(), 0))
        self.report(0.0)

    def moved(self, sent: int, total: int):
        """`sent` bytes have left. Going backwards (a resumed upload) starts the speed measurement again."""
        now = time.monotonic()
        if self._moves and sent < self._moves[-1][1]:
            self._moves.clear()
        self._moves.append((now, sent))
        while len(self._moves) > 2 and now - self._moves[0][0] > 10:
            self._moves.popleft()
        self._total = total
        self.report(sent / total if total else 0.0)

    def report(self, fraction: float):
        pass

    @property
    def stage(self) -> str:
        """The stage, or stalled | slow when an upload is struggling. Safe to ask from any thread."""
        moves = list(self._moves)
        if self._stage != "uploading" or not moves:
            return self._stage
        now = time.monotonic()
        if now - moves[-1][0] > STALLED_AFTER:
            return "stalled"
        seconds, sent = now - moves[0][0], moves[-1][1] - moves[0][1]
        if seconds >= 5 and sent / seconds < SLOW_BYTES and self._total - moves[-1][1] > SLOW_BYTES * 5:
            return "slow"
        return "uploading"


class Body:
    """A request body that reports what has left and stops as soon as the job is cancelled."""

    def __init__(self, data: bytes, job: Job, done: int = 0, total: int = 0):
        self.data, self.job, self.done, self.total = memoryview(data), job, done, total or len(data)
        self.pos = 0

    def __len__(self):
        return len(self.data)

    def read(self, n: int = -1) -> bytes:
        self.job.check()
        if self.pos:
            self.job.moved(self.done + self.pos, self.total)
        end = len(self.data) if n is None or n < 0 else self.pos + n
        piece = bytes(self.data[self.pos:end])
        self.pos += len(piece)
        return piece


class Task(QObject, Job):
    """Runs `fn(task)` on a background thread; the signals arrive on the main thread."""

    done = Signal(object)
    failed = Signal(str)
    progress = Signal(float)
    open_url = Signal(str)
    _ended = Signal()
    _alive: set["Task"] = set()

    def __init__(self, fn):
        QObject.__init__(self)
        Job.__init__(self)
        self.fn = fn
        self.error: Exception | None = None
        self.warning = ""                    # it worked, but the user should know something
        self.saved = 0                       # percent that optimizing took off
        self._reported = 0.0
        self._ended.connect(self._release)

    @property
    def kind(self) -> str:
        return getattr(self.error, "kind", "other")

    def start(self) -> "Task":
        Task._alive.add(self)
        threading.Thread(target=self._run, daemon=True).start()
        return self

    def report(self, fraction: float):
        now = time.monotonic()
        if now - self._reported > 0.05 or fraction in (0.0, 1.0):
            self._reported = now
            self.progress.emit(fraction)

    def _run(self):
        try:
            try:
                result = self.fn(self)
            except Exception as exc:
                self.error = exc
                known = isinstance(exc, Problem) or getattr(exc, "for_user", False)
                self.failed.emit(str(exc) if known else f"Something went wrong: {exc}")
            else:
                self.done.emit(result)
            self._ended.emit()
        except RuntimeError:                  # the app quit while this was running
            pass

    def _release(self):
        Task._alive.discard(self)
