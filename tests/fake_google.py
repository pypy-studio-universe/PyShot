"""A small stand-in for Google sign-in and Drive v3, following the behaviour in Google's docs."""
import base64
import hashlib
import json
import re
import socketserver
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib import parse


class FakeGoogle(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server_address[1]}"
        self.files, self.sessions, self.codes = {}, {}, {}
        self.access, self.refresh = set(), set()
        self.log = []                   # (method, path) of every request
        self.fail = []                  # [(method, path regex, status, body)], each used once
        self.drop_chunk = 0             # store this many bytes of the next chunk, then answer 503
        self.no_sharing = False
        self.quota = None               # {"limit": "...", "usage": "..."}
        self.hang_up = 0                # drop this many connections without an answer
        self.slow = 0                   # seconds between 64 KB reads of an upload
        self.page_size = None
        self.clock = 0
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)      # skip HTTPServer's host name lookup: it can take 30 s
        self.server_name, self.server_port = self.server_address[:2]

    def approve(self, auth_url):
        """What the browser does once the user clicks Allow: returns the redirect URL."""
        q = {k: v[0] for k, v in parse.parse_qs(parse.urlsplit(auth_url).query).items()}
        assert q["client_id"] == "id-1.apps.googleusercontent.com" and q["response_type"] == "code"
        assert q["scope"] == "https://www.googleapis.com/auth/drive.file"
        assert q["code_challenge_method"] == "S256" and q["redirect_uri"].startswith("http://127.0.0.1:")
        code = uuid.uuid4().hex
        self.codes[code] = q
        return q["redirect_uri"] + "/?" + parse.urlencode({"state": q["state"], "code": code})

    def sign_in(self):
        """A session that is already connected."""
        self.refresh.add("r-1")
        return "r-1"

    def in_trash(self, f):
        """A file is in the trash when it, or a folder around it, was trashed."""
        return f["trashed"] or any(self.in_trash(self.files[p]) for p in f["parents"])

    def path(self, fid):
        f = self.files[fid]
        return "/".join([self.path(p) for p in f["parents"]] + [f["name"]])

    def opens_by_link(self, fid):
        """Can a stranger open the file? As in Drive, being in the trash does not stop them."""
        f = self.files.get(fid)
        return bool(f) and any(p["type"] == "anyone" for p in f["permissions"])


