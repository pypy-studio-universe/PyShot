"""Google Drive: sign in, upload, list, edit and delete the captures you share.

PyShot asks only for the `drive.file` permission, so it can reach files it uploaded and nothing else.
You bring your own Google "Desktop app" client (docs/google-drive.md). The sign-in lives in the Keychain.

`Drive` does the blocking network work and is meant for background threads.
`DriveAccount` is the main-thread side: who is connected, and signals for the windows.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import mimetypes
import secrets
import socketserver
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib import error, parse, request

from PySide6.QtCore import QObject, Signal

from . import keychain
from .config import FOLDERS, folder_kind, human_size, settings
from .net import NETWORK_ERRORS, Body, Job, Problem, Task, network_problem, ssl_context

SCOPE = "https://www.googleapis.com/auth/drive.file"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3"
THUMB_HOSTS = (".googleusercontent.com", ".google.com")

FOLDER_MIME = "application/vnd.google-apps.folder"
TAG = "pyshot"                       # appProperties key that marks our folder and uploads
FIELDS = "id,name,mimeType,createdTime,modifiedTime,size,webViewLink,thumbnailLink,permissions(id,type)"
LINK_TYPES = ("anyone", "domain")    # permissions that let people in by link
CHUNK = 4 * 1024 * 1024              # must be a multiple of 256 KB
MAX_THUMB_SOURCE = 12 * 1024 * 1024
SIGN_IN_SECONDS = 300
RETRY = (429, 500, 502, 503, 504)
RETRY_REASONS = {"userRateLimitExceeded", "rateLimitExceeded"}
BACKOFF = 1.0
PATIENCE = 120                       # seconds an upload waits for the network to come back
CHECK_SPACE_FROM = 5 * 1000 * 1000   # smaller files just try; Google says so if the Drive is full
BUNDLED_CLIENT = Path(__file__).with_name("google_client.json")   # optional, ships with a build of PyShot


class DriveError(Problem):
    pass


class SignInNeeded(DriveError):
    """The saved Google sign-in is missing, expired or was revoked."""

    def __init__(self, message: str, status: int = 0, reason: str = ""):
        super().__init__(message, status, reason, kind="signin")


@dataclass
class DriveFile:
    id: str
    name: str
    mime: str
    link: str = ""
    size: int = 0
    created: datetime | None = None
    modified: str = ""
    thumb: str = ""
    public: bool = False

    @property
    def is_image(self) -> bool:
        """Something the Markup editor can open (a GIF would lose its animation)."""
        return self.mime.startswith("image/") and self.mime != "image/gif"

    @classmethod
    def from_api(cls, d: dict) -> "DriveFile":
        try:
            created = datetime.fromisoformat(d.get("createdTime", "").replace("Z", "+00:00")).astimezone()
        except ValueError:
            created = None
        return cls(id=d["id"], name=d.get("name", ""), mime=d.get("mimeType", ""), link=d.get("webViewLink", ""),
                   size=int(d.get("size") or 0), created=created, modified=d.get("modifiedTime", ""),
                   thumb=d.get("thumbnailLink", ""),
                   public=any(p.get("type") in LINK_TYPES for p in d.get("permissions", [])))


# ---------------------------------------------------------------- HTTP

class _SafeRedirect(request.HTTPRedirectHandler):
    """Follow redirects, but never carry the access token to another host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and parse.urlsplit(newurl).netloc != parse.urlsplit(req.full_url).netloc:
            new.remove_header("Authorization")
        return new


@dataclass
class Reply:
    status: int
    headers: object
    body: bytes

    def json(self) -> dict:
        try:
            return json.loads(self.body or b"{}")
        except ValueError as exc:
            raise DriveError("Google sent a reply PyShot could not read.", self.status) from exc


