"""PyShot application: menu-bar icon, global shortcuts and the capture → Quick Access pipeline."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QFile, QObject, QProcess, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QIcon, QImage, QKeySequence, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QSystemTrayIcon

from . import APP_NAME, cloud, gdrive, icons, macos, net, optimize
from .capture import (CaptureError, finish, grab_rect, grab_screen, SCREENCAPTURE, _tmp_png)
from .config import (ACTIONS, CAPTURES_DIR, disk_full_text, ensure_dirs, folder_kind, make_filename, new_capture_path,
                     save_dir, settings, unique_path)
from .desktop import DesktopCover
from .editor import Editor
from .history import History
from .hotkeys import HotkeyManager, parse
from .overlay import Capture, Card, QuickAccess
from .pin import PinWindow
from .record_ui import RecordController, TrimDialog
from .recorder import FFJob, media_duration, trim_args
from .scrolling import ScrollCapture
from .selector import SelectionSession
from .widgets import HUD, Countdown, active_screen

SERVER_NAME = f"pyshot-{os.getuid()}"
SOUND = "/System/Library/Components/CoreAudio.component/Contents/SharedSupport/SystemSounds/system/Screen Capture.aif"
STORAGE_URL = "https://drive.google.com/drive/quota"
PRIVACY_URL = "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture"
STAGES = {"optimizing": "Optimizing…", "slow": "Slow connection…", "stalled": "Waiting for network…",
          "finishing": "Almost done…"}
COMMANDS = {
    "area": "capture_area", "fullscreen": "capture_fullscreen", "window": "capture_window",
    "scrolling": "capture_scrolling", "timer": "self_timer", "record": "record_screen", "pin": "pin_last",
    "desktop": "toggle_desktop",
}


def qt_sequence(sc: str) -> QKeySequence:
    """Display-only QKeySequence for a stored shortcut (PortableText: Meta=⌃, Ctrl=⌘ on macOS)."""
    parsed = parse(sc)
    if not parsed:
        return QKeySequence()
    mods, _code, label = parsed
    parts = [name for mask, name in ((0x1000, "Meta"), (0x0800, "Alt"), (0x0200, "Shift"), (0x0100, "Ctrl"))
             if mods & mask]
    key = {"↩": "Return", "⇥": "Tab", "←": "Left", "→": "Right", "↑": "Up", "↓": "Down"}.get(label, label)
    return QKeySequence.fromString("+".join(parts + [key]), QKeySequence.PortableText)


class PyShotApp(QObject):
    def __init__(self, qapp: QApplication):
        super().__init__()
        self.qapp = qapp
        self.s = settings()
        ensure_dirs()
        macos.hide_dock_icon()
        self.hud = HUD()
        self.quick = QuickAccess(self)
        self.history = History()
        self.hotkeys = HotkeyManager()
        self.desktop = DesktopCover()
        self.rec = RecordController(self)
        self.status_item: macos.RecordingStatusItem | None = None
        self.keep: list = []          # strong refs for editors, dialogs, threads, jobs
        self.prefs = None
        self.drive_win = None
        self.after_sign_in: list = []  # uploads that wait for the Google sign-in
        self.asking = False            # one upload problem at a time; other cards just show a warning
        self.busy = False             # a selection/capture UI is on screen
        self.last_capture: Capture | None = None
        self.actions = {
            "capture_area": self.capture_area, "capture_fullscreen": self.capture_fullscreen,
            "capture_window": self.capture_window, "capture_scrolling": self.capture_scrolling,
            "self_timer": self.self_timer, "record_screen": self.record_screen, "pin_last": self.pin_last,
            "toggle_desktop": self.desktop.toggle,
        }
        self.tray = QSystemTrayIcon(icons.tray_icon(), self)
        self.tray.setToolTip(APP_NAME)
        self.menu = QMenu()
        self.menu.aboutToShow.connect(self._build_menu)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._tray_clicked)
        self._build_menu()
        self.tray.show()
        self.register_hotkeys()
        self.s.changed.connect(self._setting_changed)
        account = gdrive.account()
        account.connected_now.connect(self._signed_in)
        account.not_connected.connect(self._not_signed_in)
        account.failed.connect(lambda msg: self.error("Google Drive", msg))
        if not macos.has_screen_permission():
            macos.request_screen_permission()

    # ------------------------------------------------------------ menu & shortcuts
    def register_hotkeys(self):
        self.hotkeys.unregister_all()
        for action_id, _title, _d in ACTIONS:
            sc = self.s.get(f"shortcuts/{action_id}")
            if sc:
                self.hotkeys.register(sc, self.actions[action_id])

    def _setting_changed(self, key: str):
        if key.startswith("shortcuts/"):
            self.register_hotkeys()
        elif key.startswith("quick/"):
            self.quick.relayout()

    def _menu_action(self, fn):
        # let the menu finish closing before a capture starts
        return lambda: QTimer.singleShot(180, fn)

    def _build_menu(self):
        m = self.menu
        m.clear()
        for action_id, title, _d in ACTIONS:
            if action_id in ("pin_last", "toggle_desktop"):
                continue
            text = title
            if action_id == "record_screen" and (self.rec.recording or self.rec.busy):
                text = "Stop Recording"
            a = m.addAction(text, self._menu_action(self.actions[action_id]))
            a.setShortcut(qt_sequence(self.s.get(f"shortcuts/{action_id}")))
            a.setShortcutVisibleInContextMenu(True)
            if action_id == "self_timer":
                a.setText(f"Self-Timer ({self.s.get('advanced/timer')}s)")
        m.addSeparator()
        a = m.addAction("Show Desktop Icons" if self.desktop.hidden else "Hide Desktop Icons", self.desktop.toggle)
        a.setShortcut(qt_sequence(self.s.get("shortcuts/toggle_desktop")))
        m.addSeparator()
        m.addAction("Open…", self.open_file)
        m.addAction("Pin to the Screen…", self.pin_file)
        if self.last_capture and not self.last_capture.is_video:
            a = m.addAction("Pin Last Capture", self.pin_last)
            a.setShortcut(qt_sequence(self.s.get("shortcuts/pin_last")))
        if PinWindow.all_pins:
            if any(p.locked for p in PinWindow.all_pins):
                m.addAction("Unlock Pinned Screenshots", PinWindow.unlock_all)
            m.addAction("Close All Pins", PinWindow.close_all)
        recent = self.history.recent(6)
        if recent:
            m.addSeparator()
            hdr = m.addAction("Recent")
            hdr.setEnabled(False)
            for item in recent:
                p = Path(item["path"])
                icon = QIcon()
                if item["kind"] == "image":
                    img = QImage(str(p))
                    if not img.isNull():
                        icon = QIcon(QPixmap.fromImage(img.scaled(64, 40, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                else:
                    icon = icons.icon("play", "#888888", 16)
                name = p.name if len(p.name) < 34 else p.name[:16] + "…" + p.name[-14:]
                m.addAction(icon, name, lambda it=item: self.reopen(it))
            m.addAction("Clear Recent", self.history.clear)
        m.addSeparator()
        if gdrive.account().connected:
            m.addAction("Google Drive Uploads…", self.open_drive)
        m.addAction("Open Captures Folder", self.open_captures_folder)
        a = m.addAction("Preferences…", self.open_preferences)
        a.setShortcut(QKeySequence("Ctrl+,"))
        m.addAction(f"Quit {APP_NAME}", self.quit)

    def _tray_clicked(self, reason):
        if self.rec.recording and reason == QSystemTrayIcon.Trigger:
            self.rec.stop()

    def set_recording(self, active: bool, secs: int = 0):
        self.tray.setIcon(icons.tray_icon(active))
        self.tray.setContextMenu(None if active else self.menu)
        self.tray.setToolTip(f"Recording — {secs // 60}:{secs % 60:02d} (click to stop)" if active else APP_NAME)
        if active and self.s.get("recording/show_time"):
            if self.status_item is None:
                self.status_item = macos.RecordingStatusItem(lambda: QTimer.singleShot(0, self.rec.stop))
            self.status_item.set_time(secs)
        elif self.status_item is not None:
            self.status_item.remove()
            self.status_item = None

    # ------------------------------------------------------------ captures
    def _guard(self) -> bool:
        if self.busy or self.rec.busy:
            return False
        self.busy = True
        return True

    def _unbusy(self):
        self.busy = False

    def capture_area(self):
        if not self._guard():
            return
        try:
            SelectionSession("screenshot", self._area_done, self._unbusy, self._window_from_selector).start()
        except CaptureError as exc:
            self.busy = False
            self.error("Capture failed", str(exc))

    def _window_from_selector(self):
        self.busy = False
        self.capture_window()

    def _area_done(self, rect, screen, img, dpr):
        self.busy = False
        try:
            if img is None:
                img = grab_rect(rect)
            self.new_image(img, dpr, "area", screen)
        except CaptureError as exc:
            self.error("Capture failed", str(exc))

    def capture_fullscreen(self):
        if not self._guard():
            return
        screen = active_screen()
        try:
            img = grab_screen(screen, cursor=self.s.get("advanced/cursor"))
            self.new_image(img, img.width() / max(1, screen.geometry().width()), "fullscreen", screen)
        except CaptureError as exc:
            self.error("Capture failed", str(exc))
        finally:
            self.busy = False

    def capture_window(self):
        if not self._guard():
            return
        out = _tmp_png()
        args = ["-i", "-W", "-x", "-t", "png"]
        if self.s.get("wallpaper/mode") != "none" or not self.s.get("wallpaper/shadow"):
            args.append("-o")
        if self.s.get("advanced/cursor"):
            args.append("-C")
        proc = QProcess(self)
        self.keep.append(proc)
        screen = active_screen()

        def done(_code, _status):
            self.busy = False
            self.keep.remove(proc)
            if out.exists() and out.stat().st_size > 0:
                img = QImage(str(out))
                out.unlink(missing_ok=True)
                self.new_image(img, screen.devicePixelRatio(), "window", screen)
            else:
                err = bytes(proc.readAllStandardError()).decode(errors="ignore")
                if "could not create image" in err.lower():
                    self.error("Capture failed", "permission")
        proc.finished.connect(done)
        proc.start(SCREENCAPTURE, [*args, str(out)])

    def self_timer(self):
        if not self._guard():
            return

        def chosen(rect, screen, _img, dpr):
            cd = Countdown(self.s.get("advanced/timer"), rect)
            self.keep.append(cd)

            def shoot():
                self.keep.remove(cd)
                self.busy = False
                try:
                    self.new_image(grab_rect(rect), dpr, "area", screen)
                except CaptureError as exc:
                    self.error("Capture failed", str(exc))
            cd.finished.connect(shoot)
            cd.start()
        SelectionSession("timer", chosen, self._unbusy, freeze=False).start()

    def capture_scrolling(self):
        if not self._guard():
            return

        def chosen(rect, screen, _img, _dpr):
            ctl = ScrollCapture(rect, screen, on_done=lambda img, dpr, scr: (self._drop(ctl),
                                                                              self.new_image(img, dpr, "scroll", scr)),
                                on_error=lambda msg: (self._drop(ctl), msg and self.error("Scrolling capture", msg)))
            orig_cancel = ctl.cancel

            def cancel():
                orig_cancel()
                self._drop(ctl)
            ctl.cancel = cancel
            ctl.panel.cancel_clicked.disconnect()
            ctl.panel.cancel_clicked.connect(cancel)
            self.keep.append(ctl)
            ctl.show()
        SelectionSession("scroll", chosen, self._unbusy, freeze=False).start()

    def _drop(self, obj):
        self.busy = False
        if obj in self.keep:
            self.keep.remove(obj)

    def record_screen(self):
        if self.rec.recording or self.rec.countdown is not None:
            self.rec.stop()
        elif self.rec.panel is not None:
            self.rec.cancel()
        elif not self.busy:
            self.rec.begin()

    # ------------------------------------------------------------ pipeline
    def new_image(self, img: QImage, dpr: float, kind: str, screen=None):
        if img is None or img.isNull():
            return
        try:
            path = finish(img, dpr, kind, screen)
        except CaptureError as exc:
            self.error("Could not save the capture", str(exc))
            return
        if self.s.get("advanced/retina_1x"):
            dpr = 1.0
        self._deliver(Capture(path, "image", dpr=dpr))

    def add_media(self, path: Path, kind: str):
        self._deliver(Capture(Path(path), kind, duration=media_duration(path), dpr=1.0), sound=False)

    def _deliver(self, cap: Capture, sound: bool = True, automatic: bool = True):
        if sound and self.s.get("general/sound"):
            snd = SOUND if os.path.exists(SOUND) else "/System/Library/Sounds/Tink.aiff"
            QProcess.startDetached("/usr/bin/afplay", [snd])
        self.last_capture = cap
        self.history.add(cap.path, cap.kind)
        card = self.quick.add(cap) if self.s.get("general/after_overlay") or not automatic else None
        if not automatic:                    # not a new capture: skip the "After capture" actions
            return
        if self.s.get("general/after_copy"):
            self.copy_capture(cap, None)
        if self.s.get("general/after_save"):
            self.save_capture(cap, card, quiet=True)
        if self.s.get("general/after_upload"):
            self.upload_capture(cap, card)
        if self.s.get("general/after_annotate") and not cap.is_video:
            self.edit_capture(cap, card)

    # ------------------------------------------------------------ card actions
    def _card_feedback(self, card: Card | None, text: str, close: bool = True):
        if card is not None and card in self.quick.cards:
            card.set_status(text)
            if close:
                QTimer.singleShot(750, card.dismiss)
            else:
                QTimer.singleShot(1200, lambda: card.set_status(None))
        else:
            self.hud.message(text)

    def copy_capture(self, cap: Capture, card: Card | None):
        cb = QApplication.clipboard()
        if cap.is_video:
            from PySide6.QtCore import QMimeData
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(cap.current_path))])
            cb.setMimeData(mime)
        else:
            cb.setImage(QImage(str(cap.current_path)))
        self._card_feedback(card, "Copied")

    def save_capture(self, cap: Capture, card: Card | None, ask: bool = False, quiet: bool = False):
        if cap.saved_path and cap.saved_path.exists() and not ask:
            self._card_feedback(card, "Saved")
            return
        default = unique_path(save_dir(folder_kind(cap.path)), cap.path.name)
        if ask or self.s.get("advanced/ask_name"):
            macos.activate_app()
            name, _ = QFileDialog.getSaveFileName(None, "Save Capture", str(default))
            if not name:
                return
            dest = Path(name)
        else:
            dest = default
        try:
            shutil.copy2(cap.path, dest)
        except OSError as exc:
            if dest != cap.path:
                dest.unlink(missing_ok=True)     # a half-copied file
            self.error("Could not save", disk_full_text(dest.parent, cap.path.stat().st_size) or str(exc))
            return
        cap.saved_path = dest
        self.history.replace(cap.path, dest)
        if not quiet:
            self._card_feedback(card, "Saved")

    def edit_capture(self, cap: Capture, card: Card | None):
        if cap.is_video:
            self.trim_capture(cap, card)
            return
        ed = Editor(QImage(str(cap.path)), cap.dpr, app=self, source_path=cap.current_path)
        self.keep.append(ed)
        ed.trash_requested.connect(lambda: self.trash_capture(cap))

        def done(img: QImage):
            img.save(str(cap.path))
            if cap.saved_path and cap.saved_path.exists():
                img.save(str(cap.saved_path))
            live = self.quick.card_for(cap)
            if live is not None:
                live.reload()
                self.quick.relayout()
            else:
                self.quick.add(cap)
        ed.done.connect(done)
        ed.destroyed.connect(lambda: ed in self.keep and self.keep.remove(ed))
        ed.open()

    def trash_capture(self, cap: Capture):
        """Markup's Trash button: move the screenshot (and any saved copy) to the Finder Trash."""
        moved = False
        for path in {cap.path, cap.saved_path} - {None}:
            if path.exists() and QFile.moveToTrash(str(path)):
                moved = True
            self.history.remove(path)
        live = self.quick.card_for(cap)
        if live is not None:
            live.dismiss()
        if self.last_capture is cap:
            self.last_capture = None
        self.hud.message("Moved to Trash" if moved else "Removed")

    def trim_capture(self, cap: Capture, card: Card | None):
        dlg = TrimDialog(cap.path)
        self.keep.append(dlg)

        def trimmed(start, end):
            tmp = cap.path.with_name(cap.path.stem + " trimmed" + cap.path.suffix)
            job = FFJob(trim_args(cap.path, start, end, cap.kind == "gif"), tmp, end - start)
            self.keep.append(job)
            self.hud.progress("Trimming…", 0.0)
            job.progress.connect(lambda v: self.hud.progress("Trimming…", v))

            def ok(_p):
                os.replace(tmp, cap.path)
                cap.duration = media_duration(cap.path)
                self.hud.message("Trimmed")
                live = self.quick.card_for(cap)
                if live is not None:
                    live.reload()
                self.keep.remove(job)

            def bad(msg):
                self.hud.hide()
                self.keep.remove(job)
                if msg != "cancelled":
                    self.error("Trim failed", msg)
            job.finished.connect(ok)
            job.failed.connect(bad)
            job.start()
        dlg.trimmed.connect(trimmed)
        dlg.finished.connect(lambda _r: dlg in self.keep and self.keep.remove(dlg))
        dlg.show()
        dlg.raise_()
        macos.activate_app()

    def pin_capture(self, cap: Capture):
        self.pin_image(QImage(str(cap.current_path)), cap.dpr)

    def pin_image(self, img: QImage, dpr: float = 2.0):
        if img.isNull():
            return
        PinWindow(img, dpr, app=self).show_at_center()

    def pin_last(self):
        if self.last_capture and not self.last_capture.is_video:
            self.pin_capture(self.last_capture)

    # ------------------------------------------------------------ share with a link
    def upload_capture(self, cap: Capture, card: Card | None, smallest: bool = False):
        def again(smallest=smallest):
            self.upload_capture(cap, card, smallest)
        if not self._cloud_ready(again):
            return
        path = cap.current_path
        if not path.exists():
            self.error("The capture was not uploaded", "Its file has been moved or deleted.")
            return
        up = cloud.upload_task(path, smallest)
        self._track(up, card)

        def done(link):
            QApplication.clipboard().setText(link)
            text = f"Link copied · {up.saved}% smaller" if up.saved else "Link copied"
            self._card_feedback(card, text, close=self.s.get("quick/delete_after_upload"))
            if self.drive_win is not None:
                self.drive_win.reload()
            if up.warning:
                self.error("The link is private", up.warning)
        up.done.connect(done)
        up.failed.connect(lambda msg: self._upload_failed(up, msg, card, again,
                                                          can_shrink=not smallest and optimize.possible(path)))
        up.start()

    def upload_path(self, path: Path):
        self.upload_capture(Capture(Path(path)), None)

    def _track(self, task: net.Task, card: Card | None, label: str = "Uploading…"):
        """Show an upload on its card (or the HUD) until it ends, with a way to cancel it."""
        fraction = [0.0]
        timer = QTimer(self, interval=500)

        def show(value=None):
            if value is not None:
                fraction[0] = value
            if task.cancelled.is_set():
                return
            text = STAGES.get(task.stage, label)
            if card is not None and card in self.quick.cards:
                card.set_status(text, fraction[0])
            else:
                self.hud.progress(text, fraction[0] or None)

        def cancel():
            task.cancel()
            end()
            if card is not None and card in self.quick.cards:
                card.set_status(None)
            else:
                self.hud.message("Upload cancelled", icon="close")

        def end(*_):
            timer.stop()
            if timer in self.keep:
                self.keep.remove(timer)
                timer.deleteLater()
            if card is not None:
                card.on_cancel = None
            if self.hud.on_cancel is cancel:
                self.hud.on_cancel = None
        self.keep.append(timer)
        timer.timeout.connect(show)
        task.progress.connect(show)
        task.done.connect(end)
        task.failed.connect(end)
        if card is not None and card in self.quick.cards:
            card.on_cancel = cancel
        else:
            self.hud.on_cancel = cancel
        show(0.0)
        timer.start()

    def _upload_failed(self, task: net.Task, msg: str, card: Card | None, again, can_shrink: bool):
        """Say what went wrong and offer what can be done about it. The capture itself is never touched."""
        if task.kind == "cancelled":
            return
        self.hud.hide()
        live = card if card is not None and card in self.quick.cards else None
        if live is not None:
            live.set_status("Not uploaded", error=True)
        if task.kind == "signin":
            self._cloud_ready(again)
            return
        if live is not None and self.asking:     # e.g. five cards and no Wi-Fi: one question is enough
            return
        drive = cloud.provider() == "gdrive"
        title = {"offline": "You're offline", "weak": "The connection is too weak",
                 "full": "Your Google Drive is full" if drive else "Your server is full",
                 "too_big": "This capture is too big"}.get(task.kind, "The capture was not uploaded")
        buttons = ["Try Again"]
        if can_shrink and task.kind in ("weak", "full", "too_big"):
            buttons.insert(0, "Optimize and Try Again")
        if task.kind == "full" and drive:
            buttons.append("Manage Storage")
        choice = self.ask(title, f"{msg}\n\nThe capture is still on your Mac.", buttons)
        if choice == "Try Again":
            again()
        elif choice == "Optimize and Try Again":
            again(smallest=True)
        elif choice == "Manage Storage":
            QDesktopServices.openUrl(QUrl(STORAGE_URL))

    def ask(self, title: str, text: str, buttons: list[str]) -> str:
        """A question with a Cancel button. Returns the label that was clicked, or ''."""
        macos.activate_app()
        box = QMessageBox(QMessageBox.Warning, APP_NAME, title)
        box.setInformativeText(text)
        made = {box.addButton(label, QMessageBox.AcceptRole): label for label in buttons}
        box.setDefaultButton(next(iter(made)))
        box.addButton(QMessageBox.Cancel)
        self.asking = True
        try:
            box.exec()
        finally:
            self.asking = False
        return made.get(box.clickedButton(), "")

    def _cloud_ready(self, then=None) -> bool:
        """Can PyShot upload right now? If not, ask the user to sign in; `then` runs once they have."""
        if cloud.configured():
            return True
        if cloud.provider() != "gdrive":
            if self.ask("Uploads need a server.", "PyShot sends captures only to an upload URL you choose. Set one in "
                        "Preferences → Cloud.", ["Open Preferences"]):
                self.open_preferences(page="Cloud")
            return False
        account = gdrive.account()
        if account.connecting:
            if then is not None:
                self.after_sign_in.append(then)
            return False
        if self.asking:
            return False
        if not account.can_sign_in:
            if self.ask("Set up Google Drive to share with a link", "PyShot needs a Google client file once, before you "
                        "can sign in. Preferences → Cloud shows you how to get it.", ["Open Preferences"]):
                self.open_preferences(page="Cloud")
        elif self.ask("Sign in with Google to share with a link", "PyShot uploads the capture to your own Google Drive "
                      "and copies its link. It can only reach files it uploaded.", ["Sign In with Google"]):
            if then is not None:
                self.after_sign_in.append(then)
            self.sign_in()
        return False

    def sign_in(self):
        account = gdrive.account()
        self.hud.progress("Waiting for Google…", None)
        self.hud.on_cancel = account.cancel_connect
        account.connect_account(lambda url: QDesktopServices.openUrl(QUrl(url)))

    def _signed_in(self):
        self.hud.on_cancel = None
        self.hud.message("Signed in")
        waiting, self.after_sign_in = self.after_sign_in, []
        for go_on in waiting:
            go_on()

    def _not_signed_in(self):
        self.hud.on_cancel = None
        self.hud.hide()
        self.after_sign_in.clear()

    # ------------------------------------------------------------ Google Drive
    def open_drive(self):
        from .drive_ui import DriveLibrary
        if self.drive_win is None:
            self.drive_win = DriveLibrary(self)
            self.drive_win.edit_requested.connect(self.edit_drive_file)
            self.drive_win.destroyed.connect(lambda: setattr(self, "drive_win", None))
        self.drive_win.open()

    def edit_drive_file(self, f: gdrive.DriveFile, data: bytes):
        """Mark up a capture that is already shared. Done replaces it in Drive, so its link stays the same."""
        img = QImage.fromData(data)
        if img.isNull():
            self.error("Could not open the image", f"PyShot cannot read “{f.name}”.")
            return
        ed = Editor(img, 2.0 if img.width() > 2400 else 1.0, title=f.name, app=self)
        self.keep.append(ed)
        ed.done.connect(lambda out: self._replace_drive_file(f, out))
        ed.destroyed.connect(lambda: ed in self.keep and self.keep.remove(ed))
        ed.open()

    def _replace_drive_file(self, f: gdrive.DriveFile, img: QImage):
        ext, fmt = {"image/jpeg": ("jpg", "JPEG"), "image/webp": ("webp", "WEBP")}.get(f.mime, ("png", "PNG"))
        path = new_capture_path(ext, prefix="Edited")
        if not img.save(str(path), fmt, {"JPEG": 92, "WEBP": 100}.get(fmt, -1)):     # WebP 100 is lossless
            path.unlink(missing_ok=True)
            self.error("Could not save the edit", disk_full_text(path.parent) or f"PyShot could not write {path.name}.")
            return
        self._send_edit(f, img, path, None)

    def _send_edit(self, f: gdrive.DriveFile, img: QImage, path: Path, kept: Capture | None):
        task = gdrive.account().task(lambda drive, t: drive.replace(f.id, path, t))
        self._track(task, None, "Updating…")

        def done(new: gdrive.DriveFile):
            card = self.quick.card_for(kept) if kept is not None else None
            if card is not None:
                card.dismiss()
            self.history.remove(path)
            path.unlink(missing_ok=True)
            self.hud.message("Updated, same link")
            if self.drive_win is not None:
                self.drive_win.file_replaced(new, img)

        def failed(msg):
            self.hud.hide()
            cap = kept
            if cap is None:                  # keep the edit on a card: it exists nowhere else
                cap = Capture(path, "image", dpr=1.0)
                self._deliver(cap, sound=False, automatic=False)

            def again():
                self._send_edit(f, img, path, cap)
            if task.kind == "cancelled":
                return
            if task.kind == "signin":
                self._cloud_ready(again)
            elif self.ask("Google Drive was not updated", f"{msg}\n\nThe link still shows the old version. Your edit is "
                          "on a card, so nothing is lost.", ["Try Again"]):
                again()
        task.done.connect(done)
        task.failed.connect(failed)
        task.start()

    # ------------------------------------------------------------ files
    def open_file(self):
        macos.activate_app()
        name, _ = QFileDialog.getOpenFileName(None, "Open Image", str(save_dir()),
                                              "Images (*.png *.jpg *.jpeg *.gif *.tiff *.heic *.bmp *.webp)")
        if name:
            img = QImage(name)
            if not img.isNull():
                self.annotate_image(img, 2.0 if img.width() > 2400 else 1.0)

    def pin_file(self):
        macos.activate_app()
        name, _ = QFileDialog.getOpenFileName(None, "Pin Image", str(save_dir()),
                                              "Images (*.png *.jpg *.jpeg *.gif *.tiff *.heic *.bmp *.webp)")
        if name:
            img = QImage(name)
            self.pin_image(img, 2.0 if img.width() > 2400 else 1.0)

    def annotate_image(self, img: QImage, dpr: float):
        ed = Editor(img, dpr, app=self)
        self.keep.append(ed)

        def done(out: QImage):
            path = new_capture_path("png", prefix="Annotated")
            out.save(str(path))
            self.history.add(path, "image")
            self.last_capture = Capture(path, "image", dpr=dpr)
            self.quick.add(self.last_capture)
        ed.done.connect(done)
        ed.destroyed.connect(lambda: ed in self.keep and self.keep.remove(ed))
        ed.open()

    def save_image_as(self, img: QImage, parent=None):
        macos.activate_app()
        default = unique_path(save_dir(), make_filename("png"))
        name, _ = QFileDialog.getSaveFileName(parent, "Save Image", str(default), "PNG (*.png);;JPEG (*.jpg)")
        if name:
            img.save(name)
            self.hud.message("Saved")

    def open_captures_folder(self):
        images, videos = save_dir("images"), save_dir("videos")
        subprocess.run(["open", str(images.parent if images.parent == videos.parent else images)])

    def reveal(self, path: Path):
        subprocess.run(["open", "-R", str(path)])

    def reopen(self, item: dict):
        p = Path(item["path"])
        if p.exists():
            cap = Capture(p, item.get("kind", "image"), saved_path=p if p.parent != CAPTURES_DIR else None)
            if cap.is_video:
                cap.duration = media_duration(p)
            self.quick.add(cap)

    # ------------------------------------------------------------ misc
    def open_preferences(self, page: str | None = None):
        from .preferences import PAGES, Preferences
        if self.prefs is None:
            self.prefs = Preferences(self)
            self.prefs.destroyed.connect(lambda: setattr(self, "prefs", None))
        if page:
            idx = [t for t, _i in PAGES].index(page)
            self.prefs.stack.setCurrentIndex(idx)
        self.prefs.open()

    def error(self, title: str, message: str):
        if "No space left on device" in message:
            message = disk_full_text(CAPTURES_DIR, 10 ** 15)
        macos.activate_app()
        if message == "permission":
            box = QMessageBox(QMessageBox.Warning, APP_NAME, "PyShot needs Screen Recording permission.")
            box.setInformativeText("Open System Settings → Privacy & Security → Screen & System Audio Recording, "
                                   "enable the app that runs PyShot (PyShot, or your Terminal), then try again.")
            go = box.addButton("Open System Settings", QMessageBox.AcceptRole)
            box.addButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is go:
                QDesktopServices.openUrl(QUrl(PRIVACY_URL))
            return
        QMessageBox.warning(None, f"{APP_NAME} — {title}", message)

    def handle_command(self, cmd: str):
        cmd = cmd.strip()
        if cmd in COMMANDS:
            QTimer.singleShot(0, self.actions[COMMANDS[cmd]])
        elif cmd == "prefs":
            self.open_preferences()
        elif cmd.startswith("open "):
            img = QImage(cmd[5:])
            if not img.isNull():
                self.annotate_image(img, 2.0 if img.width() > 2400 else 1.0)
        elif cmd == "quit":
            self.quit()

    def quit(self):
        if self.rec.recording:
            self.rec.stop()
        self.desktop.set_hidden(False)
        self.hotkeys.unregister_all()
        self.tray.hide()
        self.qapp.quit()


