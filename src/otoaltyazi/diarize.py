"""Konuşmacı ayrımı: kim ne zaman konuştu (sherpa-onnx, PyTorch gerekmez, işlemcide çalışır).

Adımlar: pyannote segmentation-3.0 (MIT) konuşma bölgelerini ve örtüşmeleri bulur, konuşmacı gömme
modeli her parçanın ses izini çıkarır, kümeleme aynı kişiye ait parçaları birleştirir. Modeller ilk
kullanımda GitHub'daki sherpa-onnx sürümlerinden indirilir (~36 MB) ve SHA-256 ile doğrulanır.

Sonuç konuşma dönemleri (başlangıç, bitiş, konuşmacı) listesidir; assign_speakers bunları Whisper'ın
kelimelerine eşler, segment_words de konuşmacı değişen yerde yeni altyazı satırı başlatır.
"""

from __future__ import annotations

import hashlib
import logging
import tarfile
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .models import Cue, Word

log = logging.getLogger(__name__)

RELEASES = "https://github.com/k2-fsa/sherpa-onnx/releases/download"
SUBDIR = "konusmaci"
SAMPLE_RATE = 16000


@dataclass(frozen=True)
class ModelFile:
    name: str  # models/konusmaci/ altındaki dosya adı
    url: str
    sha256: str  # dosyanın (arşivse içinden çıkan model.onnx'in) özeti
    size: int
    license: str
    archive_member: str = ""  # .tar.bz2 içinden çıkarılacak dosya


SEGMENTATION = ModelFile(
    "pyannote-segmentation-3.0.onnx",
    f"{RELEASES}/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2",
    "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079", 5992913, "MIT",
    archive_member="sherpa-onnx-pyannote-segmentation-3-0/model.onnx",
)
EMBEDDINGS = {
    "eres2net": ModelFile(
        "3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
        f"{RELEASES}/speaker-recongition-models/3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
        "c4947caf150b8502fdd75bbe4089b971ab1ec42e90ee3ba547faca2cde44d9ee", 26485264, "Apache-2.0",
    ),
    "campplus": ModelFile(
        "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
        f"{RELEASES}/speaker-recongition-models/3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx",
        "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5", 29596979, "Apache-2.0",
    ),
}
DEFAULT_EMBEDDING = "campplus"  # ölçümde en isabetli ve en hızlı (docs/olcumler.md)
DEFAULT_THRESHOLD = 0.9  # kümeleme eşiği: büyüdükçe daha az konuşmacı; 0,5–1,2 ölçüldü (docs/olcumler.md)
DOWNLOAD_SIZE = "~36 MB"

Turn = tuple[float, float, int]  # (başlangıç, bitiş, konuşmacı)
Progress = Callable[[float, str], None]


class DiarizationError(RuntimeError):
    pass


def model_dir(models_dir: str | Path) -> Path:
    return Path(models_dir) / SUBDIR


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def models_ready(models_dir: str | Path, embedding: str = DEFAULT_EMBEDDING) -> bool:
    folder = model_dir(models_dir)
    return all((folder / m.name).is_file() for m in (SEGMENTATION, EMBEDDINGS[embedding]))


def _fetch(model: ModelFile, folder: Path) -> Path:
    target = folder / model.name
    if target.is_file():
        return target
    folder.mkdir(parents=True, exist_ok=True)
    log.info("Konuşmacı modeli indiriliyor (%s, %.1f MB): %s", model.license, model.size / 1e6, model.url)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        download = Path(tmp) / Path(model.url).name
        try:
            urllib.request.urlretrieve(model.url, download)
        except OSError as exc:
            raise DiarizationError(f"Konuşmacı ayrımı modeli indirilemedi ({exc}). İnternet bağlantısını "
                                   "denetleyin.") from exc
        source = download
        if model.archive_member:
            with tarfile.open(download, "r:bz2") as tar:
                member = tar.getmember(model.archive_member)
                if not member.isfile():
                    raise DiarizationError(f"Arşivde model bulunamadı: {model.archive_member}")
                source = Path(tmp) / "model.onnx"
                with tar.extractfile(member) as src, open(source, "wb") as dst:
                    dst.write(src.read())
        if _sha256(source) != model.sha256:
            raise DiarizationError(f"İndirilen model doğrulanamadı (SHA-256 uyuşmuyor): {model.name}")
        source.replace(target)
    return target


def ensure_models(models_dir: str | Path, embedding: str = DEFAULT_EMBEDDING) -> tuple[Path, Path]:
    folder = model_dir(models_dir)
    return _fetch(SEGMENTATION, folder), _fetch(EMBEDDINGS[embedding], folder)


