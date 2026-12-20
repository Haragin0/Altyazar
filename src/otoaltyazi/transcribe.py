"""faster-whisper ile konuşmayı kelime zaman damgalı metne dönüştürme."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config, gpu
from .models import Word

log = logging.getLogger(__name__)

WHISPER_MODELS = ("large-v3-turbo", "large-v3", "medium", "small", "base", "tiny")

# Türkçe için ince ayarlı large-v3 (Apache-2.0, ~3,1 GB). Geniş Türkçe ölçüm setinde (41 dk) WER
# %5,3 → %4,1; İngilizcede bozulma yok (%3,8 → %3,5). Zaman belirteçleri olmadan eğitildiği için
# sıralı çözümlemede bozuluyor (%6,8): her zaman toplu çözülür.
TURKISH_MODEL = config.TURKISH_WHISPER

ProgressFn = Callable[[float, str], None]

# Whisper'ın sessizlik/müzik üzerinde sık ürettiği "hayalet" cümleler.
_ALWAYS_DROP = (
    "amara.org",
    "altyazı m.k",
    "untertitel im auftrag des zdf",
    "untertitelung des zdf",
    "untertitel der amara",
    "sous-titres réalisés par",
    "sous-titrage st' 501",
    "редактор субтитров",
    "субтитры сделал",
    "字幕由amara",
)
_DROP_IF_UNSURE = (
    "abone olmayı unutmayın",
    "izlediğiniz için teşekkür ederim",
    "izlediğiniz için teşekkürler",
    "thank you for watching",
    "thanks for watching",
    "please subscribe",
    "продолжение следует",
    "ご視聴ありがとうございました",
)


def is_hallucination(text: str, avg_logprob: float = 0.0, no_speech_prob: float = 0.0) -> bool:
    norm = " ".join(text.lower().split())
    if not norm.strip(" .,!?…-"):
        return True
    if any(p in norm for p in _ALWAYS_DROP):
        return True
    if no_speech_prob > 0.6 and avg_logprob < -1.0:
        return True
    unsure = no_speech_prob > 0.3 or avg_logprob < -0.7
    if unsure:
        core = norm.strip(" .,!?…-")
        for phrase in _DROP_IF_UNSURE:
            if phrase in core and len(core) <= len(phrase) + 15:
                return True
    return False


@dataclass
class TranscriptResult:
    language: str
    language_probability: float
    duration: float
    words: list[Word] = field(default_factory=list)
    model: str = ""
    device: str = ""
    # Onarımdan sonra da kelimesiz kalan konuşma ya da yüksek sesli bölgeler (olası atlanmış konuşma)
    suspects: list[tuple[float, float]] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "language": self.language,
            "language_probability": self.language_probability,
            "duration": self.duration,
            "model": self.model,
            "device": self.device,
            "words": [w.to_list() for w in self.words],
            "suspects": [[round(a, 2), round(b, 2)] for a, b in self.suspects],
        }

    @classmethod
    def from_dict(cls, data: dict) -> TranscriptResult:
        return cls(
            language=data["language"],
            language_probability=float(data.get("language_probability", 1.0)),
            duration=float(data.get("duration", 0.0)),
            words=[Word.from_list(w) for w in data.get("words", [])],
            model=data.get("model", ""),
            device=data.get("device", ""),
            suspects=[(float(a), float(b)) for a, b in data.get("suspects", [])],
        )


SAMPLE_RATE = 16000


def batching_supported(model_name: str) -> bool:
    """Toplu çözümleme turbo modelde uzun parçalardan cümle atlıyor (ölçüm setinde Türkçe WER
    %5,1 → %9,3); turbo bu yüzden her zaman sıralı çözülür."""
    return "turbo" not in model_name


def needs_batching(model_name: str) -> bool:
    """Zaman belirteçleriyle eğitilmemiş modeller yalnızca toplu çözümlemede (zaman belirteçsiz) doğru çalışır.

    Bitig zaman belirteçleri olmadan eğitildi: sıralı çözümlemede bozuluyor (Türkçe WER %4,2 → %6,8).
    """
    from .whisper_models import is_local

    return "bitig" in model_name.lower() or is_local(model_name)


def use_batching(model_name: str, requested: bool) -> bool:
    return (requested or needs_batching(model_name)) and batching_supported(model_name)


def speech_regions(audio) -> list[tuple[float, float]]:
    """Silero VAD ile konuşma bölgeleri (saniye). 150 ms'den kısa ses patlamaları sayılmaz."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_speech_duration_ms=150, min_silence_duration_ms=300, speech_pad_ms=0)
    return [(s["start"] / SAMPLE_RATE, s["end"] / SAMPLE_RATE) for s in get_speech_timestamps(audio, options)]


GAP_MIN_SECONDS = 2.0  # bu kadar konuşma kelimesiz kaldıysa yeniden çözülür
GAP_MAX_CLIP = 28.0  # Whisper penceresine sığsın