def explain(status: int, body: bytes) -> DriveError:
    """Turn a Google error reply into one sentence that says what to do."""
    message, reason = "", ""
    try:
        err = json.loads(body).get("error", {})
        if isinstance(err, dict):
            message = err.get("message", "")
            reasons = [e.get("reason", "") for e in [*err.get("errors", []), *err.get("details", [])]]
            reason = next((r for r in reasons if r), "")
    except (ValueError, AttributeError, TypeError):
        pass
    known = {
        "storageQuotaExceeded": "Your Google Drive is full.",
        "accessNotConfigured": "The Google Drive API is turned off for your Google Cloud project. "
                               "Turn it on there, wait a minute, then try again.",
        "insufficientFilePermissions": "Your Google account is not allowed to change this file.",
        "notFound": "This file is no longer in your Google Drive.",
    }
    known["SERVICE_DISABLED"] = known["accessNotConfigured"]
    if reason in RETRY_REASONS or status == 429:
        text = "Google Drive is busy. Try again in a minute."
    elif status >= 500:
        text = "Google Drive has a problem right now. Try again in a minute."
    else:
        text = known.get(reason) or message or f"Google Drive answered with error {status}."
    return DriveError(text, status, reason, kind="full" if reason == "storageQuotaExceeded" else "other")


# ---------------------------------------------------------------- Drive

