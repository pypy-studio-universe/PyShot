"""Recent captures shown in the menu-bar menu."""
from __future__ import annotations

import json
from pathlib import Path

from .config import HISTORY_FILE, ensure_dirs

LIMIT = 30


class History:
    def __init__(self):
        self.items: list[dict] = []
        try:
            self.items = json.loads(HISTORY_FILE.read_text())
        except (OSError, ValueError):
            self.items = []

    def add(self, path: Path, kind: str):
        path = str(path)
        self.items = [i for i in self.items if i.get("path") != path]
        self.items.insert(0, {"path": path, "kind": kind})
        self.items = self.items[:LIMIT]
        self._save()

    def replace(self, old: Path, new: Path):
        for i in self.items:
            if i.get("path") == str(old):
                i["path"] = str(new)
        self._save()

    def remove(self, path: Path):
        self.items = [i for i in self.items if i.get("path") != str(path)]
        self._save()

    def recent(self, n: int = 6) -> list[dict]:
        return [i for i in self.items if Path(i["path"]).exists()][:n]

    def clear(self):
        self.items = []
        self._save()

    def _save(self):
        ensure_dirs()
        try:
            HISTORY_FILE.write_text(json.dumps(self.items, indent=1))
        except OSError:
            pass