def uncovered_speech(
    words: list[Word], regions: list[tuple[float, float]], min_gap: float = GAP_MIN_SECONDS, pad: float = 0.3
) -> list[tuple[float, float]]:
    """Konuşma olan ama hiç kelime çıkmamış aralıklar.

    Toplu çözümlemede Whisper bazen ~30 sn'lik bir parçanın ortasında metni bitirir; parçanın geri
    kalanındaki cümleler sessizce kaybolur (ölçüm setinde tek öğede 17–28 kelime). Kelimelerin
    kapsadığı süre (±pad) konuşma bölgelerinden çıkarılır; kalan, en az min_gap süren parçalar döner.
    """
    covered: list[list[float]] = []
    for w in sorted(words, key=lambda w: w.start):
        a, b = w.start - pad, w.end + pad
        if covered and a <= covered[-1][1]:
            covered[-1][1] = max(covered[-1][1], b)
        else:
            covered.append([a, b])
    gaps: list[tuple[float, float]] = []
    i = 0
    for start, end in regions:
        while i < len(covered) and covered[i][1] <= start:
            i += 1
        cursor, k = start, i
        while k < len(covered) and covered[k][0] < end:
            if covered[k][0] - cursor >= min_gap:
                gaps.append((cursor, covered[k][0]))
            cursor = max(cursor, covered[k][1])
            k += 1
        if end - cursor >= min_gap:
            gaps.append((cursor, end))
    return gaps


LOUD_FRAME = 0.1  # sn
LOUD_MARGIN_DB = 8.0  # konuşmanın ortanca düzeyinden en fazla bu kadar kısık pencereler "konuşma kadar yüksek"
LOUD_MIN_SECONDS = 0.2  # "Yeah.", "Okay." 0,15–0,3 sn sürer (AMI'de kaçan kısa söz 31 → 28)
LOUD_CONTEXT = 0.3  # aday bölgenin iki yanına eklenen bağlam (sn)
LOUD_MAX_FRACTION = 0.35  # bundan fazlası adaysa (müzik videosu, efekt yoğun sahne) aranmaz


def loud_unvoiced(
    audio, regions: list[tuple[float, float]], words: list[Word], *, margin_db: float | None = None,
    min_seconds: float | None = None, pad: float = 0.3,
) -> list[tuple[float, float]]:
    """Konuşma kadar yüksek sesli ama VAD'ın konuşma saymadığı ve kelime çıkmamış aralıklar.

    Silero VAD bağırma, çığlık ve stilize anime seslerini (ör. "は、はいであります!") hiç konuşma
    saymayabiliyor; Whisper aynı klibi VAD'sız doğru yazıyor. Düzeyi, konuşma bölgelerinin ortanca
    düzeyinden margin_db'den az kısık olan pencereler aday olur; VAD bölgeleri ve kelimeler (±pad)
    çıkarılır, en az min_seconds süren parçalar döner.
    """
    import numpy as np

    margin_db = LOUD_MARGIN_DB if margin_db is None else margin_db
    min_seconds = LOUD_MIN_SECONDS if min_seconds is None else min_seconds
    audio = np.asarray(audio, dtype=np.float32)
    n = int(LOUD_FRAME * SAMPLE_RATE)
    frames = len(audio) // n
    if frames == 0:
        return []
    power = np.square(audio[: frames * n].reshape(frames, n), dtype=np.float64).mean(axis=1)
    db = 10 * np.log10(np.maximum(power, 1e-12))
    speech = np.zeros(frames, dtype=bool)
    for a, b in regions:
        speech[max(0, int(a / LOUD_FRAME)): int(b / LOUD_FRAME) + 1] = True
    if not speech.any():
        return []
    floor = float(np.median(db[speech])) - margin_db
    busy = speech.copy()
    for w in words:
        busy[max(0, int((w.start - pad) / LOUD_FRAME)): int((w.end + pad) / LOUD_FRAME) + 1] = True
    for a, b in regions:  # VAD bölgelerinin kenarı da (kelimesiz bölgeleri onarım zaten ele alıyor)
        busy[max(0, int((a - pad) / LOUD_FRAME)): int((b + pad) / LOUD_FRAME) + 1] = True
    cand = (db >= floor) & ~busy
    out: list[tuple[float, float]] = []
    k = 0
    while k < frames:
        if not cand[k]:
            k += 1
            continue
        j = k
        while j < frames and (cand[j] or (j + 2 < frames and cand[j + 1:j + 3].any() and not busy[j])):
            j += 1
        if (j - k) * LOUD_FRAME >= min_seconds:
            out.append((k * LOUD_FRAME, j * LOUD_FRAME))
        k = j
    total = sum(b - a for a, b in out)
    if total > LOUD_MAX_FRACTION * frames * LOUD_FRAME:
        log.info("Yüksek sesli aday bölge çok fazla (%.0f sn); aranmadı.", total)
        return []
    return out


SUSPECT_MIN_SECONDS = 0.4  # bundan kısa kelimesiz sesler işaretlenmez (öksürük, tık)
SUSPECT_GAP_SECONDS = 1.0


def missed_speech(audio, regions: list[tuple[float, float]], words: list[Word]) -> list[tuple[float, float]]:
    """Onarımlardan sonra hâlâ kelimesiz kalan, konuşma olabilecek bölgeler (arayüzde işaretlenir).

    Konuşma bölgesi (VAD) olup en az SUSPECT_GAP_SECONDS kelimesiz kalan aralıklar ile konuşma kadar
    yüksek sesli ama VAD'ın saymadığı aralıklar (bkz. loud_unvoiced) birleştirilir. Müzik ve efekt de
    olabilir; kullanıcı dinleyip gerekirse "Bu aralığı yeniden çöz" ile çözer.
    """
    spans = uncovered_speech(words, regions, min_gap=SUSPECT_GAP_SECONDS)
    spans += loud_unvoiced(audio, regions, words, min_seconds=SUSPECT_MIN_SECONDS)
    out: list[list[float]] = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + 0.3:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(round(a, 2), round(b, 2)) for a, b in out]