# ---------------------------------------------------------------- entry point

def _send_to_running(command: str) -> bool:
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if not sock.waitForConnected(400):
        return False
    sock.write(command.encode())
    sock.flush()
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    return True


def _receive_commands(name: str, handle) -> QLocalServer:
    server = QLocalServer()
    server.listen(name)

    def incoming():
        conn = server.nextPendingConnection()

        def read():
            cmd = bytes(conn.readAll()).decode(errors="ignore")
            # Not from in here: a command may open a dialog, and the connection is gone by the time it closes.
            QTimer.singleShot(0, lambda: handle(cmd))
        conn.readyRead.connect(read)
        conn.disconnected.connect(conn.deleteLater)
    server.newConnection.connect(incoming)
    return server


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="pyshot", description="PyShot — screenshots, recordings and annotations")
    parser.add_argument("--capture", choices=sorted(COMMANDS), help="trigger a capture in the running PyShot")
    parser.add_argument("--open", metavar="IMAGE", help="open an image in the annotate tool")
    parser.add_argument("--prefs", action="store_true", help="open Preferences")
    parser.add_argument("--quit", action="store_true", help="quit the running PyShot")
    args = parser.parse_args(argv)
    command = (args.capture or ("prefs" if args.prefs else None) or ("quit" if args.quit else None)
               or (f"open {os.path.abspath(args.open)}" if args.open else None))

    QApplication.setApplicationName(APP_NAME)
    QApplication.setOrganizationName(APP_NAME)
    qapp = QApplication(sys.argv[:1])
    qapp.setQuitOnLastWindowClosed(False)
    qapp.setWindowIcon(QIcon(icons.app_icon_pixmap(256)))

    if _send_to_running(command or "noop"):
        return 0
    if command == "quit":
        return 0
    if not QSystemTrayIcon.isSystemTrayAvailable():
        print("PyShot needs a menu bar (system tray).", file=sys.stderr)
        return 1

    app = PyShotApp(qapp)
    QLocalServer.removeServer(SERVER_NAME)
    app.commands = _receive_commands(SERVER_NAME, app.handle_command)

    if command:
        QTimer.singleShot(400, lambda: app.handle_command(command))
    print(f"{APP_NAME} is running in the menu bar.", flush=True)
    return qapp.exec()