class Drive:
    """Blocking Google Drive client. Safe to share between background threads."""

    def __init__(self, client_id: str = "", store=keychain, client_secret: str | None = None):
        self.client_id = client_id
        self.client_secret = client_secret    # None: it is in the store
        self.store = store
        self._opener = None
        self._token, self._expires = "", 0.0
        self._folders: dict[str, str] = {}     # path -> id
        self._auth_lock = threading.RLock()
        self._folder_lock = threading.Lock()

    # ------------------------------------------------------------ requests
    def _send(self, method: str, url: str, data: bytes | Body | None = None, headers: dict | None = None,
              ok: tuple[int, ...] = ()) -> Reply:
        """One request, no retries. Statuses in `ok` are returned instead of raised."""
        if self._opener is None:
            self._opener = request.build_opener(request.HTTPSHandler(context=ssl_context()), _SafeRedirect())
        req = request.Request(url, data=data, method=method, headers={"User-Agent": "PyShot", **(headers or {})})
        try:
            with self._opener.open(req, timeout=30) as resp:
                return Reply(resp.status, resp.headers, resp.read())
        except error.HTTPError as exc:
            with exc:
                body = exc.read()
            if exc.code in ok:
                return Reply(exc.code, exc.headers, body)
            raise explain(exc.code, body) from exc
        except NETWORK_ERRORS as exc:
            p = network_problem(exc, "Google Drive")
            raise DriveError(str(p), kind=p.kind) from exc

    def _call(self, method: str, url: str, params: dict | None = None, body: dict | None = None,
              headers: dict | None = None, ok: tuple[int, ...] = (), repeatable: bool = True) -> Reply:
        """An authorised API call that renews the sign-in once and waits out short outages.

        `repeatable`: sending it twice does no harm, so it is also retried when the reply got lost."""
        if params:
            url += "?" + parse.urlencode(params)
        head = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json; charset=UTF-8"
        renewed = False
        attempt = 0
        while True:
            head["Authorization"] = f"Bearer {self.access_token(force=False)}"
            try:
                return self._send(method, url, data, head, ok)
            except DriveError as exc:
                if exc.status == 401 and not renewed:
                    renewed = True
                    self.access_token(force=True)
                    continue
                if exc.status == 401:
                    raise SignInNeeded("Google no longer accepts PyShot's sign-in. Connect Google Drive again "
                                       "in Preferences → Cloud.", 401) from exc
                lost = repeatable and exc.kind in ("offline", "weak") and attempt < 2
                if lost or (exc.status in RETRY or exc.reason in RETRY_REASONS) and attempt < 3:
                    time.sleep(BACKOFF * 2 ** attempt)
                    attempt += 1
                    continue
                raise

    # ------------------------------------------------------------ sign in
    def _token_request(self, form: dict) -> dict:
        form = {"client_id": self.client_id, **form}
        secret = self.store.load("client-secret") if self.client_secret is None else self.client_secret
        if secret:
            form["client_secret"] = secret
        reply = self._send("POST", TOKEN_URL, parse.urlencode(form).encode(),
                           {"Content-Type": "application/x-www-form-urlencoded"}, ok=(400, 401, 403))
        data = reply.json()
        if reply.status == 200 and data.get("access_token"):
            return data
        code = data.get("error", "")
        if code == "invalid_grant":
            raise SignInNeeded("Your Google sign-in has expired. Connect Google Drive again in "
                               "Preferences → Cloud.", reply.status, code)
        if code in ("invalid_client", "unauthorized_client"):
            raise DriveError("Google does not accept this client file. Create a new Desktop app client in the "
                             "Google Cloud console and choose its file in Preferences → Cloud.", reply.status, code)
        raise DriveError(f"Google refused the sign-in: {data.get('error_description') or code or reply.status}",
                         reply.status, code)

    def access_token(self, force: bool = False) -> str:
        with self._auth_lock:
            if force:
                self._token = ""
            if not self._token or time.time() > self._expires - 60:
                refresh = self.store.load("refresh-token")
                if not refresh or not self.client_id:
                    raise SignInNeeded("Connect Google Drive in Preferences → Cloud first.")
                self._keep(self._token_request({"grant_type": "refresh_token", "refresh_token": refresh}))
            return self._token

    def _keep(self, data: dict):
        self._token = data["access_token"]
        self._expires = time.time() + int(data.get("expires_in", 3600))

    def connect(self, open_url, job: Job) -> str:
        """Sign in through the user's browser. Returns the account's email address."""
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(24)
        with _CodeServer(state) as server:
            redirect = f"http://127.0.0.1:{server.server_address[1]}"
            open_url(AUTH_URL + "?" + parse.urlencode({
                "client_id": self.client_id, "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
                "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
                "access_type": "offline", "prompt": "consent select_account"}))
            code = server.wait(job)
        data = self._token_request({"grant_type": "authorization_code", "code": code, "code_verifier": verifier,
                                    "redirect_uri": redirect})
        if SCOPE not in data.get("scope", SCOPE).split():
            raise DriveError("Google Drive access was not ticked on Google's page. Connect again and allow it.")
        if not data.get("refresh_token"):
            raise DriveError("Google did not send a lasting sign-in. Try connecting again.")
        with self._auth_lock:
            self._keep(data)
            try:
                about = self._send("GET", f"{API}/about?fields=user(emailAddress)",
                                   headers={"Authorization": f"Bearer {self._token}"}).json()
                self.store.save("refresh-token", data["refresh_token"])
            except Exception:
                self._token = ""
                raise
        self._folders = {}
        return about.get("user", {}).get("emailAddress") or "your Google account"

    def disconnect(self) -> None:
        """Forget the sign-in here, and ask Google to cancel it."""
        refresh = self.store.load("refresh-token")
        self.store.delete("refresh-token")
        self._token, self._folders = "", {}
        if refresh:
            try:
                self._send("POST", REVOKE_URL, parse.urlencode({"token": refresh}).encode(),
                           {"Content-Type": "application/x-www-form-urlencoded"})
            except DriveError as exc:
                if exc.status != 400:       # 400: Google had already cancelled it
                    raise DriveError("PyShot is signed out on this Mac, but could not tell Google. You can remove "
                                     "PyShot at myaccount.google.com/connections.") from exc

    # ------------------------------------------------------------ files
    def folder(self, path: str) -> str:
        """The id of a folder in My Drive such as 'py-shot/screenshot/images'; made if it does not exist.

        PyShot finds its folders by a tag, so they can be renamed or moved in Drive."""
        with self._folder_lock:
            known = self._folders.get(path)
            if known:
                r = self._call("GET", f"{API}/files/{known}", {"fields": "id,trashed"}, ok=(404,))
                if r.status == 200 and not r.json().get("trashed"):
                    return known
                self._folders.clear()
            return self._find_or_make(path)

    def _find_or_make(self, path: str) -> str:
        if path not in self._folders:
            q = (f"mimeType = '{FOLDER_MIME}' and trashed = false and "
                 f"appProperties has {{ key='{TAG}' and value='folder:{path}' }}")
            found = self._call("GET", f"{API}/files", {"q": q, "fields": "files(id)", "pageSize": 1}).json()
            if found.get("files"):
                self._folders[path] = found["files"][0]["id"]
            else:
                parent, _, name = path.rpartition("/")
                meta = {"name": name, "mimeType": FOLDER_MIME, "appProperties": {TAG: f"folder:{path}"}}
                if parent:
                    meta["parents"] = [self._find_or_make(parent)]
                self._folders[path] = self._call("POST", f"{API}/files", {"fields": "id"}, meta,
                                                 repeatable=False).json()["id"]
        return self._folders[path]

    def free_space(self) -> int | None:
        """Bytes left in the account's storage; None if Google sets no limit."""
        quota = self._call("GET", f"{API}/about", {"fields": "storageQuota(limit,usage)"}).json().get("storageQuota", {})
        if "limit" not in quota:
            return None
        return max(0, int(quota["limit"]) - int(quota.get("usage", 0)))

    def upload(self, path: Path, job: Job | None = None) -> DriveFile:
        path = Path(path)
        return self._transfer("POST", f"{UPLOAD}/files", lambda: {
            "name": path.name, "parents": [self.folder(FOLDERS[folder_kind(path)])], "appProperties": {TAG: "capture"}}, path, job or Job())

    def replace(self, file_id: str, path: Path, job: Job | None = None) -> DriveFile:
        """Swap a file's content. Its id, name and link stay the same."""
        return self._transfer("PATCH", f"{UPLOAD}/files/{file_id}", dict, Path(path), job or Job())

    def _transfer(self, method: str, url: str, meta, path: Path, job: Job) -> DriveFile:
        size = path.stat().st_size
        if not size:
            raise DriveError("This capture is empty, so there is nothing to upload.")
        job.begin("uploading")
        if size >= CHECK_SPACE_FROM:          # do not send a long recording only to hear that it does not fit
            free = self.free_space()
            if free is not None and free < size:
                raise self._no_room(size, free)
        job.check()
        try:
            return self._resumable(method, url, meta(), path, size, job)
        except DriveError as exc:
            if exc.kind != "full":
                raise
            try:
                free = self.free_space()
            except DriveError:
                free = None
            raise self._no_room(size, free) from exc

    @staticmethod
    def _no_room(size: int, free: int | None) -> DriveError:
        left = "" if free is None else f", and your Google Drive has {human_size(free) if free else 'nothing'} left"
        return DriveError(f"This capture needs {human_size(size)}{left}. Gmail and Google Photos use the same "
                          "storage.", 403, "storageQuotaExceeded", kind="full")

    def _resumable(self, method: str, url: str, meta: dict, path: Path, size: int, job: Job) -> DriveFile:
        """Upload in pieces. After a dropped connection, ask Google what arrived and go on from there."""
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        start = self._call(method, url, {"uploadType": "resumable", "fields": FIELDS}, meta,
                           {"X-Upload-Content-Type": ctype, "X-Upload-Content-Length": str(size)})
        session = start.headers.get("Location")
        if not session:
            raise DriveError("Google Drive did not start the upload. Try again.")
        sent, failures, ask, lost_at = 0, 0, False, 0.0
        with path.open("rb") as fh:
            while True:
                job.check()
                if ask:                       # after a failure: how much did Google get?
                    chunk, span = b"", f"bytes */{size}"
                else:
                    fh.seek(sent)
                    chunk = fh.read(CHUNK)
                    span = f"bytes {sent}-{sent + len(chunk) - 1}/{size}"
                try:
                    r = self._send("PUT", session, Body(chunk, job, sent, size) if chunk else b"", {
                        "Authorization": f"Bearer {self.access_token()}", "Content-Range": span,
                        "Content-Type": ctype, "Content-Length": str(len(chunk))}, ok=(308,))
                except DriveError as exc:
                    network = exc.kind in ("offline", "weak")
                    if not network and exc.status not in RETRY:
                        raise
                    lost_at = lost_at or time.monotonic()
                    if time.monotonic() - lost_at > PATIENCE:
                        raise
                    job.wait(min(BACKOFF * 2 ** failures, 10))
                    failures += 1
                    ask = True
                    continue
                if r.status in (200, 201):
                    job.begin("finishing")
                    return DriveFile.from_api(r.json())
                got = r.headers.get("Range", "")
                now = int(got.rsplit("-", 1)[1]) + 1 if "-" in got else 0
                if now > sent:
                    failures, lost_at = 0, 0.0
                elif not ask:                 # accepted, yet nothing stored: do not loop for ever
                    failures += 1
                    if failures > 4:
                        raise DriveError("Google Drive stopped accepting the upload. Try again.", kind="weak")
                sent, ask = now, False

    def list(self, page: str = "") -> tuple[list[DriveFile], str]:
        """Captures PyShot uploaded, newest first, and the token for the next page ('' at the end)."""
        params = {"q": f"trashed = false and appProperties has {{ key='{TAG}' and value='capture' }}",
                  "orderBy": "createdTime desc", "pageSize": 50, "fields": f"nextPageToken,files({FIELDS})"}
        if page:
            params["pageToken"] = page
        data = self._call("GET", f"{API}/files", params).json()
        return [DriveFile.from_api(f) for f in data.get("files", [])], data.get("nextPageToken", "")

    def rename(self, file_id: str, name: str) -> DriveFile:
        return DriveFile.from_api(self._call("PATCH", f"{API}/files/{file_id}", {"fields": FIELDS},
                                             {"name": name}).json())

    def set_public(self, file_id: str, on: bool) -> None:
        """Turn 'anyone with the link can view' on or off."""
        url = f"{API}/files/{file_id}/permissions"
        if on:
            self._call("POST", url, {"fields": "id"}, {"role": "reader", "type": "anyone"})
            return
        perms = self._call("GET", url, {"fields": "permissions(id,type)"}).json().get("permissions", [])
        for p in perms:
            if p.get("type") in LINK_TYPES:
                self._call("DELETE", f"{url}/{p['id']}", ok=(404,))

    def trash(self, file_id: str) -> None:
        """Delete: a trashed file can still be opened by link, so the link is turned off first."""
        try:
            self.set_public(file_id, False)
        except SignInNeeded:
            raise
        except DriveError as exc:
            if exc.status == 404:
                return                        # already gone
            raise DriveError(f"The link could not be turned off, so the file was not deleted. {exc}",
                             exc.status, exc.reason) from exc
        self._call("PATCH", f"{API}/files/{file_id}", {"fields": "id"}, {"trashed": True}, ok=(404,))

    def download(self, file_id: str) -> bytes:
        return self._call("GET", f"{API}/files/{file_id}", {"alt": "media"}).body

    def thumbnail(self, f: DriveFile) -> bytes:
        """Google's thumbnail, or the image itself while Google is still making one."""
        host = parse.urlsplit(f.thumb).hostname or ""
        if f.thumb and host.endswith(THUMB_HOSTS):
            try:
                r = self._send("GET", f.thumb, headers={"Authorization": f"Bearer {self.access_token()}"})
                if (r.headers.get("Content-Type") or "").startswith("image/"):
                    return r.body
            except DriveError:
                pass                          # fall back to the file itself
        if f.mime.startswith("image/") and f.size <= MAX_THUMB_SOURCE:
            return self.download(f.id)
        return b""