def quiet_pieces(audio, max_seconds: float) -> list[tuple[float, float]]:
    """Sesi en çok max_seconds'lık parçalara en sessiz noktalarından böler (saniye, sesin başından)."""
    import numpy as np

    total = len(audio) / SAMPLE_RATE
    if total <= max_seconds:
        return [(0.0, total)]
    n = int(LOUD_FRAME * SAMPLE_RATE)
    frames = len(audio) // n
    power = np.square(np.asarray(audio[: frames * n], dtype=np.float32).reshape(frames, n),
                      dtype=np.float64).mean(axis=1)
    pieces: list[tuple[float, float]] = []
    start = 0.0
    while total - start > max_seconds:
        lo = int((start + max_seconds * 0.5) / LOUD_FRAME)
        hi = max(lo + 1, int((start + max_seconds) / LOUD_FRAME))
        cut = (lo + int(np.argmin(power[lo:hi]))) * LOUD_FRAME
        pieces.append((start, cut))
        start = cut
    pieces.append((start, total))
    return pieces


def _split_clips(gaps: list[tuple[float, float]], limit: float = GAP_MAX_CLIP) -> list[tuple[float, float]]:
    out = []
    for a, b in gaps:
        while b - a > limit:
            out.append((a, a + limit))
            a += limit
        out.append((a, b))
    return out


QUIET_DB = -35.0  # bu düzeyin altındaki konuşma bölgeleri yükseltilir
LEVEL_TARGET_DB = -23.0
MAX_BOOST_DB = 40.0
_SILENCE_DB = -80.0  # bundan kısık pencereler (dijital sessizlik) hiç yükseltilmez


def _db(value: float) -> float:
    import math

    return 20 * math.log10(max(value, 1e-12))


def window_normalized(audio, window: float = 0.5, target_db: float = LEVEL_TARGET_DB,
                      max_boost_db: float = MAX_BOOST_DB):
    """Yalnızca konuşma bulmak için: her pencerenin düzeyi hedefe getirilmiş kopya.

    Silero VAD çok kısık konuşmayı (−50 dBFS ve altı) kaçırabiliyor; düzeyi eşitlenmiş kopyada
    bölgeleri bulur, kazancı ise özgün sesten hesaplarız.
    """
    import numpy as np

    n = max(1, int(window * SAMPLE_RATE))
    out = np.array(audio, dtype=np.float32, copy=True)
    for i in range(0, len(out), n):
        seg = out[i:i + n]
        rms = float(np.sqrt(np.mean(np.square(seg)))) if seg.size else 0.0
        if rms <= 0 or _db(rms) < _SILENCE_DB:
            continue
        gain = 10 ** (min(target_db - _db(rms), max_boost_db) / 20)
        out[i:i + n] = np.clip(seg * gain, -1.0, 1.0)
    return out


