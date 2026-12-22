"""Fixtures shared by every test."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch, qapp):
    """Keep tests away from the user's real settings and capture folder."""
    from PySide6.QtCore import QSettings
    from pyshot import config
    QSettings.setDefaultFormat(QSettings.IniFormat)
    QSettings.setPath(QSettings.IniFormat, QSettings.UserScope, str(tmp_path / "settings"))
    monkeypatch.setattr(config, "_settings", None)
    monkeypatch.setattr(config, "CAPTURES_DIR", tmp_path / "captures")
    yield


@pytest.fixture(scope="session", autouse=True)
def no_surprise_dialogs():
    """Nobody is there to click OK: a dialog a test did not expect fails at once instead of waiting for ever."""
    def unexpected(*args, **_):
        box = args[0]
        raise AssertionError(f"unexpected dialog: {box.text() if isinstance(box, QMessageBox) else args[1:]}")
    for name in ("exec", "warning", "question", "information", "critical"):
        setattr(QMessageBox, name, unexpected)
    yield
