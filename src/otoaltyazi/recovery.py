"""Kurtarma kopyaları: kaydedilmemiş düzenlemeler çökmeye ya da elektrik kesintisine karşı korunur.

Düzenleyici, kaydedilmemiş değişiklik varken projenin bellekteki hâlini belirli aralıklarla
%LOCALAPPDATA%\\OtoVideoAltyazi\\kurtarma altına yazar; proje dosyasının kendisine dokunmaz.
Proje kaydedilince ya da değişiklikler bilerek atılınca kopya silinir. Uygulama düzgün kapanmadıysa
kopya kalır ve bir sonraki açılışta (ya da o proje açılınca) geri yüklenmesi önerilir.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from . import config
from .models import Project

log = logging.getLogger(__name__)

SUFFIX = ".kurtarma.json"


def recovery_dir() -> Path:
    path = config.local_dir() / "kurtarma"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _key(project_path: str | Path | None, media_path: str) -> str:
    """Kopyanın adı: proje dosyasının (yoksa videonun) yolundan; büyük/küçük harf ve / farkı önemsiz."""
    target = str(project_path) if project_path else media_path
    norm = os.path.normcase(os.path.abspath(target)) if target else ""
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def path_for(project_path: str | Path | None, media_path: str) -> Path:
    return recovery_dir() / f"{_key(project_path, media_path)}{SUFFIX}"


@dataclass
class Recovery:
    path: Path  # kurtarma dosyası
    project_path: str  # asıl proje dosyası ("" ise hiç kaydedilmemiş)
    media_path: str
    saved_at: dt.datetime
    lines: int

    @property
    def name(self) -> str:
        return Path(self.media_path or self.project_path).name

    def load(self) -> Project:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        return Project.from_dict(data["project"])

    def is_stale(self) -> bool:
        """Proje dosyası kopyadan sonra kaydedilmişse kopya artık gereksizdir."""
        if not self.project_path:
            return False
        try:
            saved = dt.datetime.fromtimestamp(Path(self.project_path).stat().st_mtime)
        except OSError:
            return False  # proje dosyası yok: kopya tek kayıt
        return saved >= self.saved_at

    def discard(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Kurtarma kopyası silinemedi: %s", exc)


def write(project: Project, project_path: str | Path | None) -> Path:
    """Projenin bellekteki hâlini kurtarma kopyasına yazar (yarım yazılmış dosya kalmasın diye önce .tmp)."""
    path = path_for(project_path, project.media_path)
    data = {
        "recovery": {
            "project_path": str(project_path or ""),
            "media_path": project.media_path,
            "saved_at": dt.datetime.now().isoformat(),  # tam hassasiyet: aynı saniyede kaydedilen projeyle karışmasın
            "lines": len(project.cues),
        },
        "project": project.to_dict(),
    }
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)
    return path


def remove(project_path: str | Path | None, media_path: str) -> None:
    try:
        path_for(project_path, media_path).unlink(missing_ok=True)
    except OSError as exc:
        log.warning("Kurtarma kopyası silinemedi: %s", exc)


def _read(path: Path) -> Recovery | None:
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))["recovery"]
        return Recovery(path, str(meta.get("project_path", "")), str(meta.get("media_path", "")),
                        dt.datetime.fromisoformat(meta["saved_at"]), int(meta.get("lines", 0)))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.warning("Kurtarma kopyası okunamadı (%s): %s", path.name, exc)
        return None


def find(project_path: str | Path | None, media_path: str) -> Recovery | None:
    path = path_for(project_path, media_path)
    return _read(path) if path.is_file() else None


def pending() -> list[Recovery]:
    """Bekleyen kopyalar, en yenisi önce. Proje dosyasından eski kalmış kopyalar silinir."""
    found = []
    for path in recovery_dir().glob(f"*{SUFFIX}"):
        item = _read(path)
        if item is None:
            continue
        if item.is_stale():
            item.discard()
            continue
        found.append(item)
    return sorted(found, key=lambda r: r.saved_at, reverse=True)