def quiet_regions(audio) -> list[tuple[int, int]]:
    """Konuşma bölgeleri (örnek sırası), düzeyi eşitlenmiş kopyada bulunur."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_silence_duration_ms=500)
    stamps = get_speech_timestamps(window_normalized(audio), options, sampling_rate=SAMPLE_RATE)
    return [(s["start"], s["end"]) for s in stamps]


def level_quiet_speech(
    audio,
    regions: list[tuple[int, int]] | None = None,
    *,
    threshold_db: float = QUIET_DB,
    target_db: float = LEVEL_TARGET_DB,
    max_boost_db: float = MAX_BOOST_DB,
):
    """Kısık konuşma bölgelerini yükseltir; (ses, yükseltilen bölge sayısı) döndürür.

    Whisper −45 dBFS'ten kısık konuşmanın yarısına yakınını atlıyor (düzeyi eşitlenmemiş FLEURS
    kopyasında WER en %31, tr %21). Ortalama düzeyi threshold_db'nin altındaki her konuşma
    bölgesi target_db'ye getirilir (tepe −1 dBFS'yi ve max_boost_db'yi aşmadan); normal düzeydeki
    ses hiç değişmez. Kazanç geçişleri 50 ms'de yumuşatılır.
    """
    import numpy as np

    audio = np.asarray(audio, dtype=np.float32)
    if regions is None:
        regions = quiet_regions(audio)
    gain = np.ones_like(audio)
    boosted = 0
    for start, end in regions:
        seg = audio[start:end]
        if not seg.size:
            continue
        rms = float(np.sqrt(np.mean(np.square(seg))))
        peak = float(np.abs(seg).max())
        if rms <= 0 or _db(rms) >= threshold_db:
            continue
        g = min(10 ** ((target_db - _db(rms)) / 20), 10 ** (max_boost_db / 20), 0.89 / peak)
        if g > 1.0:
            gain[start:end] = g
            boosted += 1
    if not boosted:
        return audio, 0
    k = max(1, int(0.05 * SAMPLE_RATE))
    padded = np.pad(gain, (k // 2, k - 1 - k // 2), mode="edge")  # dosya kenarları kısılmasın
    gain = np.convolve(padded, np.ones(k, dtype=np.float32) / k, mode="valid")
    return (audio * gain).astype(np.float32), boosted


def snap_to_speech(
    words: list[Word], regions: list[tuple[float, float]], lead: float = 0.1, tail: float = 0.1,
    min_duration: float = 0.08,
) -> int:
    """Kelime zamanlarını konuşma bölgelerine hizalar.

    Whisper bir duraklamadan sonraki ilk kelimeyi sessizliğin içinde başlatır, duraklamadan önceki
    son kelimeyi ise konuşma bitmeden bitirir; ölçüm setinde cümleler konuşmadan ortanca 0,5 sn
    önce başlıyor, son kelimeler 0,3–0,7 sn erken bitiyordu. Burada:
      - sessizlikte başlayan kelime konuşmanın başladığı ana (lead kadar önüne) çekilir;
      - bir konuşma bölgesinin son kelimesi bölgenin bittiği ana (tail kadar sonrasına) getirilir.
      - cümle sonundan hemen sonra sessizlikte kalmış kelime (Whisper konuşma parçalarını
        birleştirirken sonraki cümlenin ilk kelimesini öncekinin sonuna yapıştırır; altyazıda
        duraklama boyunca tek başına "The" gibi görünüyordu) sonraki konuşmanın başına taşınır.
    Kelimelerin sırası ve çakışmasızlığı korunur. Değişen zaman sayısını döndürür.
    """
    from .segment import ends_sentence

    changed = 0
    j = 0
    for i, w in enumerate(words):
        while j < len(regions) and regions[j][1] <= w.start:
            j += 1
        if j == len(regions):
            break
        start, end = regions[j]
        prev_end = words[i - 1].end if i else 0.0
        # Kelime sessizlikte mi kalmış? (tümüyle bölgeden önce ya da çoğu bölgenin bitişinden sonra)
        target = None
        if w.end <= start:
            target = start
        elif w.end > end and end - max(w.start, start) < 0.5 * (w.end - w.start) and j + 1 < len(regions):
            target = regions[j + 1][0]
        if target is not None:
            nxt = words[i + 1] if i + 1 < len(words) else None
            if i and ends_sentence(words[i - 1].text) and nxt is not None and nxt.end > target:
                floor = max(target - lead, prev_end)
                duration = max(min(w.end - w.start, 0.3), min_duration)
                w.start, w.end = floor, floor + duration
                changed += 1
                continue
            if w.end <= start:
                continue  # dokunma: VAD kısık bir konuşmayı kaçırmış olabilir
        floor = max(start - lead, prev_end)
        if w.start < floor < w.end - min_duration:
            w.start = floor
            changed += 1
        next_word = words[i + 1].start if i + 1 < len(words) else float("inf")
        next_region = regions[j + 1][0] if j + 1 < len(regions) else float("inf")
        if next_word >= end and w.end <= next_region:  # bölgenin son kelimesi
            target = min(end + tail, next_word)
            if abs(w.end - target) > 1e-3 and target > w.start + min_duration:
                w.end = target
                changed += 1
    _make_monotonic(words)
    return changed


def _cache_file(
    media: Path, model: str, language: str | None, hotwords: str, batched: bool, snap: bool, level: bool = False,
    chunk: int = 30, repair: bool = True, loud: bool = True,
) -> Path:
    stat = media.stat()
    mode = ("toplu" if batched else "sirali") + ("+vad" if snap else "") + ("+duzey" if level else "")
    if batched and chunk != 30:
        mode += f"+parca{chunk}"
    if batched and repair:
        mode += "+onarim"
    if loud:
        mode += "+yuksek3+yigin"
    raw = (
        f"v5|{media.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{model}|{language or 'auto'}|{hotwords}|{mode}"
    )
    key = hashlib.sha1(raw.encode("utf-8")).hexdigest()
    folder = config.cache_dir() / "transkriptler"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.json"


def load_model(model_name: str, device: str = "auto", models_dir: Path | None = None, cpu_only: bool = False):
    """WhisperModel yükler; CUDA başarısız olursa CPU'ya düşer. (model, cihaz) döndürür."""
    gpu.setup_cuda_dll_paths()
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from faster_whisper import WhisperModel

    from . import whisper_models

    root = str(Path(models_dir) / "whisper") if models_dir else None
    if whisper_models.is_local(model_name):
        model_name = whisper_models.resolve(model_name, Path(models_dir or config.default_models_dir()))
    dev, compute = ("cpu", "int8") if cpu_only else gpu.pick_device(device)
    try:
        return WhisperModel(model_name, device=dev, compute_type=compute, download_root=root), dev
    except Exception as exc:
        if dev != "cuda":
            raise
        log.warning("Model GPU'da yüklenemedi (%s); CPU'ya geçiliyor.", exc)
        return WhisperModel(model_name, device="cpu", compute_type="int8", download_root=root), "cpu"


GAP_TOLERANCE = 0.002  # sn; kareler arasında bundan büyük boşluk/çakışma zaman damgasına göre düzeltilir


def _media_origin(container) -> float:
    """Zaman çizelgesinin sıfırı: kabın başlangıcı (oynatıcıların ve altyazının saydığı an)."""
    import av

    start = container.start_time
    return float(start) / av.time_base if start is not None else 0.0


