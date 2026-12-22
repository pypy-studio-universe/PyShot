"""Upload a capture and get a shareable link back.

Two places to upload to, chosen in Preferences → Cloud: the user's Google Drive (gdrive.py), or their
own server (one that accepts a multipart POST and returns the URL as text or JSON).
"""
from __future__ import annotations

import json
import mimetypes
import uuid
from pathlib import Path
from urllib import error, request

from . import gdrive, optimize
from .config import human_size, settings
from .net import NETWORK_ERRORS, Body, Cancelled, Problem, Task, network_problem, ssl_context


def provider() -> str:
    """'gdrive' or 'server'. Before anyone chooses, a server that is already set up wins."""
    chosen = settings().get("cloud/provider")
    if chosen in ("gdrive", "server"):
        return chosen
    return "server" if (settings().get("cloud/url") or "").strip() else "gdrive"


def configured() -> bool:
    if provider() == "gdrive":
        return gdrive.account().connected
    return bool((settings().get("cloud/url") or "").strip())


def upload_task(path: Path, smallest: bool = False) -> Task:
    """Upload `path`. The task's `done` carries the link. `smallest` overrides the optimize settings."""
    s = settings()
    path = Path(path)
    level = "small" if smallest else optimize.level_for(path, s.get("optimize/images"), s.get("optimize/videos"))
    if provider() == "gdrive":
        public = s.get("gdrive/link_access") == "anyone"
        return gdrive.account().task(lambda drive, task: _to_drive(drive, task, path, level, public))
    target = {k: s.get(f"cloud/{k}") or "" for k in ("url", "field", "json_key")}
    return Task(lambda task: _to_server(task, path, level, target, _headers()))


def _to_drive(drive: gdrive.Drive, task: Task, path: Path, level: str, public: bool) -> str:
    with optimize.prepared(path, level, task) as ready:
        task.saved = ready.saved
        f = drive.upload(ready.path, task)
    try:
        task.check()
        if public:
            try:
                drive.set_public(f.id, True)
            except gdrive.DriveError as exc:
                task.warning = ("The capture is in your Google Drive, but its link is not public yet, so only you can "
                                f"open it. {exc}")
        task.check()
    except Cancelled:                         # cancelled at the last moment: leave nothing behind
        try:
            drive.trash(f.id)
        except gdrive.DriveError as exc:
            raise gdrive.DriveError("You cancelled the upload, but the capture had already reached your Google Drive and "
                                    f"PyShot could not remove it. Delete it in Google Drive Uploads. {exc}") from exc
        raise
    return f.link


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


def _to_server(task: Task, path: Path, level: str, target: dict, headers: dict) -> str:
    with optimize.prepared(path, level, task) as ready:
        task.saved = ready.saved
        name, data = ready.path.name, ready.path.read_bytes()
    boundary = uuid.uuid4().hex
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{target['field'] or 'file'}\"; "
            f"filename=\"{name}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
    body = head + data + f"\r\n--{boundary}--\r\n".encode()
    task.begin("uploading")
    try:
        req = request.Request(target["url"].strip(), data=Body(body, task), method="POST")
    except ValueError as exc:
        raise Problem("The upload URL in Preferences → Cloud is not a valid web address.") from exc
    for k, v in {"Content-Type": f"multipart/form-data; boundary={boundary}", "Content-Length": str(len(body)),
                 "User-Agent": "PyShot", **headers}.items():
        req.add_header(k, v)
    try:
        with request.urlopen(req, timeout=60, context=ssl_context()) as resp:
            text = resp.read().decode(errors="ignore")
    except error.HTTPError as exc:
        if exc.code == 507:
            raise Problem("Your server says its storage is full.", 507, kind="full") from exc
        if exc.code == 413:
            raise Problem(f"Your server does not accept files as big as {human_size(len(data))}.", 413,
                          kind="too_big") from exc
        raise Problem(f"Your server answered {exc.code} {exc.reason}", exc.code) from exc
    except NETWORK_ERRORS as exc:
        raise network_problem(exc, "your server") from exc
    link = extract_link(text, target["json_key"])
    if not link.startswith(("http://", "https://")):
        raise Problem(f"The upload worked, but there was no link in your server's reply: {text[:160]}")
    return link
