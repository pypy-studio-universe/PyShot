"""Thin PyObjC helpers. Everything degrades to a no-op if PyObjC is missing."""
from __future__ import annotations

import sys

try:
    import objc  # type: ignore
    from AppKit import (  # type: ignore
        NSApplication,
        NSScreen,
        NSWorkspace,
    )
    import Quartz  # type: ignore

    HAVE_OBJC = sys.platform == "darwin"
except Exception:  # pragma: no cover - non-mac / missing deps
    HAVE_OBJC = False

LEVELS = {
    "normal": 0,
    "floating": 3,
    "status": 25,
    "popup": 101,
    "screensaver": 1000,
}

CAN_JOIN_ALL_SPACES = 1 << 0
STATIONARY = 1 << 4
IGNORES_CYCLE = 1 << 6
FULLSCREEN_AUXILIARY = 1 << 8


def nswindow(widget):
    if not HAVE_OBJC:
        return None
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.platformName() != "cocoa":  # e.g. offscreen tests: winId() is not an NSView
        return None
    try:
        view = objc.objc_object(c_void_p=int(widget.winId()))
        return view.window()
    except Exception:
        return None


def float_window(widget, level: str | int = "floating", all_spaces: bool = True,
                 exclude_from_capture: bool = False, shadow: bool | None = None) -> None:
    """Raise a (shown) Qt window to a Cocoa window level and pin it to every Space."""
    win = nswindow(widget)
    if win is None:
        return
    try:
        lvl = LEVELS.get(level, level) if isinstance(level, str) else level
        if level == "desktop_icons":
            lvl = Quartz.CGWindowLevelForKey(Quartz.kCGDesktopIconWindowLevelKey) + 1
        win.setLevel_(lvl)
        if all_spaces:
            win.setCollectionBehavior_(CAN_JOIN_ALL_SPACES | STATIONARY | IGNORES_CYCLE | FULLSCREEN_AUXILIARY)
        win.setHidesOnDeactivate_(False)
        if exclude_from_capture:
            win.setSharingType_(0)  # NSWindowSharingNone
        if shadow is not None:
            win.setHasShadow_(bool(shadow))
            if shadow:
                win.invalidateShadow()
    except Exception:
        pass


def set_click_through(widget, enabled: bool) -> None:
    win = nswindow(widget)
    if win is not None:
        try:
            win.setIgnoresMouseEvents_(bool(enabled))
        except Exception:
            pass


def hide_dock_icon() -> None:
    if HAVE_OBJC:
        try:
            NSApplication.sharedApplication().setActivationPolicy_(1)  # Accessory
        except Exception:
            pass


def activate_app() -> None:
    if HAVE_OBJC:
        try:
            NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        except Exception:
            pass


def has_screen_permission() -> bool:
    if not HAVE_OBJC:
        return True
    try:
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception:
        return True


def request_screen_permission() -> bool:
    if not HAVE_OBJC:
        return True
    try:
        return bool(Quartz.CGRequestScreenCaptureAccess())
    except Exception:
        return True


def wallpaper_for(qscreen) -> str | None:
    """Path of the desktop picture shown on a given QScreen."""
    if not HAVE_OBJC:
        return None
    try:
        g = qscreen.geometry()
        best = None
        for ns in NSScreen.screens():
            f = ns.frame()
            if int(f.size.width) == g.width() and int(f.size.height) == g.height():
                if best is None or int(f.origin.x) == g.x():
                    best = ns
        best = best or NSScreen.mainScreen()
        url = NSWorkspace.sharedWorkspace().desktopImageURLForScreen_(best)
        return str(url.path()) if url is not None else None
    except Exception:
        return None


class RecordingStatusItem:
    """A separate menu-bar item showing '◼ 0:12' while recording; clicking it stops the recording."""

    _target_cls = None

    def __init__(self, on_click):
        self.item = None
        if not HAVE_OBJC:
            return
        try:
            from AppKit import NSObject, NSStatusBar

            if RecordingStatusItem._target_cls is None:
                class PyShotStatusTarget(NSObject):
                    def clicked_(self, _sender):
                        cb = getattr(self, "_cb", None)
                        if cb:
                            cb()
                RecordingStatusItem._target_cls = PyShotStatusTarget
            self.target = RecordingStatusItem._target_cls.alloc().init()
            self.target._cb = on_click
            self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)  # variable length
            button = self.item.button()
            button.setTarget_(self.target)
            button.setAction_("clicked:")
            button.setToolTip_("Stop recording")
            self.set_time(0)
        except Exception:
            self.item = None

    def set_time(self, secs: int) -> None:
        if self.item is not None:
            try:
                self.item.button().setTitle_(f"\u25FC {secs // 60}:{secs % 60:02d}")
            except Exception:
                pass

    def remove(self) -> None:
        if self.item is not None:
            try:
                from AppKit import NSStatusBar
                NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
            except Exception:
                pass
            self.item = None