def _valid_frames(frames):
    """Bozuk paketleri atlayarak çözülen kareler (faster-whisper'daki gibi)."""
    import av

    iterator = iter(frames)
    while True:
        try:
            yield next(iterator)
        except StopIteration:
            return
        except av.error.InvalidDataError:
            continue


def _aligned_pcm(frames, origin: float, sampling_rate: int, until: float | None = None):
    """Kareleri zaman damgalarına göre tek kanallı sese çevirir: (ilk karenin zamanı, ses).

    Kareler arasındaki zaman boşluğu sessizlikle doldurulur, çakışma kırpılır. faster-whisper'ın
    decode_audio'su örnekleri art arda ekler; kabın içinde ilk paketi uzun sayılan dosyalarda (ör. mp4
    içinde Opus) bu, sesin kalanını 90 ms'ye kadar erken gösteriyordu. Oynatıcılar zaman damgasına uyar.
    """
    import av
    import numpy as np

    chunks: list = []
    written = 0
    first: float | None = None
    expected: float | None = None
    resampler = None

    def take(outputs) -> None:
        nonlocal written
        for out in outputs:
            array = out.to_ndarray().reshape(-1)
            chunks.append(array)
            written += len(array)

    def new_resampler():
        return av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=sampling_rate)

    for frame in frames:
        t = float(frame.pts * frame.time_base) - origin if frame.pts is not None else expected
        if t is None:
            t = 0.0
        if until is not None and t > until:
            break
        if first is None:
            first = t
            resampler = new_resampler()
        elif abs(t - expected) > GAP_TOLERANCE:
            take(resampler.resample(None))  # önceki kesitin kalanını boşalt
            resampler = new_resampler()
            target = int(round((t - first) * sampling_rate))
            if target > written:
                chunks.append(np.zeros(target - written, dtype=np.int16))
                written = target
            else:
                drop = written - target
                while drop > 0 and chunks:
                    if len(chunks[-1]) <= drop:
                        drop -= len(chunks[-1])
                        written -= len(chunks.pop())
                    else:
                        chunks[-1] = chunks[-1][:-drop]
                        written -= drop
                        drop = 0
        take(resampler.resample(frame))
        expected = t + frame.samples / frame.sample_rate
    if resampler is not None:
        take(resampler.resample(None))
    if first is None or not chunks:
        return None, np.zeros(0, dtype=np.float32)
    return first, np.concatenate(chunks).astype(np.float32) / 32768.0


@contextlib.contextmanager
def _open_media(media: Path | str):
    """PyAV kabı; açılamayan (bozuk, boş ya da medya olmayan) dosyada Türkçe ValueError."""
    import av

    try:
        container = av.open(str(media), metadata_errors="ignore")
    except av.InvalidDataError as exc:
        raise ValueError(f"Dosya açılamadı: {Path(media).name}. Bozuk, yarım kalmış ya da video/ses dosyası "
                         "değil.") from exc
    with container:
        yield container


def decode_audio(media: Path | str, sampling_rate: int = SAMPLE_RATE):
    """Dosyanın bütün sesi (16 kHz, tek kanal, float32); örnek k, kabın başlangıcından k/rate saniye sonradır.

    faster_whisper.audio.decode_audio'nun yerine kullanılır: zaman boşlukları sessizlikle doldurulur,
    böylece kelime zamanları videoyla hizalı kalır (bkz. _aligned_pcm).
    """
    import gc

    import av
    import numpy as np

    with _open_media(media) as container:
        if not container.streams.audio:
            raise ValueError("Dosyada ses yok.")
        stream = container.streams.audio[0]
        first, audio = _aligned_pcm(_valid_frames(container.decode(stream)), _media_origin(container),
                                    sampling_rate)
    gc.collect()  # PyAV'ın yeniden örnekleyici nesneleri ancak böyle bırakılıyor (faster-whisper notu)
    if first is None:
        return audio
    lead = int(round(first * sampling_rate))
    if lead > 0:  # ses videodan sonra başlıyor: başı sessizlikle doldurulur
        audio = np.concatenate([np.zeros(lead, dtype=np.float32), audio])
    elif lead < 0:  # ses sıfırdan önce başlıyor: sıfırdan önceki kısım atılır
        audio = audio[-lead:]
    return audio


def decode_range(media: Path | str, start: float, end: float, sampling_rate: int = SAMPLE_RATE):
    """[start, end] aralığının sesi (16 kHz, tek kanal, float32), dosyanın tamamını çözmeden.

    decode_audio ile aynı zaman çizelgesindedir (0: kabın başlangıcı, boşluklar sessizlik). Uzun bir
    videoda birkaç saniyelik aralık için tamamını çözmek hem saniyeler hem de saatte ~230 MB bellek
    tutuyordu.
    """
    import av
    import numpy as np

    start = max(0.0, float(start))
    with _open_media(media) as container:
        if not container.streams.audio:
            raise ValueError("Dosyada ses yok.")
        stream = container.streams.audio[0]
        origin = _media_origin(container)
        if start > 2.0:  # önceki anahtar kareye gider; fazlası aşağıda kesilir
            container.seek(int((origin + start - 2.0) / stream.time_base), stream=stream)
        first, audio = _aligned_pcm(_valid_frames(container.decode(stream)), origin, sampling_rate,
                                    until=end + 0.5)
    if first is None:
        return audio
    a = int(round((start - first) * sampling_rate))
    b = int(round((end - first) * sampling_rate))
    if a < 0:  # dosyanın başından önce: sessizlikle doldurulur, zamanlar kaymasın
        audio = np.concatenate([np.zeros(-a, dtype=np.float32), audio])
        b -= a
        a = 0
    return audio[a:max(a, b)]


