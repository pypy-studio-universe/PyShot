"""Upload a capture to *your own* endpoint and get a shareable link back.

PyShot ships with no upload host: set Preferences → Cloud → Upload URL (e.g. a self-hosted
uploader that accepts multipart POST and returns the URL as text or JSON).
"""
from __future__ import annotations

import json
import mimetypes
import uuid
from pathlib import Path
from urllib import error, request

from PySide6.QtCore import QThread, Signal

from .config import settings


def configured() -> bool:
    return bool((settings().get("cloud/url") or "").strip())


def _headers() -> dict[str, str]:
    out = {}
    for line in (settings().get("cloud/headers") or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def extract_link(body: str, key: str) -> str:
    body = body.strip()
    if key:
        try:
            data = json.loads(body)
            for part in key.split("."):
                data = data[int(part)] if isinstance(data, list) else data[part]
            return str(data).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            pass
    return body.splitlines()[0].strip() if body else ""


class Uploader(QThread):
    progress = Signal(float)
    done = Signal(str)
    failed = Signal(str)

    def __init__(self, path: Path):
        super().__init__()
        self.path = Path(path)

    def run(self):
        s = settings()
        url = (s.get("cloud/url") or "").strip()
        if not url:
            self.failed.emit("Set an upload URL in Preferences → Cloud first.")
            return
        field = s.get("cloud/field") or "file"
        boundary = uuid.uuid4().hex
        data = self.path.read_bytes()
        ctype = mimetypes.guess_type(self.path.name)[0] or "application/octet-stream"
        head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{field}\"; "
                f"filename=\"{self.path.name}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
        body = head + data + f"\r\n--{boundary}--\r\n".encode()
        req = request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
        req.add_header("User-Agent", "PyShot")
        for k, v in _headers().items():
            req.add_header(k, v)
        self.progress.emit(0.35)
        try:
            with request.urlopen(req, timeout=120) as resp:
                text = resp.read().decode(errors="ignore")
        except error.HTTPError as exc:
            self.failed.emit(f"Server answered {exc.code} {exc.reason}")
            return
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.progress.emit(1.0)
        link = extract_link(text, s.get("cloud/json_key") or "")
        if not link.startswith(("http://", "https://")):
            self.failed.emit(f"Upload worked but no link was found in the reply: {text[:160]}")
            return
        self.done.emit(link)
