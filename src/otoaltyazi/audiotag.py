"""Olası atlanmış konuşma bölgelerini ses sınıflandırıcıyla puanlar: konuşma mı, müzik/efekt/kahkaha mı?

Model: CED-mini (Apache-2.0), AudioSet'in 527 ses sınıfı, sherpa-onnx ile işlemcide çalışır (PyTorch
gerekmez). İlk kullanımda GitHub'daki sherpa-onnx sürümlerinden indirilir (~46 MB arşiv, içinden ~10 MB
model) ve SHA-256 ile doğrulanır.

Puan = konuşma sınıflarının (Speech, Shout, Yell, Whispering…) en yükseği − kahkaha sınıflarının en
yükseği. Kahkaha düşülür, çünkü sınıflandırıcı seyirci kahkahasına da "Speech" olasılığı veriyor.
Ölçümde (9 anime bölümü ve 3 TED konuşmasında 84 uyarı) gerçek kaçırmalar listenin üstünde toplandı;
eşiğin altındakiler silinmez, arayüzde geri plana alınır.
"""

from __future__ import annotations

import logging
import tarfile
import tempfile
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

SUBDIR = "ses-etiket"
ARCHIVE_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/"
               "sherpa-onnx-ced-mini-audio-tagging-2024-04-19.tar.bz2")
ARCHIVE_DIR = "sherpa-onnx-ced-mini-audio-tagging-2024-04-19"
DOWNLOAD_SIZE = "~46 MB"
LICENSE = "Apache-2.0"
SAMPLE_RATE = 16000


@dataclass(frozen=True)
class _Member:
    name: str  # models/ses-etiket/ altındaki dosya adı
    sha256: str


MODEL = _Member("model.int8.onnx", "ff29f39f9fbe637f72535160e9d006d61d872fdab0fce838672265b9b38cf946")
LABELS = _Member("class_labels_indices.csv", "cdd1049833c4b86127c2773ac0d14a2754b6a6d0d1798002ed5c66e699708429")

SPEECH_CLASSES = range(0, 16)  # Speech … Whispering (AudioSet "Human voice" konuşma dalı)
LAUGH_CLASSES = range(16, 22)  # Laughter … Chuckle
LIKELY_SPEECH = 0.015  # bunun altındaki bölgeler büyük olasılıkla müzik, efekt ya da kahkaha
PAD = 0.2  # bölgenin iki yanından alınan pay (sn); fazlası komşu konuşmayı da içeri alıyor


class AudioTagError(RuntimeError):
    pass


def model_dir(models_dir: str | Path) -> Path:
    return Path(models_dir) / SUBDIR


def model_ready(models_dir: str | Path) -> bool:
    folder = model_dir(models_dir)
    return all((folder / m.name).is_file() for m in (MODEL, LABELS))


def ensure_model(models_dir: str | Path) -> Path:
    """Modeli (gerekirse) indirir ve doğrular; klasörü döndürür."""
    from .diarize import _sha256

    folder = model_dir(models_dir)
    if model_ready(models_dir):
        return folder
    folder.mkdir(parents=True, exist_ok=True)
    log.info("Ses sınıflandırma modeli indiriliyor (CED-mini, %s, %s): %s", LICENSE, DOWNLOAD_SIZE, ARCHIVE_URL)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        archive = Path(tmp) / "model.tar.bz2"
        try:
            urllib.request.urlretrieve(ARCHIVE_URL, archive)
        except OSError as exc:
            raise AudioTagError(f"Ses sınıflandırma modeli indirilemedi ({exc}).") from exc
        with tarfile.open(archive, "r:bz2") as tar:
            for member in (MODEL, LABELS):
                info = tar.getmember(f"{ARCHIVE_DIR}/{member.name}")
                if not info.isfile():
                    raise AudioTagError(f"Arşivde dosya bulunamadı: {member.name}")
                part = Path(tmp) / member.name
                with tar.extractfile(info) as src, open(part, "wb") as dst:
                    dst.write(src.read())
                if _sha256(part) != member.sha256:
                    raise AudioTagError(f"İndirilen model doğrulanamadı (SHA-256 uyuşmuyor): {member.name}")
        for member in (MODEL, LABELS):
            (Path(tmp) / member.name).replace(folder / member.name)
    return folder


_tagger = None
_tagger_lock = threading.Lock()


def _get_tagger(models_dir: str | Path):
    global _tagger
    with _tagger_lock:
        if _tagger is None:
            from .diarize import _load_sherpa

            sherpa_onnx = _load_sherpa()
            folder = ensure_model(models_dir)
            config = sherpa_onnx.AudioTaggingConfig(
                model=sherpa_onnx.AudioTaggingModelConfig(ced=str(folder / MODEL.name), num_threads=2),
                labels=str(folder / LABELS.name), top_k=527,
            )
            _tagger = sherpa_onnx.AudioTagging(config)
        return _tagger


def speech_score(probs: dict[int, float]) -> float:
    """Konuşma olasılığı eksi kahkaha olasılığı (sınıf numarası → olasılık)."""
    speech = max((probs.get(i, 0.0) for i in SPEECH_CLASSES), default=0.0)
    laugh = max((probs.get(i, 0.0) for i in LAUGH_CLASSES), default=0.0)
    return speech - laugh


def classify(clip, models_dir: str | Path) -> dict[int, float]:
    """16 kHz tek kanal ses parçasının sınıf olasılıkları."""
    import numpy as np

    tagger = _get_tagger(models_dir)
    stream = tagger.create_stream()
    stream.accept_waveform(SAMPLE_RATE, np.ascontiguousarray(clip, dtype=np.float32))
    return {e.index: float(e.prob) for e in tagger.compute(stream, 527)}


def score_spans(media: str | Path, spans: list[tuple[float, float]], models_dir: str | Path) -> list[float]:
    """Her bölgenin konuşma puanı.

    Ses bir kez, transkriptle aynı zaman çizelgesinde (transcribe.decode_audio) çözülür; bölge başına
    decode_range ile aramak çok bölgede daha yavaştı.
    """
    from .transcribe import decode_audio

    if not spans:
        return []
    audio = decode_audio(media, sampling_rate=SAMPLE_RATE)
    scores: list[float] = []
    for a, b in spans:
        clip = audio[int(max(0.0, a - PAD) * SAMPLE_RATE): int((b + PAD) * SAMPLE_RATE)]
        scores.append(round(speech_score(classify(clip, models_dir)), 3) if len(clip) else 0.0)
    return scores


def likely(score: float | None) -> bool:
    """Puanı bilinmeyen (eski proje) ya da eşiği geçen bölge konuşma olabilir."""
    return score is None or score >= LIKELY_SPEECH