def detect_language(media: Path, model_name: str, device: str = "auto", models_dir: Path | None = None
                    ) -> tuple[str, float]:
    """Konuşmanın dili ve olasılığı (ilk konuşma bölümlerinden; model yalnızca bunun için yüklenir)."""
    model, _dev = load_model(model_name, device, models_dir)
    try:
        audio = decode_audio(media)
        lang, prob, _all = model.detect_language(audio, vad_filter=True, language_detection_segments=3)
        return lang, float(prob)
    finally:
        del model
        import gc

        gc.collect()


class Transcriber:
    """Yüklenmiş bir Whisper modeli; birden çok dosya için yeniden yüklemeden kullanılabilir.

    batched=True iken faster-whisper'ın toplu çözümleme hattı kullanılır: konuşma VAD ile en çok
    30 saniyelik parçalara bölünür ve parçalar GPU'da birlikte çözülür (birkaç kat daha hızlı).
    snap=True iken kelime zamanları konuşma bölgelerine çekilir (bkz. snap_to_speech).
    level=True iken kısık konuşma bölgeleri çözümlemeden önce yükseltilir (bkz. level_quiet_speech).
    """

    def __init__(
        self,
        model_name: str = "large-v3",
        device: str = "auto",
        models_dir: Path | None = None,
        *,
        batched: bool = True,
        batch_size: int = 8,
        snap: bool = True,
        level: bool = True,
        chunk_length: int = 30,
        repair: bool = True,
        loud: bool = True,
    ):
        self.model_name = model_name
        self.loud = loud
        self.requested_device = device
        self.models_dir = models_dir
        self.batched = use_batching(model_name, batched)
        self.batch_size = max(1, int(batch_size))
        from .whisper_models import chunk_length as model_chunk

        self.chunk_length = model_chunk(model_name, min(30, max(5, int(chunk_length))))
        self.repair = repair
        self.snap = snap
        self.level = level
        self.model, self.device = load_model(model_name, device, models_dir)

    def run(
        self, media: Path, language: str | None, hotwords: str = "", report: ProgressFn | None = None
    ) -> TranscriptResult:
        report = report or (lambda f, m: None)
        from .whisper_models import allows_prompt

        if hotwords and not allows_prompt(self.model_name):
            log.info("%s ipucu kabul etmiyor; özel terimler konuşma tanımaya verilmedi.", self.model_name)
            hotwords = ""
        try:
            result = self._run(media, language, hotwords, report)
        except RuntimeError as exc:
            if self.device != "cuda" or not gpu.looks_like_cuda_error(exc) or self.requested_device == "cuda":
                raise
            log.warning("GPU'da transkripsiyon başarısız (%s); CPU ile yeniden deneniyor.", exc)
            report(0.0, "GPU hatası, CPU ile yeniden deneniyor…")
            self.model, self.device = load_model(self.model_name, "cpu", self.models_dir, cpu_only=True)
            result = self._run(media, language, hotwords, report)
        result.model, result.device = self.model_name, self.device
        return result

    def _repair_gaps(self, pipe, audio, result: TranscriptResult, regions, hotwords: str,
                     report: ProgressFn) -> int:
        """Toplu çözümlemenin atladığı konuşmayı (bkz. uncovered_speech) ayrı parçalar olarak yeniden çözer."""
        gaps = uncovered_speech(result.words, regions)
        if not gaps:
            return 0
        total = len(audio) / SAMPLE_RATE
        clips = _split_clips([(max(0.0, a - 0.2), min(total, b + 0.2)) for a, b in gaps])
        report(1.0, f"Atlanmış {len(gaps)} konuşma bölgesi yeniden çözülüyor…")
        segments, _info = pipe.transcribe(
            audio, batch_size=self.batch_size, language=result.language, beam_size=5, word_timestamps=True,
            hotwords=hotwords or None,
            clip_timestamps=[{"start": a, "end": b} for a, b in clips],  # saniye (kütüphane örneğe çevirir)
        )
        added: list[Word] = []
        for seg in segments:
            # Burada yalnızca konuşma sanılan bölgeler çözülüyor (müzik de olabilir): daha sıkı eşik.
            if (is_hallucination(seg.text, seg.avg_logprob, seg.no_speech_prob)
                    or seg.avg_logprob < -0.8 or seg.no_speech_prob > 0.5):
                log.info("Onarımda güvensiz segment atlandı: %r", seg.text)
                continue
            for w in seg.words or []:
                mid = (w.start + w.end) / 2
                if w.word.strip() and any(a - 0.3 <= mid <= b + 0.3 for a, b in gaps):
                    added.append(Word(float(w.start), float(w.end), w.word, float(w.probability)))
        drop_collapsed(added)
        if added:
            result.words = sorted(result.words + added, key=lambda w: w.start)
            _make_monotonic(result.words)
        return len(added)

    def _repair_loud(self, audio, result: TranscriptResult, regions, hotwords: str, report: ProgressFn) -> int:
        """VAD'ın kaçırdığı yüksek sesli bölgeleri (bkz. loud_unvoiced) VAD'sız yeniden çözer."""
        spans = loud_unvoiced(audio, regions, result.words)
        if not spans:
            return 0
        total = len(audio) / SAMPLE_RATE
        report(1.0, f"Konuşma sanılmayan {len(spans)} yüksek sesli bölge deneniyor…")
        added: list[Word] = []
        pad = LOUD_CONTEXT
        for a, b in _split_clips([(max(0.0, a - pad), min(total, b + pad)) for a, b in spans]):
            clip = audio[int(a * SAMPLE_RATE): int(b * SAMPLE_RATE)]
            segments, _info = self.model.transcribe(
                clip, language=result.language, beam_size=5, word_timestamps=True, vad_filter=False,
                condition_on_previous_text=False, hotwords=hotwords or None,
            )
            for seg in segments:
                # Müzik ve efekt de olabilir: onarımdakinden de sıkı eşik, kısa tekrar kalıpları atlanır.
                if (is_hallucination(seg.text, seg.avg_logprob, seg.no_speech_prob)
                        or seg.avg_logprob < -0.9 or seg.no_speech_prob > 0.6 or seg.compression_ratio > 2.2):
                    log.info("Yüksek sesli bölgede güvensiz segment atlandı: %r", seg.text)
                    continue
                for w in seg.words or []:
                    mid = a + (w.start + w.end) / 2
                    if w.word.strip() and any(x - 0.3 <= mid <= y + 0.3 for x, y in spans):
                        added.append(Word(a + float(w.start), a + float(w.end), w.word, float(w.probability)))
        drop_collapsed(added)
        if added:
            result.words = sorted(result.words + added, key=lambda w: w.start)
            _make_monotonic(result.words)
        return len(added)

    def _run(self, media: Path, language: str | None, hotwords: str, report: ProgressFn) -> TranscriptResult:
        audio = decode_audio(media)  # bir kez çöz, iki kez kullan
        if self.level:
            audio, boosted = level_quiet_speech(audio)
            if boosted:
                log.info("Kısık konuşma: %d bölge yükseltildi.", boosted)
        common = dict(language=language, beam_size=5, vad_filter=True, word_timestamps=True,
                      hotwords=hotwords or None)
        pipe = None
        if self.batched and (self.device == "cuda" or needs_batching(self.model_name)):
            from faster_whisper import BatchedInferencePipeline

            pipe = BatchedInferencePipeline(model=self.model)
            segments, info = pipe.transcribe(audio, batch_size=self.batch_size, chunk_length=self.chunk_length,
                                             **common)
        else:
            segments, info = self.model.transcribe(
                audio, condition_on_previous_text=False, hallucination_silence_threshold=2.0, **common
            )
        result = _collect(segments, info, report)
        dropped = drop_collapsed(result.words)
        if dropped:
            log.info("Sesin ötesine uzamış %d kelime atıldı (sıfır süreli dizi).", dropped)
        regions = speech_regions(audio) if (self.snap or (pipe and self.repair) or self.loud) else []
        if pipe is not None and self.repair:
            added = self._repair_gaps(pipe, audio, result, regions, hotwords, report)
            if added:
                log.info("Atlanmış konuşma yeniden çözüldü: %d kelime eklendi.", added)
        if self.loud:
            added = self._repair_loud(audio, result, regions, hotwords, report)
            if added:
                log.info("VAD'ın kaçırdığı yüksek sesli konuşma çözüldü: %d kelime eklendi.", added)
        if self.snap and result.words:
            changed = snap_to_speech(result.words, regions)
            log.info("Konuşma bölgelerine göre %d kelime zamanı düzeltildi.", changed)
        if regions:
            result.suspects = missed_speech(audio, regions, result.words)
            if result.suspects:
                log.info("Olası atlanmış konuşma: %d bölge işaretlendi.", len(result.suspects))
        return result

    def transcribe_clip(self, audio, language: str | None, hotwords: str = "") -> list[Word]:
        """Kısa bir ses parçasını VAD'sız çözer (kullanıcının seçtiği aralık); kelimeler parçanın başına göre."""
        from faster_whisper import BatchedInferencePipeline

        from .whisper_models import allows_prompt

        pieces = quiet_pieces(audio, self.chunk_length)
        pipe = BatchedInferencePipeline(model=self.model)
        segments, _info = pipe.transcribe(
            audio, batch_size=self.batch_size, language=language, beam_size=5, word_timestamps=True,
            hotwords=(hotwords or None) if allows_prompt(self.model_name) else None,
            clip_timestamps=[{"start": a, "end": b} for a, b in pieces],
        )
        words: list[Word] = []
        for seg in segments:
            if is_hallucination(seg.text, seg.avg_logprob, seg.no_speech_prob):
                log.info("Aralıkta hayalet segment atlandı: %r", seg.text)
                continue
            words += [Word(float(w.start), float(w.end), w.word, float(w.probability))
                      for w in seg.words or [] if w.word.strip()]
        words.sort(key=lambda w: w.start)
        drop_collapsed(words)
        _make_monotonic(words)
        return words