# ---------------------------------------------------------------- browser sign-in

class _CodeServer(ThreadingHTTPServer):
    """Listens on this Mac only, for the one redirect Google sends at the end of the sign-in."""

    daemon_threads = True

    def __init__(self, state: str):
        super().__init__(("127.0.0.1", 0), _CodeHandler)
        self.state = state
        self.result: dict | None = None
        self.arrived = threading.Event()
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)      # HTTPServer would look up a host name, which can be slow
        self.server_name, self.server_port = self.server_address[:2]

    def wait(self, job: Job) -> str:
        deadline = time.monotonic() + SIGN_IN_SECONDS
        while not self.arrived.wait(0.1):
            job.check()
            if time.monotonic() > deadline:
                raise DriveError("The Google sign-in took too long. Try connecting again.")
        time.sleep(0.2)                       # let the browser finish loading the page
        if "code" in self.result:
            return self.result["code"]
        if self.result.get("error") == "access_denied":
            raise DriveError("Google Drive was not connected, because access was not allowed on Google's page.")
        raise DriveError(f"Google could not finish the sign-in ({self.result.get('error', 'no code')}).")

    def __exit__(self, *exc):
        self.shutdown()
        super().__exit__(*exc)


class _CodeHandler(BaseHTTPRequestHandler):
    timeout = 10                              # browsers open spare connections and leave them idle

    def do_GET(self):
        query = {k: v[0] for k, v in parse.parse_qs(parse.urlsplit(self.path).query).items()}
        valid = secrets.compare_digest(query.get("state", "").encode(), self.server.state.encode())
        if not valid or not ("code" in query or "error" in query):
            self.send_error(404)
            return
        good = "code" in query
        title = "Back to PyShot" if good else "PyShot was not connected"
        text = ("Google has signed you in. PyShot is finishing the connection, and you can close this tab."
                if good else "You can close this tab and try again from PyShot.")
        page = ("<!doctype html><meta charset=utf-8><title>PyShot</title><style>body{font:17px -apple-system,"
                "sans-serif;display:grid;place-content:center;height:90vh;text-align:center;color-scheme:light "
                f"dark}}</style><h1>{html.escape(title)}</h1><p>{html.escape(text)}</p>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(page)
        if not self.server.arrived.is_set():
            self.server.result = query
            self.server.arrived.set()

    def log_message(self, *_):
        pass                                  # the request line holds the sign-in code


def read_client_file(path: Path) -> tuple[str, str]:
    """(client id, client secret) from the JSON that the Google Cloud console offers for download."""
    try:
        data = json.loads(Path(path).read_text())
        kind = data if isinstance(data, dict) else {}
    except (OSError, ValueError) as exc:
        raise DriveError("PyShot could not read that file. Choose the JSON file you downloaded from the "
                         "Google Cloud console.") from exc
    if "web" in kind:
        raise DriveError("This client is for a website. In the Google Cloud console, create an OAuth client "
                         "with the type “Desktop app” and use its file.")
    client = kind.get("installed")
    if not isinstance(client, dict) or not client.get("client_id"):
        raise DriveError("That file is not a Google “Desktop app” client.")
    return client["client_id"], client.get("client_secret", "")


# ---------------------------------------------------------------- main-thread side

class DriveAccount(QObject):
    """Who is connected. Lives on the main thread; windows listen to `changed`."""

    changed = Signal()
    failed = Signal(str)
    connected_now = Signal()
    not_connected = Signal()                  # a sign-in ended without an account

    def __init__(self, store=keychain):
        super().__init__()
        self.s = settings()
        self.store = store
        self._signing_in: Task | None = None
        self.drive = self._make_drive()

    def _make_drive(self) -> Drive:
        """The user's own client if they chose one, else the client that came with this build of PyShot."""
        own = self.s.get("gdrive/client_id") or ""
        if not own and BUNDLED_CLIENT.exists():
            try:
                return self._bundled_drive()
            except DriveError:
                pass
        return Drive(own, self.store)

    def _bundled_drive(self) -> Drive:
        client_id, secret = read_client_file(BUNDLED_CLIENT)
        return Drive(client_id, self.store, secret)

    @property
    def can_sign_in(self) -> bool:
        return bool(self.drive.client_id)

    @property
    def bundled(self) -> bool:
        return self.can_sign_in and not self.s.get("gdrive/client_id")

    @property
    def email(self) -> str:
        return self.s.get("gdrive/email") or ""

    @property
    def connected(self) -> bool:
        return bool(self.email and self.drive.client_id)

    @property
    def connecting(self) -> bool:
        return self._signing_in is not None

    def task(self, fn) -> Task:
        """Run `fn(drive, task)` in the background; an expired sign-in also updates the account."""
        t = Task(lambda task: fn(self.drive, task))
        t.failed.connect(lambda _msg: t.kind == "signin" and self._set_email(""))
        return t

    def _set_email(self, email: str):
        self.s.set("gdrive/email", email)
        self.changed.emit()

    def use_client_file(self, path: Path) -> None:
        client_id, secret = read_client_file(path)
        if client_id != self.drive.client_id:      # a sign-in belongs to the client that made it
            self.store.delete("refresh-token")
            self.s.set("gdrive/email", "")
        self.store.save("client-secret", secret) if secret else self.store.delete("client-secret")
        self.s.set("gdrive/client_id", client_id)
        self.drive = self._make_drive()
        self.changed.emit()

    def connect_account(self, open_url) -> None:
        if self.connecting:
            return
        t = self._signing_in = Task(lambda task: self.drive.connect(task.open_url.emit, task))
        t.open_url.connect(open_url)

        def done(email):
            self._signing_in = None
            self._set_email(email)
            self.connected_now.emit()

        def failed(msg):
            self._signing_in = None
            self.changed.emit()
            self.not_connected.emit()
            if t.kind != "cancelled":
                self.failed.emit(msg)
        t.done.connect(done)
        t.failed.connect(failed)
        t.start()
        self.changed.emit()

    def cancel_connect(self) -> None:
        if self._signing_in is not None:
            self._signing_in.cancel()

    def disconnect_account(self) -> None:
        t = Task(lambda _task: self.drive.disconnect())
        t.failed.connect(self.failed)
        t.start()
        self._set_email("")


_account: DriveAccount | None = None


def account() -> DriveAccount:
    global _account
    if _account is None:
        _account = DriveAccount()
    return _account
