"""İş kuyruğu: birden çok video ya da link, her biri eklendiği andaki ayarlarla sırayla işlenir.

Kuyruk ayar klasöründe bir JSON dosyasında tutulur; uygulama kapanıp açılınca sürer.
Çalışırken kapanan iş, yeniden açılışta "bekliyor" durumuna döner.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import config, languages, profiles

log = logging.getLogger(__name__)

PENDING, RUNNING, DONE, FAILED, CANCELLED = "bekliyor", "calisiyor", "bitti", "hata", "iptal"
STATUS_NAMES = {PENDING: "Bekliyor", RUNNING: "Çalışıyor", DONE: "Bitti", FAILED: "Hata", CANCELLED: "İptal edildi"}
STAGE_WEIGHTS = {"download": (0.0, 0.15), "transcribe": (0.15, 0.55), "translate": (0.55, 0.85),
                 "export": (0.85, 1.0)}


MEDIA_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".wmv", ".flv", ".ts", ".mpg", ".mpeg",
                    ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus"}


def media_files_in(folder: str | Path) -> list[str]:
    """Klasördeki video/ses dosyaları (alt klasörler hariç), ada göre sıralı. Üretilmiş çıktılar atlanır."""
    out = []
    for path in sorted(Path(folder).iterdir(), key=lambda p: p.name.lower()):
        name = path.name.lower()
        if path.is_file() and path.suffix.lower() in MEDIA_EXTENSIONS \
                and not any(mark in name for mark in (".yakilmis.", ".altyazili.", ".yarim.")):
            out.append(str(path))
    return out


@dataclass
class Job:
    source: str  # dosya yolu ya da link
    settings: dict  # eklendiği andaki ayarlar (Settings.to_dict)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = PENDING
    progress: float = 0.0  # 0–1, tüm iş için
    message: str = ""
    project: str = ""
    files: list[str] = field(default_factory=list)
    error: str = ""
    added: float = field(default_factory=time.time)
    finished: float = 0.0

    @property
    def name(self) -> str:
        from .download import is_url

        return self.source if is_url(self.source) else Path(self.source).name

    def settings_obj(self) -> config.Settings:
        return config.Settings.from_dict(self.settings)

    def summary(self) -> str:
        """Ayarların kısa özeti: profil, hedef diller, çıktılar."""
        s = self.settings_obj()
        key = profiles.matching_profile(s)
        profile = profiles.get(key).name if key else "özel ayarlar"
        langs = ", ".join(languages.name_of(c) for c in s.target_langs) or "çeviri yok"
        outputs = {"srt": ".srt", "vtt": ".vtt", "ass": ".ass", "soft": "gömülü", "hard": "yakılmış"}
        engine = {"nllb": "NLLB", "deepl": "DeepL", "llm": "yerel dil modeli"}.get(s.engine, s.engine)
        if s.target_langs:
            langs += f" ({engine})"
        bilingual = " · çift dilli" if s.bilingual and s.target_langs else ""
        return f"{profile} · {langs} · {', '.join(outputs.get(o, o) for o in s.outputs)}{bilingual}"

    def set_stage(self, stage: str, value: float, message: str) -> None:
        """İşçinin aşama ilerlemesini tüm iş için tek bir orana çevirir."""
        low, high = STAGE_WEIGHTS.get(stage, (self.progress, self.progress))
        if value >= 0:
            self.progress = max(self.progress, low + (high - low) * min(1.0, value))
        else:
            self.progress = max(self.progress, low)
        if message:
            self.message = message


class JobQueue:
    def __init__(self, path: Path | None = None):
        self.path = path or config.config_dir() / "kuyruk.json"
        self.jobs: list[Job] = []
        self.running = False  # kuyruk işletiliyor mu (duraklatılabilir)
        self.load()

    # --- Kalıcılık ---

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        names = {f.name for f in fields(Job)}
        for item in data if isinstance(data, list) else []:
            if (not isinstance(item, dict) or not isinstance(item.get("source"), str)
                    or not isinstance(item.get("settings"), dict)):
                log.warning("Kuyruktaki bozuk kayıt atlandı: %r", str(item)[:200])
                continue
            job = Job(**{k: v for k, v in item.items() if k in names})
            if job.status == RUNNING:  # uygulama iş sürerken kapanmış
                job.status, job.progress, job.message = PENDING, 0.0, ""
            self.jobs.append(job)

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(j) for j in self.jobs], ensure_ascii=False, indent=1),
                           encoding="utf-8")
            tmp.replace(self.path)
        except OSError as exc:
            log.warning("Kuyruk kaydedilemedi: %s", exc)

    # --- İşlemler ---

    def add(self, source: str, settings: config.Settings) -> Job | None:
        """Aynı kaynak zaten bekliyorsa tekrar eklenmez. Dosya yolları tek biçime getirilir."""
        from .download import is_url

        if not is_url(source):
            source = str(Path(source).resolve())
        if any(j.source == source and j.status in (PENDING, RUNNING) for j in self.jobs):
            return None
        job = Job(source=source, settings=settings.to_dict())
        self.jobs.append(job)
        self.save()
        return job

    def get(self, job_id: str) -> Job | None:
        return next((j for j in self.jobs if j.id == job_id), None)

    def next_pending(self) -> Job | None:
        return next((j for j in self.jobs if j.status == PENDING), None)

    def current(self) -> Job | None:
        return next((j for j in self.jobs if j.status == RUNNING), None)

    def remove(self, job_ids: list[str]) -> None:
        self.jobs = [j for j in self.jobs if j.id not in job_ids or j.status == RUNNING]
        self.save()

    def clear_finished(self) -> None:
        self.jobs = [j for j in self.jobs if j.status in (PENDING, RUNNING)]
        self.save()

    def retry(self, job_ids: list[str]) -> None:
        for job in self.jobs:
            if job.id in job_ids and job.status in (FAILED, CANCELLED, DONE):
                job.status, job.progress, job.message, job.error = PENDING, 0.0, "", ""
        self.save()

    def move(self, job_id: str, offset: int) -> None:
        idx = next((i for i, j in enumerate(self.jobs) if j.id == job_id), None)
        if idx is None:
            return
        new = max(0, min(len(self.jobs) - 1, idx + offset))
        self.jobs.insert(new, self.jobs.pop(idx))
        self.save()

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in STATUS_NAMES}
        for job in self.jobs:
            out[job.status] = out.get(job.status, 0) + 1
        return out

    # --- İşletme ---

    def start_job(self, job: Job, settings_dir: Path) -> list[str]:
        """İşi çalışıyor durumuna alır ve işçi komutunun argümanlarını döndürür."""
        settings_dir.mkdir(parents=True, exist_ok=True)
        settings_file = settings_dir / f"{job.id}.json"
        config.save_settings(job.settings_obj(), settings_file)
        job.status, job.progress, job.message, job.error = RUNNING, 0.0, "Başlıyor…", ""
        self.save()
        return ["run", job.source, "--settings", str(settings_file)]

    def finish_job(self, job: Job, ok: bool, result: dict, error: str, cancelled: bool = False) -> None:
        job.finished = time.time()
        if ok:
            job.status, job.progress, job.message = DONE, 1.0, ""
            job.project = str(result.get("project", ""))
            job.files = [str(f) for f in result.get("files", [])]
        else:
            job.status = CANCELLED if cancelled else FAILED
            job.error = error
            job.message = ""
        self.save()
