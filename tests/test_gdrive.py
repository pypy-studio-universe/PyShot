"""Google Drive sharing, against a fake Google (tests/fake_google.py). Nothing here leaves this Mac."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib import error, parse, request

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parent))

from PySide6.QtCore import Qt, QThread  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from fake_google import FakeGoogle  # noqa: E402
from pyshot import cloud, gdrive, net, optimize, recorder  # noqa: E402
from pyshot.net import Cancelled, Job  # noqa: E402
from test_ui import sample_image, save  # noqa: E402


class MemoryStore:
    def __init__(self):
        self.d = {}

    def load(self, k):
        return self.d.get(k, "")

    def save(self, k, v):
        self.d[k] = v

    def delete(self, k):
        self.d.pop(k, None)


@pytest.fixture
def google(monkeypatch):
    g = FakeGoogle()
    for name, path in (("TOKEN_URL", "/token"), ("REVOKE_URL", "/revoke"), ("API", "/drive"), ("UPLOAD", "/upload")):
        monkeypatch.setattr(gdrive, name, g.base + path)
    monkeypatch.setattr(gdrive, "THUMB_HOSTS", ("127.0.0.1",))
    monkeypatch.setattr(gdrive, "BACKOFF", 0.01)
    yield g
    g.shutdown()
    g.server_close()


@pytest.fixture
def account(google, monkeypatch, tmp_path, isolated_settings):
    """A connected account whose secrets live in memory, not in the real Keychain."""
    client = tmp_path / "client_secret_1.json"
    client.write_text(json.dumps({"installed": {"client_id": "id-1.apps.googleusercontent.com",
                                                "client_secret": "secret-1"}}))
    a = gdrive.DriveAccount(MemoryStore())
    monkeypatch.setattr(gdrive, "_account", a)
    a.use_client_file(client)
    a.store.save("refresh-token", google.sign_in())
    a.s.set("gdrive/email", "someone@example.com")
    return a


@pytest.fixture
def drive(account):
    return account.drive


def wait_for(cond, seconds=30):          # the first run of a new install loads slowly
    end = time.monotonic() + seconds
    while not cond():
        assert time.monotonic() < end, "timed out"
        QApplication.processEvents()
        time.sleep(0.005)


class Recorded(Job):
    def __init__(self):
        super().__init__()
        self.steps = []

    def report(self, fraction):
        self.steps.append(fraction)


def picture(tmp_path, name="shot.png", img=None):
    p = tmp_path / name
    assert (img or sample_image()).save(str(p))
    return p


# ---------------------------------------------------------------- sign in

def test_connect_through_the_browser(google, account):
    account.disconnect_account()
    wait_for(lambda: not google.refresh)
    assert not account.connected and not account.store.load("refresh-token")
    seen = {}

    def browser(url):
        assert QThread.currentThread() is QApplication.instance().thread()
        back = google.approve(url)
        port = parse.urlsplit(back).port

        def visit():
            socket.create_connection(("127.0.0.1", port))        # a spare connection that stays silent
            with pytest.raises(error.HTTPError):                  # somebody else's redirect is ignored
                request.urlopen(back.replace("state=", "state=x"))
            seen["page"] = request.urlopen(back).read().decode()
        threading.Thread(target=visit, daemon=True).start()
    account.connect_account(browser)
    assert account.connecting
    wait_for(lambda: account.connected)
    assert account.email == "someone@example.com" and not account.connecting
    assert "close this tab" in seen["page"]
    assert account.store.load("refresh-token") in google.refresh
    saved = Path(account.s._q.fileName()).read_text()             # secrets never reach the settings file
    assert account.store.load("refresh-token") not in saved and "secret-1" not in saved


def test_connect_can_be_cancelled_or_refused(google, account):
    account.s.set("gdrive/email", "")
    problems = []
    account.failed.connect(problems.append)
    account.connect_account(lambda url: None)
    account.cancel_connect()
    wait_for(lambda: not account.connecting)
    assert problems == [] and not account.connected

    def refuse(url):
        q = parse.parse_qs(parse.urlsplit(url).query)
        back = q["redirect_uri"][0] + "/?" + parse.urlencode({"state": q["state"][0], "error": "access_denied"})
        threading.Thread(target=lambda: request.urlopen(back).read(), daemon=True).start()
    account.connect_account(refuse)
    wait_for(lambda: problems)
    assert "not allowed" in problems[0] and not account.connected


def test_client_file_is_checked(tmp_path):
    p = tmp_path / "c.json"
    for text, hint in (("nope", "could not read"), ("[]", "Desktop app"), ('{"web": {}}', "website"),
                       ('{"installed": {}}', "Desktop app")):
        p.write_text(text)
        with pytest.raises(gdrive.DriveError, match=hint):
            gdrive.read_client_file(p)


def test_expired_sign_in_is_noticed(google, account, tmp_path):
    google.refresh.clear()
    messages = []
    t = account.task(lambda d, _t: d.list())
    t.failed.connect(messages.append)
    t.start()
    wait_for(lambda: messages)
    assert "expired" in messages[0] and not account.connected


def test_access_token_is_renewed(google, drive):
    drive.list()
    google.access.clear()                                         # Google forgets the short-lived token
    assert drive.list() == ([], "")


# ---------------------------------------------------------------- files

def test_upload_share_list_rename_delete(google, drive, tmp_path):
    f = drive.upload(picture(tmp_path))
    raw = google.files[f.id]
    assert raw["data"] == (tmp_path / "shot.png").read_bytes() and f.mime == "image/png"
    assert google.path(f.id) == "py-shot/screenshot/images/shot.png" and not google.opens_by_link(f.id)
    drive.set_public(f.id, True)
    assert google.opens_by_link(f.id)

    drive.upload(picture(tmp_path, "second.png"))
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"video")
    assert google.path(drive.upload(clip).id) == "py-shot/screenshot/videos/clip.mp4"
    folders = sorted(x["name"] for x in google.files.values() if x["mimeType"] == gdrive.FOLDER_MIME)
    assert folders == ["images", "py-shot", "screenshot", "videos"]              # made once, then reused
    drive.trash(drive.list()[0][0].id)
    files, nxt = drive.list()
    assert [x.name for x in files] == ["second.png", "shot.png"] and nxt == ""
    assert [x.public for x in files] == [False, True]
    assert drive.rename(f.id, "It's new.png").name == "It's new.png"

    drive.trash(f.id)
    assert raw["trashed"] and not google.opens_by_link(f.id)                     # the link is really dead
    assert [x.name for x in drive.list()[0]] == ["second.png"]
    drive.trash("gone")                                                          # deleted elsewhere: not an error


def test_file_is_kept_when_its_link_cannot_be_turned_off(google, drive, tmp_path):
    f = drive.upload(picture(tmp_path))
    drive.set_public(f.id, True)
    google.fail.append(("DELETE", ".*/permissions/.*", 403, {"error": {"message": "inherited"}}))
    with pytest.raises(gdrive.DriveError, match="not deleted"):
        drive.trash(f.id)
    assert not google.files[f.id]["trashed"]


def test_edit_keeps_the_link(google, drive, tmp_path):
    f = drive.upload(picture(tmp_path))
    drive.set_public(f.id, True)
    red = QImage(300, 200, QImage.Format_RGB32)
    red.fill(QColor("red"))
    new = drive.replace(f.id, picture(tmp_path, "edited.png", red))
    assert (new.id, new.link, new.name) == (f.id, f.link, "shot.png") and new.public
    assert drive.download(f.id) == (tmp_path / "edited.png").read_bytes()


def test_big_upload_survives_a_dropped_connection(google, drive, tmp_path):
    big = tmp_path / "clip.mp4"
    big.write_bytes(os.urandom(gdrive.CHUNK * 2 + 12345))
    google.drop_chunk = 1000 * 1000
    job = Recorded()
    f = drive.upload(big, job)
    assert google.files[f.id]["data"] == big.read_bytes() and f.mime == "video/mp4"
    assert len(job.steps) > 100 and max(job.steps) > 0.99 and job.stage == "finishing"


def test_folder_is_made_again_after_deletion(google, drive, tmp_path):
    first = drive.upload(picture(tmp_path))
    top = next(f for f in google.files.values() if f["name"] == "py-shot")
    top["trashed"] = True                                         # the user deletes the outer folder
    second = drive.upload(picture(tmp_path))
    assert google.in_trash(google.files[first.id]) and not google.in_trash(google.files[second.id])
    assert google.path(second.id) == "py-shot/screenshot/images/shot.png"


def test_google_errors_become_advice(google, drive):
    def fail(status, reason, message="raw text"):
        google.fail.append(("GET", "/drive/files", status, {"error": {"message": message,
                                                                      "errors": [{"reason": reason}]}}))
    for status, reason, hint in ((403, "accessNotConfigured", "Turn it on"), (403, "storageQuotaExceeded", "full"),
                                 (400, "somethingNew", "raw text")):
        fail(status, reason)
        with pytest.raises(gdrive.DriveError, match=hint):
            drive.list()
    fail(503, "backendError")                                     # a hiccup is retried, not shown
    fail(403, "userRateLimitExceeded")
    assert drive.list() == ([], "")


def test_token_is_not_sent_to_other_hosts():
    req = request.Request("https://www.googleapis.com/x", headers={"Authorization": "Bearer t"})
    moved = gdrive._SafeRedirect().redirect_request(req, None, 302, "", {}, "https://elsewhere.example/x")
    same = gdrive._SafeRedirect().redirect_request(req, None, 302, "", {}, "https://www.googleapis.com/y")
    assert not moved.has_header("Authorization") and same.has_header("Authorization")


# ---------------------------------------------------------------- in the app

def test_provider_choice(account):
    s = account.s
    assert cloud.provider() == "gdrive" and cloud.configured()
    s.set("cloud/url", "https://files.example.com/upload")        # someone who already had a server keeps it
    assert cloud.provider() == "server" 
    s.set("cloud/provider", "gdrive")
    assert cloud.provider() == "gdrive"


def test_cloud_button_upload(google, account, tmp_path):
    def upload():
        links, threads = [], []
        up = cloud.upload_task(picture(tmp_path))
        up.done.connect(lambda link: (links.append(link), threads.append(QThread.currentThread())))
        up.start()
        wait_for(lambda: links)
        assert threads == [QApplication.instance().thread()]
        return links[0], up.warning
    link, warning = upload()
    fid = link.split("/")[-2]
    assert google.opens_by_link(fid) and warning == ""
    account.s.set("gdrive/link_access", "private")
    link, warning = upload()
    assert not google.opens_by_link(link.split("/")[-2]) and warning == ""
    account.s.set("gdrive/link_access", "anyone")
    google.no_sharing = True                                      # a company account that forbids public links
    link, warning = upload()
    assert "only you can open it" in warning and "administrator" in warning


@pytest.fixture
def app(qapp, account, monkeypatch):
    from pyshot import app as app_module
    from pyshot.history import History
    monkeypatch.setattr(History, "__init__", lambda self: setattr(self, "items", []))
    monkeypatch.setattr(History, "_save", lambda self: None)
    monkeypatch.setattr(app_module.PyShotApp, "register_hotkeys", lambda self: None)
    monkeypatch.setattr(app_module.macos, "has_screen_permission", lambda: True)
    a = app_module.PyShotApp(qapp)
    a.problems = []
    monkeypatch.setattr(a, "error", lambda title, msg: a.problems.append((title, msg)))
    a.asked, a.answers = [], []                                   # what PyShot asked, and what "the user" clicks

    def ask(title, text, buttons):
        a.asked.append((title, text, buttons))
        return a.answers.pop(0) if a.answers else ""
    monkeypatch.setattr(a, "ask", ask)
    yield a
    wait_for(lambda: not gdrive.Task._alive)                      # let uploads end while their server still runs
    if a.drive_win is not None:
        a.drive_win.close()
    for ed in [k for k in a.keep if hasattr(k, "undo")]:
        ed._done = True
        ed.close()
    for card in list(a.quick.cards):
        card.close()
    a.tray.hide()
    QApplication.processEvents()


def seed(google, drive, tmp_path, n=5):
    out = []
    for i in range(n):
        img = sample_image()
        p = QPainter(img)
        p.fillRect(0, 0, img.width(), 70, QColor.fromHsv(i * 60, 170, 190))
        p.end()
        f = drive.upload(picture(tmp_path, f"PyShot 2026-12-2{i} at 09.15.0{i}.png", img))
        if i != 1:
            drive.set_public(f.id, True)
        out.append(f)
    return out


def test_library_window(google, account, app, tmp_path, monkeypatch):
    files = seed(google, account.drive, tmp_path)
    clip = tmp_path / "PyShot recording.mp4"
    clip.write_bytes(b"0" * 2_400_000)
    account.drive.upload(clip)
    google.page_size = 4                                          # two pages
    app.open_drive()
    win = app.drive_win
    wait_for(lambda: win.grid.count() == 6 and len(win._thumbs) == 5)
    save(win, "drive_library")
    assert "someone@example.com" in win.title.text() and win.status.text() == "6 captures"
    assert not win.copy_btn.isEnabled() and not win.edit_btn.isEnabled()

    item = win._items[files[0].id]
    item.setSelected(True)
    assert win.copy_btn.isEnabled() and win.edit_btn.isEnabled()
    win.copy_links()
    assert QApplication.clipboard().text() == files[0].link
    win.set_link(False)
    wait_for(lambda: not google.opens_by_link(files[0].id) and "Link off" in item.text())

    monkeypatch.setattr("pyshot.drive_ui.QInputDialog.getText", lambda *a, **k: ("Bug report", True))
    win.rename()
    wait_for(lambda: item.text().startswith("Bug report.png"))
    assert google.files[files[0].id]["name"] == "Bug report.png"

    win._items[files[2].id].setSelected(True)
    assert not win.edit_btn.isEnabled()
    win.delete_files(win.selected())
    wait_for(lambda: win.grid.count() == 4)
    assert google.files[files[0].id]["trashed"] and google.files[files[2].id]["trashed"]
    assert not google.opens_by_link(files[2].id)


def test_library_when_empty_failing_and_signed_out(google, account, app):
    app.open_drive()
    win = app.drive_win
    wait_for(lambda: "Nothing here yet" in win.message.text())
    save(win, "drive_empty")
    google.fail.append(("GET", "/drive/files", 403, {"error": {"errors": [{"reason": "accessNotConfigured"}]}}))
    win.reload()
    wait_for(lambda: "turned off" in win.message.text())
    assert not win.message_btn.isHidden() and win.message_btn.text() == "Try Again"
    google.refresh.clear()
    google.access.clear()
    win.reload()
    wait_for(lambda: "Sign in with Google" in win.message.text())
    assert win.message_btn.text() == "Sign In with Google"


def test_closing_the_window_while_loading_is_safe(google, account, app, tmp_path):
    seed(google, account.drive, tmp_path, 2)
    app.open_drive()
    app.drive_win.close()
    wait_for(lambda: app.drive_win is None and not gdrive.Task._alive)


def test_edit_a_shared_capture(google, account, app, tmp_path):
    f = seed(google, account.drive, tmp_path, 1)[0]
    before = google.files[f.id]["data"]
    app.open_drive()
    win = app.drive_win
    wait_for(lambda: win.grid.count() == 1)
    win.grid.item(0).setSelected(True)
    win.open_selected()                                           # double-click
    wait_for(lambda: app.keep)
    ed = app.keep[-1]
    ed.rotate_left()
    ed.finish()
    wait_for(lambda: google.files[f.id]["data"] != before and not gdrive.Task._alive)
    now = QImage.fromData(google.files[f.id]["data"])
    assert (now.width(), now.height()) == (760, 1200)
    assert google.opens_by_link(f.id) and len(google.files) == 4  # same file, same link, no copy (+ 3 folders)
    assert app.problems == [] and not app.quick.cards


def test_failed_edit_is_not_lost(google, account, app, tmp_path):
    f = seed(google, account.drive, tmp_path, 1)[0]
    del google.files[f.id]
    app._replace_drive_file(f, sample_image())
    wait_for(lambda: app.asked)
    assert "nothing is lost" in app.asked[0][1]
    assert len(app.quick.cards) == 1 and app.quick.cards[0].capture.path.exists()


def test_edit_can_be_retried(google, account, app, tmp_path):
    f = seed(google, account.drive, tmp_path, 1)[0]
    google.quota = {"limit": "1000", "usage": "1000"}

    def free_up_space(title, text, buttons):
        google.quota = None
        return "Try Again"
    app.ask = free_up_space
    app._replace_drive_file(f, sample_image(640, 400))
    wait_for(lambda: QImage.fromData(google.files[f.id]["data"]).width() == 640 and not gdrive.Task._alive)
    wait_for(lambda: not app.quick.cards)                         # the safety copy is gone again


def test_upload_from_a_card_then_refreshes_the_library(google, account, app, tmp_path):
    from pyshot.overlay import Capture
    app.open_drive()
    wait_for(lambda: "Nothing here yet" in app.drive_win.message.text())
    cap = Capture(picture(tmp_path))
    app.upload_capture(cap, app.quick.add(cap))
    wait_for(lambda: app.drive_win.grid.count() == 1)
    link = QApplication.clipboard().text()
    assert link.startswith("https://drive.google.com/") and google.opens_by_link(link.split("/")[-2])


def test_preferences_cloud_page(google, account, app, monkeypatch):
    from pyshot.drive_ui import DriveAccountRow
    from pyshot.preferences import PAGES, Preferences
    prefs = Preferences(app)
    prefs.stack.setCurrentIndex([t for t, _ in PAGES].index("Cloud"))
    prefs.show()
    row = prefs.findChild(DriveAccountRow)
    assert "someone@example.com" in row.state.text() and row.main_btn.text() == "Sign Out…"
    save(prefs, "prefs_cloud_drive")
    account.s.set("gdrive/email", "")
    account.changed.emit()
    assert row.main_btn.text() == "Sign In with Google…" and row.show_btn.isHidden()
    account.connect_account(lambda url: None)
    assert row.main_btn.text() == "Cancel"
    row._main()
    wait_for(lambda: row.main_btn.text() == "Sign In with Google…")
    prefs.close()
    QApplication.processEvents()
    account.changed.emit()                                        # the closed page no longer listens


# ---------------------------------------------------------------- sign in first

def test_sharing_asks_for_google_sign_in_then_uploads(google, account, app, tmp_path, monkeypatch):
    from pyshot.overlay import Capture
    account.s.set("gdrive/email", "")
    QApplication.clipboard().clear()
    monkeypatch.setattr("pyshot.app.QDesktopServices.openUrl", lambda url: threading.Thread(
        target=lambda: request.urlopen(google.approve(url.toString())).read(), daemon=True).start())
    cap = Capture(picture(tmp_path))
    app.upload_capture(cap, None)                                 # "Cancel": nothing happens
    assert "Sign in with Google" in app.asked[0][0] and not account.connecting and not google.files
    app.answers = ["Sign In with Google"]
    app.upload_capture(cap, None)
    wait_for(lambda: QApplication.clipboard().text().startswith("https://drive.google.com/"))
    assert account.connected and app.after_sign_in == []


def test_expired_sign_in_asks_again(google, account, app, tmp_path):
    from pyshot.overlay import Capture
    google.refresh.clear()
    app.upload_capture(Capture(picture(tmp_path)), None)
    wait_for(lambda: app.asked)
    assert "Sign in with Google" in app.asked[0][0] and not account.connected


def test_without_a_client_file_it_points_to_preferences(account, app):
    account.s.set("gdrive/email", "")
    account.s.set("gdrive/client_id", "")
    account.drive = account._make_drive()
    assert not app._cloud_ready() and app.asked[0][2] == ["Open Preferences"]


def test_client_file_that_ships_with_pyshot(google, account, tmp_path, monkeypatch):
    shipped = tmp_path / "google_client.json"
    shipped.write_text((tmp_path / "client_secret_1.json").read_text())
    monkeypatch.setattr(gdrive, "BUNDLED_CLIENT", shipped)
    account.s.set("gdrive/client_id", "")
    account.store.delete("client-secret")
    a = gdrive.DriveAccount(account.store)
    assert a.bundled and a.can_sign_in and a.drive.list() == ([], "")


# ---------------------------------------------------------------- no space, bad network

def upload_and_answer(app, path, *answers):
    from pyshot.overlay import Capture
    cap = Capture(path)
    card = app.quick.add(cap)
    app.answers = list(answers)
    app.upload_capture(cap, card)
    return card


def test_full_drive_is_explained(google, account, app, tmp_path):
    google.quota = {"limit": str(15 * 10 ** 9), "usage": str(15 * 10 ** 9 - 4000)}
    card = upload_and_answer(app, picture(tmp_path))
    wait_for(lambda: app.asked)
    title, text, buttons = app.asked[0]
    assert title == "Your Google Drive is full"
    assert "has 4 KB left" in text and "still on your Mac" in text
    assert buttons == ["Optimize and Try Again", "Try Again", "Manage Storage"]
    assert card._error and card.on_cancel is None
    save(card, "card_not_uploaded")
    card.enterEvent(None)                                         # pointing at the card brings its buttons back
    assert card._status is None and card.cloud_btn.isVisibleTo(card)


def test_optimize_and_try_again_makes_it_fit(google, account, app, tmp_path):
    path = picture(tmp_path)
    google.quota = {"limit": str(path.stat().st_size - 1), "usage": "0"}
    upload_and_answer(app, path, "Optimize and Try Again")
    wait_for(lambda: any(f["name"] == "shot.webp" for f in google.files.values()))
    assert len(app.asked) == 1 and path.exists()


def test_big_file_is_checked_before_it_is_sent(google, drive, tmp_path):
    big = tmp_path / "clip.mp4"
    big.write_bytes(b"0" * 6_000_000)
    google.quota = {"limit": "1000000", "usage": "0"}
    with pytest.raises(gdrive.DriveError, match="needs 6.0 MB, and your Google Drive has 1.0 MB left") as e:
        drive.upload(big)
    assert e.value.kind == "full" and not [x for x in google.log if x[0] in ("POST", "PUT") and "token" not in x[1]]


def test_offline(google, account, app, tmp_path, monkeypatch):
    def no_dns(*_a, **_k):
        raise socket.gaierror(8, "nodename nor servname provided")
    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    first = upload_and_answer(app, picture(tmp_path))
    wait_for(lambda: app.asked)
    assert app.asked[0][0] == "You're offline" and app.asked[0][2] == ["Try Again"]
    app.asking = True                                             # that question is still open...
    second = upload_and_answer(app, picture(tmp_path, "b.png"))
    wait_for(lambda: second._error)
    assert len(app.asked) == 1 and first._error                   # ...so the second card only shows a warning


def test_upload_goes_on_after_dropped_connections(google, drive, tmp_path):
    drive.folder("py-shot/screenshot/videos")
    big = tmp_path / "clip.mp4"
    big.write_bytes(os.urandom(gdrive.CHUNK + 5))
    real, count = drive._send, [0]

    def flaky(method, url, *a, **k):
        if method == "PUT":
            count[0] += 1
            google.hang_up = int(count[0] in (1, 2, 4))
        return real(method, url, *a, **k)
    drive._send = flaky
    assert google.files[drive.upload(big).id]["data"] == big.read_bytes() and count[0] >= 5


def test_weak_network_gives_up_in_the_end(google, account, app, tmp_path, monkeypatch):
    monkeypatch.setattr(gdrive, "PATIENCE", 0.05)
    account.drive.folder("py-shot/screenshot/images")
    real = account.drive._send

    def dead(method, url, *a, **k):
        google.hang_up = int(method == "PUT")
        return real(method, url, *a, **k)
    account.drive._send = dead
    upload_and_answer(app, picture(tmp_path))
    wait_for(lambda: app.asked)
    assert app.asked[0][0] == "The connection is too weak" and "Optimize and Try Again" in app.asked[0][2]


def test_slow_and_stalled_uploads_are_noticed(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(net.time, "monotonic", lambda: now[0])
    job = Job()
    job.begin("uploading")
    for sent in range(0, 7):
        now[0] += 1
        job.moved(sent * 10_000, 5_000_000)
    assert job.stage == "slow"                                    # 10 KB/s with a long way to go
    now[0] += 9
    assert job.stage == "stalled"
    for sent in range(1, 8):
        now[0] += 1
        job.moved(sent * 600_000, 5_000_000)
    assert job.stage == "uploading"


def test_cancel_on_the_card(google, account, app, tmp_path):
    big = tmp_path / "clip.mp4"
    big.write_bytes(os.urandom(6_000_000))
    google.slow = 0.05
    card = upload_and_answer(app, big)
    wait_for(lambda: (card._progress or 0) > 0.05)
    save(card, "card_uploading")
    card.enterEvent(None)
    assert card.close_btn.isVisibleTo(card) and not card.copy_btn.isVisibleTo(card)
    card.close_btn.click()
    assert card._status is None and card in app.quick.cards       # at once, and the capture stays
    wait_for(lambda: not gdrive.Task._alive)
    assert not [f for f in google.files.values() if f["name"] == "clip.mp4"] and app.asked == []


def test_cancel_in_the_pop_up(google, account, app, tmp_path):
    big = tmp_path / "clip.mp4"
    big.write_bytes(os.urandom(6_000_000))
    google.slow = 0.05
    app.upload_path(big)
    wait_for(lambda: (app.hud._progress or 0) > 0.05)
    save(app.hud, "hud_uploading")
    app.hud.grab()                                                # paints, which places the ✕
    QTest.mouseClick(app.hud, Qt.LeftButton, pos=app.hud._cancel_rect.center().toPoint())
    assert app.hud.isVisible() and app.hud._text == "Upload cancelled" and app.hud.on_cancel is None
    wait_for(lambda: not gdrive.Task._alive)
    assert not [f for f in google.files.values() if f["name"] == "clip.mp4"]


def test_cancel_at_the_last_moment_leaves_nothing_shared(google, account, tmp_path):
    t = account.task(lambda d, task: cloud._to_drive(d, task, picture(tmp_path), "off", True))
    real = account.drive.set_public

    def cancelled_meanwhile(fid, on):
        real(fid, on)
        t.cancel()
    account.drive.set_public = cancelled_meanwhile
    ended = []
    t.failed.connect(ended.append)
    t.start()
    wait_for(lambda: ended)
    shot = next(f for f in google.files.values() if f["name"] == "shot.png")
    assert t.kind == "cancelled" and shot["trashed"]


def test_mac_storage_full(app, tmp_path, monkeypatch):
    from pyshot import capture, config
    from pyshot.overlay import Capture
    monkeypatch.setattr(config, "disk_free", lambda _folder: 12_000_000)
    monkeypatch.setattr(QImage, "save", lambda *a: False)
    with pytest.raises(capture.CaptureError, match="only 12.0 MB of storage left"):
        capture.finish(QImage(10, 10, QImage.Format_RGB32), 1.0)
    app.record_screen()
    assert app.problems[-1][0] == "Not enough storage to record" and not app.rec.busy
    monkeypatch.undo()
    assert Capture


def test_own_server_errors(google, tmp_path, monkeypatch):
    def run(url):
        t = net.Task(lambda task: cloud._to_server(task, picture(tmp_path), "off", {"url": url, "field": "", "json_key": ""}, {}))
        out = []
        t.failed.connect(out.append)
        t.start()
        wait_for(lambda: out)
        return t.kind, out[0]
    for status, kind in ((507, "full"), (413, "too_big"), (500, "other")):
        google.fail.append(("POST", "/mine", status, {}))
        assert run(google.base + "/mine")[0] == kind
    google.hang_up = 1
    assert run(google.base + "/mine")[0] == "weak"
    assert "not a valid web address" in run("files")[1]


# ---------------------------------------------------------------- optimizing

def test_images_same_quality_is_pixel_identical(tmp_path):
    path = picture(tmp_path)
    before = path.read_bytes()
    with optimize.prepared(path, "same", Job()) as ready:
        small = ready.path
        assert small.name == "shot.webp" and ready.saved > 10
        assert QImage(str(small)).convertToFormat(QImage.Format_ARGB32) == \
            QImage(str(path)).convertToFormat(QImage.Format_ARGB32)
    assert not small.exists() and path.read_bytes() == before     # the copy is gone, the original untouched


def test_images_smallest(tmp_path):
    path = picture(tmp_path, img=sample_image(3000, 1900))
    with optimize.prepared(path, "small", Job()) as ready:
        assert QImage(str(ready.path)).width() == 1920
    described = sample_image()
    described.setText("Description", "A chart")
    with optimize.prepared(picture(tmp_path, "d.png", described), "same", Job()) as ready:
        assert QImage(str(ready.path)).text("Description") == "A chart"
    tall = picture(tmp_path, "tall.png", sample_image(400, 17000))
    with optimize.prepared(tall, "small", Job()) as ready:         # taller than WebP allows
        assert QImage(str(ready.path)).height() == 17000
    with optimize.prepared(path, "off", Job()) as ready:
        assert ready.path == path


@pytest.mark.skipif(not recorder.have_ffmpeg(), reason="needs ffmpeg")
def test_videos(tmp_path):
    clip = tmp_path / "clip.mp4"
    subprocess.run([recorder.FFMPEG, "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=2562x1602:r=30:d=2", "-f",
                    "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "5", "-pix_fmt",
                    "yuv420p", "-c:a", "aac", str(clip)], check=True)

    def info(p):
        out = subprocess.run([recorder.FFPROBE, "-v", "error", "-show_entries", "stream=codec_name,width,height",
                              "-of", "csv=p=0", str(p)], capture_output=True, text=True).stdout
        return out.split()
    saved = []
    for level, size in (("same", "2562,1602"), ("small", "1920,1200")):
        job = Recorded()
        with optimize.prepared(clip, level, job) as ready:
            assert info(ready.path) == [f"h264,{size}", "aac"] and job.steps[-1] > 0.5
            assert abs(recorder.media_duration(ready.path) - 2) < 0.15
            saved.append(ready.saved)
    assert 0 < saved[0] < saved[1]
    gif = tmp_path / "clip.gif"
    subprocess.run([recorder.FFMPEG, "-loglevel", "error", "-i", str(clip), "-vf", "fps=20,scale=900:-2", str(gif)],
                   check=True)
    with optimize.prepared(gif, "small", Job()) as ready:
        assert ready.path.suffix == ".gif" and ready.saved > 0 and info(ready.path)[0].startswith("gif,640,")
    job = Job()
    threading.Timer(0.15, job.cancel).start()
    with pytest.raises(Cancelled):
        with optimize.prepared(clip, "same", job):
            job.wait(5)
    broken = tmp_path / "broken.mp4"
    broken.write_bytes(b"not a video")
    with optimize.prepared(broken, "small", Job()) as ready:       # cannot be optimized: sent as it is
        assert ready.path == broken


def test_optimize_setting_is_used(google, account, app, tmp_path):
    account.s.set("optimize/images", "same")
    account.s.set("quick/delete_after_upload", False)
    card = upload_and_answer(app, picture(tmp_path))
    wait_for(lambda: "smaller" in (card._status or ""))
    save(card, "card_smaller")
    name = next(f for f in google.files.values() if "shot" in f["name"] and f["name"].endswith("webp"))
    assert google.path(name["id"]) == "py-shot/screenshot/images/shot.webp"


# ---------------------------------------------------------------- folders on this Mac

def test_default_folders(app, tmp_path, monkeypatch):
    from pyshot import config
    from pyshot.overlay import Capture
    monkeypatch.setattr(config.Path, "home", classmethod(lambda cls: tmp_path / "me"))
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"0")
    for path, kind in ((picture(tmp_path), "images"), (clip, "videos")):
        cap = Capture(path, "image" if kind == "images" else "video")
        app.save_capture(cap, None)
        assert cap.saved_path == tmp_path / "me" / "py-shot" / "screenshot" / kind / path.name
        assert cap.saved_path.exists()
    config.settings().set("general/save_dir", str(tmp_path / "old"))   # chosen in an earlier version: still used
    assert config.save_folder("videos") == tmp_path / "old"
    config.settings().set("general/videos_dir", str(tmp_path / "clips"))
    assert config.save_folder("videos") == tmp_path / "clips" and config.save_folder("images") == tmp_path / "old"
