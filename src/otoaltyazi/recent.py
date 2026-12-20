"""Son açılan projeler listesi (ayar klasöründe küçük bir JSON dosyası)."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path

from . import config

log = logging.getLogger(__name__)
MAX_RECENT = 12


def _path() -> Path:
    return config.config_dir() / "son_projeler.json"


def load_recent(existing_only: bool = True) -> list[dict]:
    """[{"path", "media", "opened"}] en yeniden eskiye; silinmiş projeler atlanır."""
    try:
        items = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and isinstance(item.get("path"), str):
            if not existing_only or Path(item["path"]).is_file():
                out.append(item)
    return out


def remember(project_path: str | Path, media_path: str = "") -> None:
    path = str(Path(project_path).resolve())
    items = [i for i in load_recent(existing_only=False) if i["path"].lower() != path.lower()]
    items.insert(0, {"path": path, "media": media_path, "opened": time.time()})
    _write(items[:MAX_RECENT])


def forget(project_path: str | Path) -> None:
    path = str(Path(project_path).resolve()).lower()
    _write([i for i in load_recent(existing_only=False) if i["path"].lower() != path])


def _write(items: list[dict]) -> None:
    try:
        _path().parent.mkdir(parents=True, exist_ok=True)
        _path().write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        log.warning("Son projeler listesi yazılamadı: %s", exc)
