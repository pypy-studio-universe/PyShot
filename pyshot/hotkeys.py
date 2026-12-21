"""System-wide hotkeys through Carbon's RegisterEventHotKey (no Accessibility permission needed).

Note: since macOS 15 a hotkey must include ⌘ or ⌃ — ⌥/⇧-only combos are refused by the OS.
"""
from __future__ import annotations

import ctypes
import sys
from typing import Callable

from PySide6.QtCore import QTimer

from .config import CMD, CTRL, OPT, SHIFT

_SYMBOLS = [(CTRL, "⌃"), (OPT, "⌥"), (SHIFT, "⇧"), (CMD, "⌘")]

# mac virtual keycode → label, for displaying shortcuts
KEY_LABELS = {
    0x00: "A", 0x0B: "B", 0x08: "C", 0x02: "D", 0x0E: "E", 0x03: "F", 0x05: "G", 0x04: "H", 0x22: "I",
    0x26: "J", 0x28: "K", 0x25: "L", 0x2E: "M", 0x2D: "N", 0x1F: "O", 0x23: "P", 0x0C: "Q", 0x0F: "R",
    0x01: "S", 0x11: "T", 0x20: "U", 0x09: "V", 0x0D: "W", 0x07: "X", 0x10: "Y", 0x06: "Z",
    0x12: "1", 0x13: "2", 0x14: "3", 0x15: "4", 0x17: "5", 0x16: "6", 0x1A: "7", 0x1C: "8", 0x19: "9", 0x1D: "0",
    0x7A: "F1", 0x78: "F2", 0x63: "F3", 0x76: "F4", 0x60: "F5", 0x61: "F6", 0x62: "F7", 0x64: "F8",
    0x65: "F9", 0x6D: "F10", 0x67: "F11", 0x6F: "F12", 0x31: "Space", 0x24: "↩", 0x30: "⇥",
    0x1B: "-", 0x18: "=", 0x21: "[", 0x1E: "]", 0x29: ";", 0x27: "'", 0x2B: ",", 0x2F: ".", 0x2C: "/",
    0x2A: "\\", 0x32: "`", 0x7B: "←", 0x7C: "→", 0x7D: "↓", 0x7E: "↑",
}


def parse(sc: str) -> tuple[int, int, str] | None:
    """'<mods>:<keycode>:<label>' → (mods, keycode, label). '' means 'no shortcut'."""
    try:
        mods, code, label = sc.split(":", 2)
        return int(mods), int(code), label
    except (ValueError, AttributeError):
        return None


def describe(sc: str) -> str:
    parsed = parse(sc)
    if not parsed:
        return ""
    mods, code, label = parsed
    return "".join(sym for mask, sym in _SYMBOLS if mods & mask) + KEY_LABELS.get(code, label)


def qt_to_carbon_mods(native_mods: int) -> int:
    """NSEvent modifier flags (QKeyEvent.nativeModifiers on macOS) → Carbon masks."""
    out = 0
    if native_mods & (1 << 20):
        out |= CMD
    if native_mods & (1 << 17):
        out |= SHIFT
    if native_mods & (1 << 19):
        out |= OPT
    if native_mods & (1 << 18):
        out |= CTRL
    return out


def _fourcc(s: str) -> int:
    return int.from_bytes(s.encode("ascii"), "big")


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


class _EventHotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_SIGNATURE = _fourcc("PySh")


class HotkeyManager:
    def __init__(self):
        self._callbacks: dict[int, Callable[[], None]] = {}
        self._refs: dict[int, ctypes.c_void_p] = {}
        self._next_id = 1
        self._carbon = None
        self._handler_ref = ctypes.c_void_p()
        self._proc = _HANDLER(self._on_event)  # keep a reference or it gets collected
        self.errors: list[str] = []
        if sys.platform != "darwin":
            return
        try:
            c = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
            c.GetApplicationEventTarget.restype = ctypes.c_void_p
            c.InstallEventHandler.argtypes = [ctypes.c_void_p, _HANDLER, ctypes.c_ulong,
                                              ctypes.POINTER(_EventTypeSpec), ctypes.c_void_p,
                                              ctypes.POINTER(ctypes.c_void_p)]
            c.InstallEventHandler.restype = ctypes.c_int32
            c.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _EventHotKeyID, ctypes.c_void_p,
                                              ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
            c.RegisterEventHotKey.restype = ctypes.c_int32
            c.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
            c.UnregisterEventHotKey.restype = ctypes.c_int32
            c.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                            ctypes.c_ulong, ctypes.c_void_p, ctypes.c_void_p]
            c.GetEventParameter.restype = ctypes.c_int32
            spec = _EventTypeSpec(_fourcc("keyb"), 5)  # kEventClassKeyboard / kEventHotKeyPressed
            status = c.InstallEventHandler(c.GetApplicationEventTarget(), self._proc, 1, ctypes.byref(spec),
                                           None, ctypes.byref(self._handler_ref))
            if status == 0:
                self._carbon = c
            else:
                self.errors.append(f"InstallEventHandler failed ({status})")
        except Exception as exc:  # pragma: no cover
            self.errors.append(f"Carbon unavailable: {exc}")

    @property
    def available(self) -> bool:
        return self._carbon is not None

    def _on_event(self, _call_ref, event, _user):
        hk = _EventHotKeyID()
        status = self._carbon.GetEventParameter(event, _fourcc("----"), _fourcc("hkid"), None,
                                                ctypes.sizeof(hk), None, ctypes.byref(hk))
        if status == 0 and hk.signature == _SIGNATURE:
            cb = self._callbacks.get(hk.id)
            if cb:
                QTimer.singleShot(0, cb)  # leave the Carbon callback quickly
        return 0

    def register(self, shortcut: str, callback: Callable[[], None]) -> bool:
        parsed = parse(shortcut)
        if not parsed or not self._carbon:
            return False
        mods, code, _ = parsed
        hid = self._next_id
        self._next_id += 1
        ref = ctypes.c_void_p()
        status = self._carbon.RegisterEventHotKey(code, mods, _EventHotKeyID(_SIGNATURE, hid),
                                                  self._carbon.GetApplicationEventTarget(), 0, ctypes.byref(ref))
        if status != 0:
            self.errors.append(f"{describe(shortcut)} is unavailable (status {status})")
            return False
        self._callbacks[hid] = callback
        self._refs[hid] = ref
        return True

    def unregister_all(self) -> None:
        if self._carbon:
            for ref in self._refs.values():
                self._carbon.UnregisterEventHotKey(ref)
        self._refs.clear()
        self._callbacks.clear()
        self.errors.clear()