def _load_sherpa():
    # sherpa-onnx kendi onnxruntime.dll'ini (daha eski) getirir; Windows aynı adlı DLL'i bir kez yükler.
    # Önce onnxruntime paketinin (faster-whisper VAD'ı) DLL'i yüklenmeli, yoksa VAD açılmaz.
    import onnxruntime  # noqa: F401

    import sherpa_onnx

    return sherpa_onnx


def diarize_audio(
    audio,
    models_dir: str | Path,
    num_speakers: int = 0,
    threshold: float = DEFAULT_THRESHOLD,
    embedding: str = DEFAULT_EMBEDDING,
    progress: Progress | None = None,
    threads: int = 4,
) -> list[Turn]:
    """16 kHz mono float32 ses → konuşma dönemleri. num_speakers 0 ise sayı kendiliğinden bulunur.

    Konuşmacılar ilk konuştukları sıraya göre numaralanır (ilk konuşan 0).
    """
    seg_path, emb_path = ensure_models(models_dir, embedding)
    so = _load_sherpa()
    config = so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=str(seg_path), window_shift_ratio=0.1),
            num_threads=threads,
        ),
        embedding=so.SpeakerEmbeddingExtractorConfig(model=str(emb_path), num_threads=threads),
        clustering=so.FastClusteringConfig(num_clusters=num_speakers if num_speakers > 0 else -1,
                                           threshold=threshold),
        min_duration_on=0.3,
        min_duration_off=0.5,
    )
    if not config.validate():
        raise DiarizationError("Konuşmacı ayrımı modeli yüklenemedi.")
    sd = so.OfflineSpeakerDiarization(config)

    def callback(done: int, total: int) -> int:
        if progress and total:
            progress(done / total, f"Konuşmacılar ayrılıyor… %{100 * done / total:.0f}")
        return 0

    result = sd.process(audio, callback=callback).sort_by_start_time()
    order: dict[int, int] = {}
    turns = []
    for r in result:
        spk = order.setdefault(int(r.speaker), len(order))
        turns.append((float(r.start), float(r.end), spk))
    return turns


# --- Kelimelere ve satırlara eşleme ------------------------------------------


def _speaker_at(start: float, end: float, turns: list[Turn], reach: float = 1.0) -> int | None:
    """Aralıkla en çok örtüşen konuşmacı; örtüşme yoksa reach saniye içindeki en yakın dönem."""
    overlap: dict[int, float] = {}
    nearest, nearest_gap = None, reach
    for a, b, spk in turns:
        o = min(end, b) - max(start, a)
        if o > 0:
            overlap[spk] = overlap.get(spk, 0.0) + o
        else:
            gap = max(a - end, start - b)
            if gap < nearest_gap:
                nearest, nearest_gap = spk, gap
    if overlap:
        return max(overlap, key=overlap.get)
    return nearest


def assign_speakers(words: list[Word], turns: list[Turn], min_run: float = 0.8) -> list[int | None]:
    """Her kelimeye konuşmacı atar.

    Ayrım sınırları kelimelerden ~0,2 sn kayabildiğinden, iki yanı aynı konuşmacı olan kısa
    (min_run saniyeden kısa) bir kelime dizisi komşularının konuşmacısına çevrilir; yoksa
    tek kelimelik altyazı satırları oluşuyordu.
    """
    speakers = [_speaker_at(w.start, w.end, turns) for w in words]
    # Konuşmacısı bulunamayan kelimeler önceki (yoksa sonraki) kelimenin konuşmacısını alır.
    last = None
    for i, s in enumerate(speakers):
        if s is None:
            speakers[i] = last
        else:
            last = s
    nxt = None
    for i in range(len(speakers) - 1, -1, -1):
        if speakers[i] is None:
            speakers[i] = nxt
        else:
            nxt = speakers[i]
    # Kısa kopuk dizileri yumuşat.
    runs: list[list[int]] = []
    for i, s in enumerate(speakers):
        if runs and speakers[runs[-1][0]] == s:
            runs[-1].append(i)
        else:
            runs.append([i])
    for k in range(1, len(runs) - 1):
        run = runs[k]
        before, after = speakers[runs[k - 1][0]], speakers[runs[k + 1][0]]
        span = words[run[-1]].end - words[run[0]].start
        if before == after and span < min_run:
            for i in run:
                speakers[i] = before
    return speakers


def label_cues(cues: list[Cue], turns: list[Turn]) -> int:
    """Var olan satırlara (bölmeden) konuşmacı atar; etiketlenen satır sayısını döndürür."""
    count = 0
    for cue in cues:
        if cue.words:
            ws = assign_speakers(cue.words, turns)
            totals: dict[int, float] = {}
            for w, s in zip(cue.words, ws):
                if s is not None:
                    totals[s] = totals.get(s, 0.0) + max(0.05, w.end - w.start)
            cue.speaker = max(totals, key=totals.get) if totals else None
        else:
            cue.speaker = _speaker_at(cue.start, cue.end, turns)
        count += cue.speaker is not None
    return count