def public(f):
    return {k: v for k, v in f.items() if k not in ("data", "parents", "appProperties")}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        pass

    def reply(self, status, body=None, headers=None, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body if body is not None else {}).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def err(self, status, reason, message="nope"):
        self.reply(status, {"error": {"code": status, "message": message, "errors": [{"reason": reason}]}})

    def handle_any(self):
        g = self.server
        url = parse.urlsplit(self.path)
        q = {k: v[0] for k, v in parse.parse_qs(url.query).items()}
        m, path = self.command, url.path
        g.log.append((m, path))
        if g.hang_up:
            g.hang_up -= 1
            self.close_connection = True
            return self.connection.close()
        left, body = int(self.headers.get("Content-Length") or 0), b""
        while left:
            piece = self.rfile.read(min(left, 65536))
            if not piece:                   # the app stopped sending
                self.close_connection = True
                return
            body += piece
            left -= len(piece)
            time.sleep(g.slow)
        for rule in g.fail:
            if rule[0] == m and re.fullmatch(rule[1], path):
                g.fail.remove(rule)
                return self.reply(rule[2], rule[3])
        if path == "/token":
            return self.token({k: v[0] for k, v in parse.parse_qs(body.decode()).items()})
        if path == "/revoke":
            g.refresh.discard(parse.parse_qs(body.decode())["token"][0])
            g.access.clear()
            return self.reply(200)
        if self.headers.get("Authorization", "").removeprefix("Bearer ") not in g.access:
            return self.err(401, "authError")
        if path == "/drive/about":
            assert q.get("fields")
            return self.reply(200, {"user": {"emailAddress": "someone@example.com"}, "storageQuota": g.quota or {}})
        if path.startswith("/thumb/"):
            return self.reply(200, g.files[path[7:]]["data"], ctype="image/png")
        if path.startswith("/session/"):
            return self.chunk(path[9:], body)
        meta = json.loads(body) if body else {}
        if path.startswith("/upload/files"):
            assert q["uploadType"] == "resumable"
            size = int(self.headers["X-Upload-Content-Length"])
            if g.quota and int(g.quota["limit"]) - int(g.quota["usage"]) < size:
                return self.err(403, "storageQuotaExceeded")
            sid = uuid.uuid4().hex
            fid = path[14:]
            if fid and fid not in g.files:
                return self.err(404, "notFound")
            g.sessions[sid] = {"id": fid, "meta": meta, "data": b"", "type": self.headers["X-Upload-Content-Type"],
                               "size": size}
            return self.reply(200, {}, {"Location": f"{g.base}/session/{sid}"})
        if path == "/drive/files":
            return self.reply(200, public(self.create(meta, b""))) if m == "POST" else self.listing(q)
        fid, _, rest = path.removeprefix("/drive/files/").partition("/")
        f = g.files.get(fid)
        if f is None:
            return self.err(404, "notFound")
        if rest.startswith("permissions"):
            pid = rest[12:]
            if m == "POST":
                if g.no_sharing:
                    return self.err(403, "cannotShare", "Sharing is turned off by your administrator.")
                f["permissions"].append({"id": "anyoneWithLink", "type": meta["type"]})
                assert meta["role"] == "reader"
            elif m == "DELETE":
                f["permissions"] = [p for p in f["permissions"] if p["id"] != pid]
                self.send_response(204)
                return self.end_headers()
            return self.reply(200, {"permissions": f["permissions"]})
        if q.get("alt") == "media":
            return self.reply(200, f["data"], ctype=f["mimeType"])
        if m == "PATCH":
            f.update(meta)
            self.touch(f)
        return self.reply(200, {**public(f), "trashed": g.in_trash(f)})

    do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = handle_any

    def token(self, form):
        g = self.server
        if form.get("client_secret") != "secret-1":
            return self.reply(401, {"error": "invalid_client"})
        out = {"access_token": uuid.uuid4().hex, "expires_in": 3600, "scope": "https://www.googleapis.com/auth/drive.file"}
        if form["grant_type"] == "authorization_code":
            asked = g.codes.pop(form["code"], None)
            digest = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
            if not asked or asked["code_challenge"] != digest.decode() or asked["redirect_uri"] != form["redirect_uri"]:
                return self.reply(400, {"error": "invalid_grant"})
            out["refresh_token"] = uuid.uuid4().hex
            g.refresh.add(out["refresh_token"])
        elif form["refresh_token"] not in g.refresh:
            return self.reply(400, {"error": "invalid_grant"})
        g.access.add(out["access_token"])
        self.reply(200, out)

    def touch(self, f):
        self.server.clock += 1
        f["modifiedTime"] = f"2026-12-22T09:00:{self.server.clock % 60:02d}.000Z"

    def create(self, meta, data, ctype=None):
        g = self.server
        fid = "f" + uuid.uuid4().hex[:10]
        f = {"id": fid, "name": meta["name"], "mimeType": ctype or meta.get("mimeType"), "data": data, "trashed": False,
             "size": str(len(data)), "webViewLink": f"https://drive.google.com/file/d/{fid}/view",
             "parents": meta.get("parents", []), "appProperties": meta.get("appProperties", {}),
             "permissions": [{"id": "me", "type": "user"}], "thumbnailLink": f"{g.base}/thumb/{fid}"}
        self.touch(f)
        f["createdTime"] = f["modifiedTime"]
        g.files[fid] = f
        return f

    def chunk(self, sid, body):
        g = self.server
        s = g.sessions[sid]
        span = self.headers["Content-Range"]
        have = len(s["data"])
        if not span.startswith("bytes */"):
            start, end, size = map(int, re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", span).groups())
            assert start == have and end - start + 1 == len(body) and size == s["size"]
            assert end + 1 == size or len(body) % (256 * 1024) == 0
            if g.drop_chunk:
                s["data"] += body[:g.drop_chunk]
                g.drop_chunk = 0
                return self.err(503, "backendError")
            s["data"] += body
            have = len(s["data"])
        if have < s["size"]:
            return self.reply(308, {}, {"Range": f"bytes=0-{have - 1}"} if have else {})
        if s["id"]:
            f = g.files[s["id"]]
            f.update(s["meta"], data=s["data"], size=str(have), mimeType=s["type"])
            self.touch(f)
        else:
            f = self.create(s["meta"], s["data"], s["type"])
        self.reply(200, public(f))

    def listing(self, q):
        g = self.server
        want = re.search(r"appProperties has \{ key='pyshot' and value='([^']+)' \}", q["q"]).group(1)
        assert "trashed = false" in q["q"]
        hits = [f for f in g.files.values() if not g.in_trash(f) and f["appProperties"].get("pyshot") == want]
        if "orderBy" in q:
            assert q["orderBy"] == "createdTime desc"
            hits.sort(key=lambda f: f["createdTime"], reverse=True)
        at, n = int(q.get("pageToken", 0)), g.page_size or int(q["pageSize"])
        out = {"files": [public(f) for f in hits[at:at + n]]}
        if at + n < len(hits):
            out["nextPageToken"] = str(at + n)
        self.reply(200, out)
