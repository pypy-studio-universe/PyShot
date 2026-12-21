"""Render PyShot's app icon into an .icns file:  python scripts/make_icon.py out.icns"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from pyshot.icons import app_icon_pixmap  # noqa: E402

APP = QApplication.instance() or QApplication([])  # QPixmap needs a living QApplication


def main(out: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "PyShot.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            app_icon_pixmap(size).save(str(iconset / f"icon_{size}x{size}.png"))
            app_icon_pixmap(size * 2).save(str(iconset / f"icon_{size}x{size}@2x.png"))
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", out], check=True)


if __name__ == "__main__":
    main(sys.argv[1])
