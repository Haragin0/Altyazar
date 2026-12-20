"""Sahne geçişi (kesme) tespiti: altyazı giriş ve çıkışları bu anlara hizalanır.

ffmpeg'in scdet süzgeci ardışık karelerin farkını 0–100 arası puanlar. Video 160 piksel genişliğe
küçültülerek çözülür; 1080p'de gerçek zamanın ~30 katı hızındadır (24 dk'lık bölüm ~50 sn).
Ekran kartıyla çözmek, küçük kareleri geri indirmek gerektiğinden daha yavaştı (2,5 kat).

Eşik ve küme kuralı anime ve oyun videolarından alınan örnek karelere bakılarak seçildi (Aralık
2026): 5–12 puan çoğunlukla hızlı kamera dönüşü, el ya da karakter hareketi; 12 üstü çoğunlukla
gerçek kesme. Yakınlaştırma ve parlama efektleri yarım saniyede çok sayıda "geçiş" üretir; bunlar
kesme sayılmaz.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import config
from .media import FFmpegPaths, MediaError

log = logging.getLogger(__name__)

THRESHOLD = 12.0  # scdet puanı (0–100)
CLUSTER_COUNT = 3  # bu kadar algılama…
CLUSTER_SPAN = 0.5  # …bu kadar saniye içindeyse efekttir, kesme değil
CACHE_VERSION = 1

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_BELOW_NORMAL = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)
_PTS = re.compile(r"pts_time:\s*(-?[\d.]+)")
_SCORE = re.compile(r"lavfi\.scd\.score=([\d.]+)")


@dataclass
class ShotChanges:
    times: list[float]  # yeni çekimin ilk karesinin zamanı (sn), sıralı
    frame_rate: float = 0.0  # bilinmiyorsa 0

    def to_dict(self) -> dict:
        return {"times": [round(t, 3) for t in self.times], "frame_rate": round(self.frame_rate, 3)}

    @classmethod
    def from_dict(cls, data: dict) -> ShotChanges:
        return cls([float(t) for t in data.get("times") or []], float(data.get("frame_rate") or 0.0))


def clean(detections: list[tuple[float, float]], threshold: float = THRESHOLD) -> list[float]:
    """(zaman, puan) algılamalarından kesmeler: eşiği geçenler, efekt kümeleri çıkarılarak."""
    times = sorted(t for t, score in detections if score >= threshold and t > 0)
    drop: set[int] = set()
    lo = 0
    for hi in range(len(times)):
        while times[hi] - times[lo] > CLUSTER_SPAN:
            lo += 1
        if hi - lo + 1 >= CLUSTER_COUNT:
            drop.update(range(lo, hi + 1))
    return [t for i, t in enumerate(times) if i not in drop]


def detect(
    media: str | Path,
    paths: FFmpegPaths,
    *,
    duration: float = 0.0,
    frame_rate: float = 0.0,
    progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ShotChanges | None:
    """Videonun sahne geçişleri. should_stop True dönerse yarıda bırakılır (None döner)."""
    cmd = [
        paths.ffmpeg, "-hide_banner", "-nostdin", "-nostats", "-progress", "pipe:2",
        # Döngü süzgecini atlamak çözmeyi ~%20 hızlandırır; küçültülmüş karede farkı görülmez.
        "-skip_loop_filter", "all", "-i", str(media), "-map", "0:v:0", "-an", "-sn", "-dn",
        "-vf", f"scale=160:-2,scdet=threshold={THRESHOLD:g}:sc_pass=1,metadata=print:file=-",
        "-f", "null", "-",
    ]
    log.info("Sahne geçişleri aranıyor: %s", subprocess.list2cmdline(cmd))
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=_NO_WINDOW | _BELOW_NORMAL)
    tail: deque[str] = deque(maxlen=20)

    def read_stderr() -> None:
        assert proc.stderr is not None
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").strip()
            if line.startswith("out_time_us="):
                if progress and duration > 0:
                    try:
                        progress(min(max(int(line.split("=", 1)[1]) / 1e6 / duration, 0.0), 1.0))
                    except ValueError:
                        pass
            elif "=" not in line or " " in line:  # -progress anahtarları değil, gerçek ileti
                tail.append(line)

    reader = threading.Thread(target=read_stderr, daemon=True)
    reader.start()
    found: list[tuple[float, float]] = []
    current: float | None = None
    stopped = False
    try:
        assert proc.stdout is not None
        for raw in proc.stdout:
            if should_stop is not None and should_stop():
                stopped = True
                break
            line = raw.decode("utf-8", "replace")
            m = _PTS.search(line)
            if m:
                current = float(m.group(1))
                continue
            m = _SCORE.search(line)
            if m and current is not None:
                found.append((current, float(m.group(1))))
    finally:
        if proc.poll() is None and (stopped or should_stop is not None and should_stop()):
            proc.kill()
            stopped = True
        proc.wait()
        reader.join(timeout=5)
    if stopped:
        return None
    if proc.returncode != 0:
        raise MediaError("Sahne geçişleri bulunamadı:\n" + "\n".join(list(tail)[-6:]))
    times = clean(found)
    log.info("%d sahne geçişi bulundu (%d aday).", len(times), len(found))
    return ShotChanges(times, frame_rate)


def _cache_file(media: Path) -> Path:
    stat = media.stat()
    raw = f"v{CACHE_VERSION}|{THRESHOLD}|{media.resolve()}|{stat.st_size}|{stat.st_mtime_ns}"
    folder = config.cache_dir() / "sahneler"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{hashlib.sha1(raw.encode('utf-8')).hexdigest()}.json"


def find(
    media: str | Path,
    paths: FFmpegPaths,
    *,
    progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> ShotChanges | None:
    """Sahne geçişleri (önbellekten ya da tespitle). Videosu olmayan dosyada None."""
    from .media import probe

    media = Path(media)
    try:
        cache = _cache_file(media)
        if cache.is_file():
            return ShotChanges.from_dict(json.loads(cache.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        log.warning("Sahne önbelleği okunamadı: %s", exc)
        cache = None
    info = probe(media)
    if not info.has_video:
        return None
    result = detect(media, paths, duration=info.duration, frame_rate=info.frame_rate,
                    progress=progress, should_stop=should_stop)
    if result is not None and cache is not None:
        try:
            tmp = cache.with_name(cache.name + f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(result.to_dict()), encoding="utf-8")
            os.replace(tmp, cache)
        except OSError as exc:
            log.warning("Sahne önbelleği yazılamadı: %s", exc)
    return result