# ---------------------------------------------------------------- SF Symbols, glass, share sheet

_sf_cache: dict = {}


def sf_symbol_png(name: str, rgba: tuple[int, int, int, int], point_size: float, box: int, scale: int = 2,
                  weight: float = 0.0) -> bytes | None:
    """Render an SF Symbol (tinted) into PNG bytes of box×box points at `scale`. None if unavailable."""
    if not HAVE_OBJC:
        return None
    key = (name, rgba, point_size, box, scale, weight)
    if key in _sf_cache:
        return _sf_cache[key]
    try:
        from AppKit import (NSBitmapImageRep, NSColor, NSGraphicsContext, NSImage, NSImageSymbolConfiguration,
                            NSRectFillUsingOperation)
        from Foundation import NSMakeRect
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
        if img is None:
            _sf_cache[key] = None
            return None
        cfg = NSImageSymbolConfiguration.configurationWithPointSize_weight_scale_(point_size, weight, 2)
        img = img.imageWithSymbolConfiguration_(cfg) or img
        sz = img.size()
        px = box * scale
        rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(  # noqa: E501
            None, px, px, 8, 4, True, False, "NSDeviceRGBColorSpace", 0, 0)
        ctx = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(ctx)
        w, h = sz.width * scale, sz.height * scale
        if w > px or h > px:
            f = min(px / w, px / h)
            w, h = w * f, h * f
        rect = NSMakeRect((px - w) / 2, (px - h) / 2, w, h)
        img.drawInRect_(rect)
        NSColor.colorWithSRGBRed_green_blue_alpha_(rgba[0] / 255, rgba[1] / 255, rgba[2] / 255, rgba[3] / 255).set()
        NSRectFillUsingOperation(NSMakeRect(0, 0, px, px), 5)  # NSCompositingOperationSourceAtop
        NSGraphicsContext.restoreGraphicsState()
        data = rep.representationUsingType_properties_(4, None)  # NSBitmapImageFileTypePNG
        out = bytes(data) if data is not None else None
    except Exception:
        out = None
    _sf_cache[key] = out
    return out


def add_glass_background(widget, radius: float = 26.0) -> bool:
    """Put the system Liquid Glass (or HUD vibrancy) material behind a translucent, frameless Qt window."""
    win = nswindow(widget)
    if win is None:
        return False
    try:
        import AppKit
        content = win.contentView()
        frame_view = content.superview()
        if frame_view is None:
            return False
        if getattr(widget, "_pyshot_glass", None) is not None:
            return True
        bounds = content.frame()
        if hasattr(AppKit, "NSGlassEffectView"):
            fx = AppKit.NSGlassEffectView.alloc().initWithFrame_(bounds)
            fx.setCornerRadius_(radius)
            try:
                fx.setTintColor_(AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(0.11, 0.11, 0.12, 0.55))
            except Exception:
                pass
        else:
            fx = AppKit.NSVisualEffectView.alloc().initWithFrame_(bounds)
            fx.setMaterial_(13)       # HUDWindow
            fx.setBlendingMode_(0)    # behind window
            fx.setState_(1)           # active
            fx.setWantsLayer_(True)
            fx.layer().setCornerRadius_(radius)
            fx.layer().setMasksToBounds_(True)
        fx.setAutoresizingMask_(2 | 16)  # width + height sizable
        frame_view.addSubview_positioned_relativeTo_(fx, -1, content)  # NSWindowBelow
        win.setOpaque_(False)
        win.setBackgroundColor_(AppKit.NSColor.clearColor())
        win.setHasShadow_(True)
        win.invalidateShadow()
        widget._pyshot_glass = fx
        return True
    except Exception:
        return False


def share_files(widget, paths: list[str], anchor) -> bool:
    """Show the system Share picker (AirDrop, Messages, Mail, Notes…) under a QRect anchor in `widget`'s window."""
    win = nswindow(widget)
    if win is None:
        return False
    try:
        from AppKit import NSSharingServicePicker
        from Foundation import NSMakeRect, NSURL
        items = [NSURL.fileURLWithPath_(p) for p in paths]
        picker = NSSharingServicePicker.alloc().initWithItems_(items)
        view = win.contentView()
        top_left = widget.mapTo(widget.window(), anchor.topLeft())
        h = view.frame().size.height
        y = top_left.y() if view.isFlipped() else h - top_left.y() - anchor.height()
        picker.showRelativeToRect_ofView_preferredEdge_(NSMakeRect(top_left.x(), y, anchor.width(),
                                                                   anchor.height()), view, 1)  # NSMinYEdge
        widget._pyshot_picker = picker  # keep alive while shown
        return True
    except Exception:
        return False