def transcribe(
    media_path: str | Path,
    *,
    model_name: str = "large-v3",
    language: str | None = None,
    device: str = "auto",
    hotwords: str = "",
    models_dir: Path | None = None,
    progress: ProgressFn | None = None,
    use_cache: bool = True,
    batched: bool = True,
    batch_size: int = 8,
    snap: bool = True,
    level: bool = True,
    chunk_length: int = 30,
    repair: bool = True,
    loud: bool = True,
    transcriber: Transcriber | None = None,
) -> TranscriptResult:
    """Dosyanın transkriptini çıkarır. Aynı dosya/model/ayarlar için sonuç önbellekten gelir."""
    media = Path(media_path)
    if not media.is_file():
        raise FileNotFoundError(f"Dosya bulunamadı: {media}")
    language = None if language in (None, "", "auto") else language
    hotwords = hotwords.strip()
    report = progress or (lambda f, m: None)
    if transcriber is not None:
        model_name, batched, snap = transcriber.model_name, transcriber.batched, transcriber.snap
        level, chunk_length, repair = transcriber.level, transcriber.chunk_length, transcriber.repair
        loud = transcriber.loud
    batched = use_batching(model_name, batched)
    from .whisper_models import allows_prompt

    if not allows_prompt(model_name):
        hotwords = ""  # bu model ipucuyla bozuluyor; önbellek anahtarı da ipucundan bağımsız olsun

    cache = _cache_file(media, model_name, language, hotwords, batched, snap, level, chunk_length, repair, loud)
    if use_cache and cache.is_file():
        try:
            result = TranscriptResult.from_dict(json.loads(cache.read_text(encoding="utf-8")))
            report(1.0, "Transkript önbellekten yüklendi")
            return result
        except (OSError, ValueError, KeyError) as exc:
            log.warning("Transkript önbelleği bozuk, yeniden çıkarılıyor: %s", exc)

    if transcriber is None:
        report(0.0, f"Whisper modeli yükleniyor ({model_name})…")
        transcriber = Transcriber(model_name, device, models_dir, batched=batched, batch_size=batch_size,
                                  snap=snap, level=level, chunk_length=chunk_length, repair=repair, loud=loud)
    result = transcriber.run(media, language, hotwords, report)

    try:
        cache.write_text(json.dumps(result.to_dict(), ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        log.warning("Transkript önbelleğe yazılamadı: %s", exc)
    return result


def _collect(segments, info, report: ProgressFn) -> TranscriptResult:
    total = float(info.duration or 0.0)
    lang_note = f"Dil: {info.language} (%{info.language_probability * 100:.0f})"
    report(0.0, lang_note)
    words: list[Word] = []
    for seg in segments:
        if is_hallucination(seg.text, seg.avg_logprob, seg.no_speech_prob):
            log.info("Olası halüsinasyon atlandı: %r", seg.text)
            continue
        seg_words = [w for w in (seg.words or []) if w.word.strip()]
        if seg_words:
            for w in seg_words:
                words.append(Word(float(w.start), float(w.end), w.word, float(w.probability)))
        else:
            words.extend(_pseudo_words(seg.start, seg.end, seg.text))
        if total > 0:
            report(min(seg.end / total, 1.0), f"{_fmt(seg.end)} / {_fmt(total)} · {lang_note}")
    _make_monotonic(words)
    return TranscriptResult(
        language=info.language,
        language_probability=float(info.language_probability),
        duration=total,
        words=words,
    )


def _pseudo_words(start: float, end: float, text: str) -> list[Word]:
    """Kelime zamanı gelmeyen segment için süreyi kelimelere eşit dağıtır."""
    parts = text.split()
    if not parts:
        return []
    step = max(end - start, 0.01) / len(parts)
    return [Word(start + i * step, start + (i + 1) * step, " " + p, 0.5) for i, p in enumerate(parts)]


COLLAPSED_RUN = 4  # bu kadar ardışık sıfır süreli kelime: metin sesin ötesine uzamış


def drop_collapsed(words: list[Word], min_run: int = COLLAPSED_RUN) -> int:
    """Kelime zamanları tek bir ana yığılmış (sıfır süreli) kelime dizilerini atar; atılan sayısı döner.

    Zaman hizalaması (DTW) metni seste bulamayınca kelimeleri aynı ana yığar: model sesin ötesine
    uydurma metin yazmıştır (ör. nefes ve efektleri "ぢゅっ、ぢゅぶっ…" gibi yazan ince ayarlı modeller);
    ölçüm setlerindeki large-v3 çıktılarında böyle dizi hiç yok.
    """
    keep: list[Word] = []
    run: list[Word] = []
    dropped = 0
    for w in words + [Word(float("inf"), float("inf") + 1, "")]:
        collapsed = w.end - w.start < 0.02 and bool(w.text.strip())
        if collapsed and (not run or abs(w.start - run[0].start) < 0.05):
            run.append(w)
            continue
        if len(run) >= min_run:
            dropped += len(run)
        else:
            keep += run
        run = [w] if collapsed else []
        if not collapsed and w.start != float("inf"):
            keep.append(w)
    words[:] = keep
    return dropped


def _make_monotonic(words: list[Word]) -> None:
    prev_end = 0.0
    for w in words:
        if w.start < prev_end:
            w.start = prev_end
        if w.end < w.start:
            w.end = w.start
        prev_end = w.end


def _fmt(seconds: float) -> str:
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
