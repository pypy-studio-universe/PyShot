# PyShot — concept & feature analysis

Source: `clean-shot-x.mp4` (2:36 product tour of a macOS screenshot app).
PyShot is an original Python app that delivers the same *workflow*, with its own
name, look and code. It is an independent project, not affiliated with or endorsed by
the makers of that app or by Apple.

## The concept

**Capture → Quick Access overlay → act.** The video sells one idea: a
screenshot should never be a file you go hunting for on the Desktop. Every
capture (image or recording) lands as a floating card in a stack on the
**left side** of the screen. From that card you can copy, save, annotate, pin,
upload or just drag it straight into another app. Everything is reachable from
a menu-bar icon and global shortcuts, and the app stays out of the way (no Dock
icon).

## Feature map (what the video shows → what PyShot does)

| Time | Seen in the video | PyShot implementation |
|---|---|---|
| 0:00, 2:00 | Floating card bottom-left with **Copy / Save**, corner buttons (close, pin, annotate, upload) | `overlay.py` — Quick Access stack, left (or right) side, hover actions, double-click to annotate, auto-close timer |
| 0:15 | Menu-bar menu: Capture Area, Capture Fullscreen, Capture Window, Scrolling Capture, Self-Timer, Record Screen, Hide Desktop Icons, Open…, Pin to the Screen…, recent captures | `app.py` — tray menu with the same entries + recent-captures list + Preferences |
| 0:03 | Area selection with dimensions | `selector.py` — frozen-screen selector with crosshair, magnifier loupe and live `W × H` label |
| 0:06, 0:18–0:30 | Annotate editor: crop, rectangle, filled rectangle, ellipse, line, arrow, text, pixelate, spotlight, counter, pen, highlighter, colour picker, **Done**, bottom bar with pin / "Drag me" / copy / upload | `editor.py` — QGraphicsScene editor with all of those tools, undo/redo, movable objects, colour + stroke width |
| 0:39 | Drag the card into a chat app (Telegram drop zones) | Cards and the editor's "Drag me" handle start a real file drag; optional *delete after dragging* |
| 0:45 | Screenshot pinned on top of everything | `pin.py` — always-on-top pinned image: move, zoom, opacity, click-through lock |
| 0:48–0:54, 2:24 | "Uploading…" → "Link copied" → link pasted in chat | `cloud.py` — uploads to your Google Drive (`gdrive.py`) or your own endpoint, copies the link |
| 0:12, 1:06, 2:27 | Record panel: mic, settings, `W × H`, fullscreen toggle, **Record GIF / Record Video** | `record_ui.py` + `recorder.py` — region picker, panel, countdown, ffmpeg recording, stop from menu bar or shortcut |
| 1:12 | "Creating a GIF…" progress | GIF export via ffmpeg palette pipeline with a progress HUD |
| 1:15–1:24 | Menu bar shows a stop button and timer while recording | Tray icon turns into a red stop indicator with elapsed time |
| 1:27 | Video trimmer with yellow handles, Trim / Cancel | `record_ui.py` `TrimDialog` — film-strip + range handles + preview player |
| 1:33–1:45 | Messy desktop → clean desktop in one click | `desktop.py` — covers icons with the wallpaper (non-destructive, double-click to show) |
| 1:48–1:57 | Window capture placed on a nice background | Window capture + optional gradient/wallpaper backdrop with padding & shadow |
| 2:06 | Long page captured | `scrolling.py` — scrolling capture with automatic overlap stitching |
| 2:15–2:21 | Preferences: General, Wallpaper, Shortcuts, Quick Access, Recording, Annotate, Cloud, Advanced, About | `preferences.py` — the same nine pages |
| 2:21 | Advanced: file name, ask for name, self-timer interval, cursor, crosshair, Retina → 1x, 1px border, desktop icons | All implemented as settings |

Not copied on purpose: the product name, logo, artwork and visual styling.
Cloud upload goes to your own Google Drive or your own server, so nothing leaves
your machine unless you configure it.

## Default shortcuts

macOS blocks global shortcuts that use only ⌥/⇧, and ⇧⌘3/4/5 belong to the
system, so PyShot defaults to ⌃⇧ + number (all changeable in Preferences):

| Action | Shortcut |
|---|---|
| Capture Fullscreen | ⌃⇧3 |
| Capture Area | ⌃⇧4 |
| Capture Window | ⌃⇧5 |
| Record Screen / Stop | ⌃⇧6 |
| Scrolling Capture | ⌃⇧7 |
| Self-Timer | ⌃⇧8 |
| Pin last capture | ⌃⇧9 |
| Toggle desktop icons | ⌃⇧0 |

## Architecture

```
pyshot/
  app.py          menu-bar app, hotkeys, capture pipeline, single instance
  config.py       settings (QSettings) + defaults + paths
  capture.py      screencapture wrappers, post-processing, file naming
  selector.py     region selector (frozen or live)
  overlay.py      Quick Access cards (left side stack)
  editor.py       Markup editor window, canvas, toolbar (macOS screenshot-editor look)
  markup_items.py shapes, text, loupe, signature, sketch recognition, undo commands
  markup_ui.py    colour / line / text popovers, signature pad
  pin.py          pinned screenshots
  scrolling.py    scrolling capture + numpy stitcher
  recorder.py     ffmpeg screen recording, GIF export, trim
  record_ui.py    record panel, region frame, countdown, trimmer
  desktop.py      hide desktop icons
  cloud.py        picks where to upload; uploader for your own server
  gdrive.py       Google sign-in + Drive client: upload, share, list, edit, delete
  net.py          background tasks, network errors in plain words, cancellable uploads
  optimize.py     smaller copies of images and videos for uploading
  drive_ui.py     Google Drive window and the account rows in Preferences
  keychain.py     Google sign-in stored in the macOS Keychain
  history.py      recent captures
  preferences.py  preferences window
  hotkeys.py      Carbon global hotkeys (ctypes)
  macos.py        PyObjC helpers (window levels, wallpaper, permissions)
  icons.py        vector icons drawn in code
  logo.py         logo geometry, app icon and menu-bar icon
  widgets.py      HUD/toast, countdown, shared styling
```

## Markup editor

The annotate editor reuses the functions and theme of the macOS screenshot Markup editor:

| macOS Markup | PyShot |
|---|---|
| Dark translucent window, rounded corners | Frameless window over `NSGlassEffectView` (falls back to `NSVisualEffectView`), radius 26 |
| SF Symbols toolbar icons | Rendered at run time with `NSImage.imageWithSystemSymbolName` (painted fallback off macOS) |
| Sketch / Draw / Shapes ▾ / Text / Highlight / Sign ▾ | Same order; Sketch recognises lines, rectangles and ovals |
| Shape Style ▾ / Border Color ▾ / Fill Color ▾ / Aa ▾ | Line weight, dash, shadow; 13-colour grid + “No Color”; font, size, B/I/U, alignment, outline |
| Rotate / Crop / Description | Undoable rotate-left and crop; description stored in the PNG |
| Markup toggle / Trash / Share / Done | Hides the markup tools; moves the capture to the Trash; `NSSharingServicePicker` + Copy/Save/Pin/Upload; saves edits |
