<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/pyshot-logo-white.svg">
    <img src="assets/brand/pyshot-logo.svg" alt="PyShot logo" width="220">
  </picture>
</p>

<h3 align="center">Screenshots and screen recording for macOS, made with Python</h3>

<p align="center">
  <a href="#install">Install</a> ·
  <a href="#how-to-use">How to use</a> ·
  <a href="docs/guide.md">Feature guide</a> ·
  <a href="#shortcuts">Shortcuts</a> ·
  <a href="https://github.com/pypy-studio-universe/PyShot/raw/main/media/pyshot-intro.mp4">Intro video</a> ·
  <a href="LICENSE">MIT License</a>
</p>

<p align="center">
  <a href="https://github.com/pypy-studio-universe/PyShot/raw/main/media/pyshot-intro.mp4"><img src="docs/images/preview.gif" alt="PyShot capturing an area, marking it up and sharing it with a Google Drive link" width="800"></a>
</p>

<p align="center"><a href="https://github.com/pypy-studio-universe/PyShot/raw/main/media/pyshot-intro.mp4">Download the full 47-second intro with sound</a> (MP4, 5.8 MB)</p>

| Watch | What it covers |
|---|---|
| [Meet PyShot](https://github.com/pypy-studio-universe/PyShot/raw/main/media/pyshot-intro.mp4) | What the app does, in 47 seconds |
| [Install and first steps](https://github.com/pypy-studio-universe/PyShot/raw/main/media/guides/setup.mp4) | From download to your first screenshot |
| [Feature guide](docs/guide.md) | 12 short clips: which problem each feature solves, why you need it and how to use it |

PyShot lives in the menu bar. Every capture appears as a small **Quick Access card on the left side of
the screen**, where you can copy it, save it, drag it into another app, mark it up, pin it or upload it.

## Features

- **Capture** an area, a window, the full screen or a long scrolling page, with an optional self-timer
- **Quick Access cards** that keep recent captures one click away
- **Markup editor** in the style of the macOS screenshot editor: sketch, draw, shapes, text, highlight,
  signature, pixelate, numbered markers, crop, rotate, and undo/redo with a step history
- **Record** an area or the full screen as **MP4 or GIF**, then trim it
- **Pin** a screenshot above all other windows
- **Hide desktop icons** with one click
- **Share with a link** through your Google Drive, where you can edit or delete it later, or your own server

Captures stay on your Mac. PyShot only uploads after you connect Google Drive or your own server, and then only
when you click upload or turn on **Upload and copy link** in Preferences.

## Install

You need a Mac, [Python 3.11 or newer](https://www.python.org/downloads/) and Git.
Recording also needs ffmpeg: `brew install ffmpeg`.

**1. Get the code**

```bash
git clone https://github.com/pypy-studio-universe/PyShot.git
cd PyShot
```

**2. Install the dependencies**

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**3. Build and open the app**

```bash
./scripts/make_app.sh
open dist/PyShot.app
```

Building the app needs Apple's command line tools. If they're missing, run `xcode-select --install`.
The app uses the code in this folder, so build it again if you move the folder.

**4. Allow screen recording**

macOS asks for permission on your first capture. Turn PyShot on in **System Settings → Privacy & Security →
Screen & System Audio Recording**, then quit PyShot and open it again.

**Updating from an earlier version?** Run these in the PyShot folder, then quit PyShot and open it again:

```bash
git pull
.venv/bin/pip install -r requirements.txt
```

> To run PyShot without building the app, use `./run.sh`. macOS then asks for the permission for your
> terminal instead of PyShot.

## How to use

### 1. Capture

Press **⌃⇧4** (Control + Shift + 4) and drag over the area you want. You can also click the PyShot icon in
the menu bar and choose a capture type.

![Selecting an area to capture](docs/images/capture.jpg)

While selecting: **⇧** keeps a square, **Space** switches to window capture, **↩** takes the full screen,
the arrow keys nudge, and **Esc** cancels.

### 2. Use the Quick Access card

The capture slides in at the bottom left. Move the pointer over it to see its buttons.

![A Quick Access card with its buttons](docs/images/quick-access.jpg)

| Do this | To |
|---|---|
| Click **Copy** or **Save** | Copy the capture, or save it to your `py-shot` folder |
| Drag the card | Drop the file into any app |
| Click the pencil, or double-click the card | Open the Markup editor |
| Click the pin | Keep the capture on top of other windows |
| Click the cloud | Upload it and copy the link ([setup](#share-with-a-link)) |
| Click **×** | Close the card |

### 3. Mark it up

Pick a tool from the toolbar, draw on the image, then click **Done**.

![The Markup editor with a box, an arrow, text and markers](docs/images/markup.jpg)

- Press **⌘Z** to undo, and **⌘Y** or **⇧⌘Z** to redo. Hold the toolbar's undo or redo button to jump back
  several steps.
- Click any shape to move, resize or restyle it. **⌫** deletes it.
- **Sketch** turns rough strokes into clean lines, rectangles and ovals.

### 4. Record

Press **⌃⇧6**, select an area, then choose **Record GIF** or **Record Video**. To stop, press **⌃⇧6** again or
click the timer in the menu bar.

![The recording panel](docs/images/record.jpg)

## Shortcuts

You can change the global shortcuts in **Preferences → Shortcuts**.

| Shortcut | Action |
|---|---|
| ⌃⇧3 | Capture the full screen |
| ⌃⇧4 | Capture an area |
| ⌃⇧5 | Capture a window |
| ⌃⇧6 | Start or stop recording |
| ⌃⇧7 | Scrolling capture |
| ⌃⇧8 | Self-timer |
| ⌃⇧9 | Pin the last capture |
| ⌃⇧0 | Hide or show desktop icons |

<details>
<summary>Editor shortcuts</summary>

| Key | Tool | Key | Tool |
|---|---|---|---|
| V | Select | O | Oval |
| K | Sketch | B | Speech bubble |
| P | Draw | M | Loupe |
| T | Text | S | Highlight area |
| H | Highlighter | X | Pixelate |
| L | Line | N | Numbered marker |
| A | Arrow | C | Crop |
| R | Rectangle | U | Rounded rectangle |

⌘C copies, ⌘S saves as, ⌘A selects all, ⌘+ and ⌘− zoom, ⌘0 resets the zoom, ⌘↩ is Done, ⌘W closes.

</details>

## More

### Share with a link

**Google Drive.** Sign in with Google once in **Preferences → Cloud** ([setup guide](docs/google-drive.md)). After
that, the cloud button uploads a capture and copies its link. By default, anyone with the link can view the capture.
**Google Drive Uploads…** in the menu lists everything you shared. You can edit an image there without changing its
link, rename it, turn its link off or delete it. PyShot can only reach files it uploaded.

![The Google Drive window with the menu to turn a link off](docs/images/share.jpg)

To upload less, turn on **Optimize images** or **Optimize videos** on the same page. Your original files don't change.
If your Drive is full or the network is weak, PyShot tells you and offers to try again.

**Your own server.** Set **Upload to** to **My own server** and enter the URL of a server that accepts a
`multipart/form-data` POST and replies with a link, as plain text or JSON. You can also set the file field,
extra headers and the JSON key that holds the link. Headers are stored unencrypted in PyShot's settings file,
so use a token made only for uploads.

### Control PyShot from scripts

These commands control the running app, so you can use them from Raycast, Alfred or Shortcuts:

```bash
./run.sh --capture area     # area, fullscreen, window, scrolling, timer, record, pin or desktop
./run.sh --open image.png   # open an image in the Markup editor
./run.sh --prefs            # open Preferences
./run.sh --quit             # quit PyShot
```

### Where files are kept

- Saved images: `~/py-shot/screenshot/images`
- Saved videos and GIFs: `~/py-shot/screenshot/videos`
- In Google Drive: the same two folders, in My Drive
- Captures you haven't saved: `~/Library/Application Support/PyShot/Captures`
- Settings: `~/Library/Preferences/com.pyshot.PyShot.plist`

### If something doesn't work

| Problem | Try this |
|---|---|
| Captures show only the wallpaper | Allow screen recording (install step 4), then quit and reopen PyShot |
| Permission is on but captures still fail after a rebuild | Remove PyShot from the permission list, then add it again |
| Recording doesn't start | Run `brew install ffmpeg`, then reopen PyShot |
| A shortcut does nothing | Another app may be using it; choose a different one in Preferences → Shortcuts |

## Contributing

Issues and pull requests are welcome. Run the tests before you send a change; they need no screen permission:

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest -q
```

[CONCEPT.md](CONCEPT.md) explains the design and what each file does. The logo and the videos are drawn in code:

```bash
.venv/bin/python scripts/make_logo.py    # writes assets/brand/
.venv/bin/python scripts/make_intro.py   # writes media/pyshot-intro.mp4 (needs ffmpeg)
.venv/bin/python scripts/make_guides.py  # writes media/guides/ and docs/images/guides/ (needs ffmpeg)
```

PyShot is developed on macOS 27. The app is set to allow macOS 13 and newer, but older versions are untested,
so reports are useful.

## License

[MIT](LICENSE). PyShot uses [PySide6](https://doc.qt.io/qtforpython-6/) (LGPL),
[PyObjC](https://pyobjc.readthedocs.io/) (MIT) and [NumPy](https://numpy.org/) (BSD), which are installed
separately under their own licenses.

PyShot is an independent project. It is not affiliated with or endorsed by Apple or Google.
