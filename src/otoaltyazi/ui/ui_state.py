"""Arayüzün hatırladığı küçük şeyler (son klasörler, ses düzeyi): ayar klasöründe bir JSON dosyası."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from .. import config

log = logging.getLogger(__name__)


def _path() -> Path:
    return config.config_dir() / "arayuz.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def get(key: str, default=None):
    return _load().get(key, default)


def put(key: str, value) -> None:
    data = _load()
    if data.get(key) == value:
        return
    data[key] = value
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        log.warning("Arayüz durumu yazılamadı: %s", exc)


def start_dir(kind: str) -> str:
    """Dosya penceresinin açılacağı klasör: bu tür için son kullanılan, yoksa Videolar.

    Boş bırakılsa Qt çalışma klasöründen, yani kurulu uygulamada programın kendi klasöründen başlardı.
    """
    folders = get("klasorler")
    last = folders.get(kind) if isinstance(folders, dict) else None
    if isinstance(last, str) and Path(last).is_dir():
        return last
    movies = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
    return movies if movies and Path(movies).is_dir() else str(Path.home())


def remember_dir(kind: str, path: str | Path) -> None:
    """Seçilen dosyanın (ya da klasörün) yerini sonraki pencere için saklar."""
    path = Path(path)
    folders = get("klasorler")
    folders = dict(folders) if isinstance(folders, dict) else {}
    folders[kind] = str(path if path.is_dir() else path.parent)
    put("klasorler", folders)
