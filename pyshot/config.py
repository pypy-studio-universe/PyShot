"""Settings, defaults and well-known paths."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Signal

APP_SUPPORT = Path.home() / "Library" / "Application Support" / "PyShot"
CAPTURES_DIR = APP_SUPPORT / "Captures"
HISTORY_FILE = APP_SUPPORT / "history.json"

# Carbon modifier masks (what hotkeys.py registers)
CMD, SHIFT, OPT, CTRL = 0x0100, 0x0200, 0x0800, 0x1000

# mac virtual key codes for the default shortcuts
KC = {"1": 0x12, "2": 0x13, "3": 0x14, "4": 0x15, "5": 0x17, "6": 0x16,
      "7": 0x1A, "8": 0x1C, "9": 0x19, "0": 0x1D}


def _sc(key: str, mods: int = CTRL | SHIFT) -> str:
    """Shortcut string: '<carbon mods>:<keycode>:<label>'."""
    return f"{mods}:{KC[key]}:{key}"


ACTIONS = [
    # id, menu title, default shortcut
    ("capture_area", "Capture Area", _sc("4")),
    ("capture_fullscreen", "Capture Fullscreen", _sc("3")),
    ("capture_window", "Capture Window", _sc("5")),
    ("capture_scrolling", "Scrolling Capture", _sc("7")),
    ("self_timer", "Self-Timer", _sc("8")),
    ("record_screen", "Record Screen", _sc("6")),
    ("pin_last", "Pin Last Capture", _sc("9")),
    ("toggle_desktop", "Hide Desktop Icons", _sc("0")),
]

DEFAULTS: dict[str, object] = {
    # General
    "general/save_dir": str(Path.home() / "Desktop"),
    "general/format": "png",
    "general/after_overlay": True,
    "general/after_copy": False,
    "general/after_save": False,
    "general/after_annotate": False,
    "general/after_upload": False,
    "general/sound": True,
    "general/login": False,
    # Wallpaper (backdrop for window captures)
    "wallpaper/mode": "none",        # none | gradient | desktop
    "wallpaper/gradient": 0,
    "wallpaper/padding": 64,
    "wallpaper/shadow": True,
    # Quick Access overlay
    "quick/position": "left",        # left | right
    "quick/size": 100,               # percent
    "quick/autoclose": 0,            # seconds, 0 = never
    "quick/autoclose_action": "close",  # close | save
    "quick/display": "active",       # active | main
    "quick/delete_after_drag": True,
    "quick/delete_after_upload": True,
    # Recording
    "recording/show_time": True,
    "recording/retina_1x": False,
    "recording/clicks": False,
    "recording/cursor": True,
    "recording/countdown": 3,
    "recording/video_fps": 30,
    "recording/gif_fps": 15,
    "recording/gif_quality": 70,
    "recording/gif_width": 800,      # 0 = original
    "recording/audio": "",           # avfoundation audio device name ('' = none)
    # Annotate
    "annotate/color": "#FF375F",
    "annotate/width": 4,
    "annotate/font_size": 28,
    # Cloud
    "cloud/url": "",
    "cloud/field": "file",
    "cloud/headers": "",
    "cloud/json_key": "url",
    # Advanced
    "advanced/filename": "PyShot {date} at {time}",
    "advanced/ask_name": False,
    "advanced/timer": 5,
    "advanced/cursor": False,
    "advanced/crosshair": True,
    "advanced/magnifier": True,
    "advanced/freeze": True,
    "advanced/retina_1x": False,
    "advanced/border": False,
    "desktop/double_click_show": True,
}
for _id, _title, _sc_default in ACTIONS:
    DEFAULTS[f"shortcuts/{_id}"] = _sc_default


class Settings(QObject):
    """Typed wrapper around QSettings. Emits `changed(key)` on every write."""

    changed = Signal(str)

    def __init__(self):
        super().__init__()
        # the (org, app) constructor always uses the native plist; pass the format so tests can redirect it
        self._q = QSettings(QSettings.defaultFormat(), QSettings.UserScope, "PyShot", "PyShot")

    def get(self, key: str):
        default = DEFAULTS.get(key)
        value = self._q.value(key, default)
        if value is None:
            return default
        if isinstance(default, bool):
            if isinstance(value, str):
                return value.lower() in ("1", "true", "yes")
            return bool(value)
        if isinstance(default, int) and not isinstance(default, bool):
            try:
                return int(value)
            except (TypeError, ValueError):
                return default
        return value

    def set(self, key: str, value) -> None:
        if self.get(key) == value:
            return
        self._q.setValue(key, value)
        self._q.sync()
        self.changed.emit(key)

    def reset(self, prefix: str) -> None:
        for key in DEFAULTS:
            if key.startswith(prefix):
                self._q.remove(key)
                self.changed.emit(key)
        self._q.sync()


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def ensure_dirs() -> None:
    CAPTURES_DIR.mkdir(parents=True, exist_ok=True)


def make_filename(ext: str, prefix: str | None = None, when: datetime | None = None) -> str:
    """Render the user's file-name pattern, e.g. 'PyShot 2026-12-21 at 22.41.05.png'."""
    when = when or datetime.now()
    pattern = settings().get("advanced/filename") or DEFAULTS["advanced/filename"]
    try:
        name = pattern.format(date=when.strftime("%Y-%m-%d"), time=when.strftime("%H.%M.%S"),
                              year=when.year, month=f"{when.month:02d}", day=f"{when.day:02d}")
    except (KeyError, IndexError, ValueError):
        name = f"PyShot {when:%Y-%m-%d at %H.%M.%S}"
    if prefix:
        name = f"{prefix} {name}"
    name = name.replace("/", "-").replace(":", ".").strip() or "PyShot"
    return f"{name}.{ext}"


def unique_path(directory: Path, filename: str) -> Path:
    path = Path(directory) / filename
    stem, suffix = path.stem, path.suffix
    n = 2
    while path.exists():
        path = Path(directory) / f"{stem} ({n}){suffix}"
        n += 1
    return path


def new_capture_path(ext: str, prefix: str | None = None) -> Path:
    ensure_dirs()
    return unique_path(CAPTURES_DIR, make_filename(ext, prefix))


def save_dir() -> Path:
    d = Path(os.path.expanduser(settings().get("general/save_dir")))
    d.mkdir(parents=True, exist_ok=True)
    return d
