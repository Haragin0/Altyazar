"""Son projeler için küçük resim ve süre: videodan bir kare (PyAV ile), önbellekte JPEG olarak tutulur."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from .. import config

log = logging.getLogger(__name__)

THUMB_WIDTH = 320


def thumb_cache(media_path: Path) -> Path:
    stat = media_path.stat()
    key = hashlib.sha1(f"v2|{media_path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()
    folder = config.cache_dir() / "kucukresim"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.jpg"


def make_thumbnail(media_path: Path, output: Path, width: int = THUMB_WIDTH) -> bool:
    """Videonun %10'undaki (en çok 30. sn) kareyi ``output``'a yazar; video akışı yoksa False."""
    import av

    from ..media import _attached_pic

    with av.open(str(media_path), metadata_errors="ignore") as container:
        stream = next((s for s in container.streams.video if not _attached_pic(s)), None)
        if stream is None:
            return False
        duration = container.duration / av.time_base if container.duration else 0.0
        at = min(duration * 0.1, 30.0) if duration else 0.0
        if at > 0:
            container.seek(int(at * av.time_base))
        stream.thread_type = "AUTO"
        for frame in container.decode(stream):
            height = max(2, round(frame.height * width / max(1, frame.width) / 2) * 2)
            rgb = frame.reformat(width=width, height=height, format="rgb24").to_ndarray()
            data = rgb.tobytes()  # satır dolgusu olabilir; bitişik kopya
            image = QImage(data, width, height, width * 3, QImage.Format.Format_RGB888).copy()
            return image.save(str(output), "JPG", 85)
    return False


def project_summary(project_path: Path) -> tuple[str, float]:
    """Proje dosyasından medya yolu ve süre (okunamazsa boş / 0)."""
    try:
        data = json.loads(project_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", 0.0
    if not isinstance(data, dict):
        return "", 0.0
    try:
        duration = float(data.get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    return str(data.get("media_path") or ""), duration


class ThumbLoader(QThread):
    """Projelerin süresini ve küçük resmini arka planda hazırlar."""

    ready = Signal(str, str, float)  # proje yolu, küçük resim yolu (yoksa boş), süre (sn)

    def __init__(self, items: list[dict], parent=None):
        super().__init__(parent)
        self.items = items

    def run(self) -> None:
        for item in self.items:
            if self.isInterruptionRequested():
                return
            project = Path(item["path"])
            media, duration = project_summary(project)
            media = media or item.get("media") or ""
            thumb = ""
            try:
                path = Path(media)
                if media and path.is_file():
                    cache = thumb_cache(path)
                    if cache.is_file() or make_thumbnail(path, cache):
                        thumb = str(cache)
            except Exception as exc:  # küçük resim olmadan da liste çalışır
                log.info("Küçük resim çıkarılamadı (%s): %s", project.name, exc)
            self.ready.emit(str(project), thumb, duration)
