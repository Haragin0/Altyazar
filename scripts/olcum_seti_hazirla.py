"""Google FLEURS kayıtlarından ölçüm seti hazırlar (olcum/set.json + ses + referans altyazılar).

FLEURS, aynı cümlelerin onlarca dilde insanlar tarafından okunmuş kayıtlarıdır (CC-BY 4.0).
Bu betik her kaynak dil için birkaç "video" üretir: ardışık cümle kayıtlarını aralarında
kısa bir sessizlikle tek bir ses dosyasında birleştirir. Böylece her öğe için:
  - konuşmanın doğru metni (transkript referansı, cümle başlangıç/bitiş zamanlarıyla),
  - aynı cümlelerin diğer dillerdeki insan çevirileri (çeviri referansı)
bilinir. Cümleler birbirinden bağımsızdır; bağlam gerektiren çeviriyi ölçmek için kendi
videolarınızı da sete ekleyin (bkz. olcum/README.md).

Kullanım (proje klasöründe):
    .venv\\Scripts\\python scripts\\olcum_seti_hazirla.py                  # İngilizce + Türkçe
    .venv\\Scripts\\python scripts\\olcum_seti_hazirla.py --diller en,tr,de --oge 2 --cumle 15
    .venv\\Scripts\\python scripts\\olcum_seti_hazirla.py --ekle ja   # mevcut öğelere dokunmadan Japonca

--ekle ile yalnızca verilen dillerin öğeleri üretilir; çeviri referansları --diller'deki dillerdir.
Mevcut öğeler (ör. fleurs-en-*, fleurs-tr-*) değişmez, böylece eski ölçümlerle karşılaştırma bozulmaz.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import tarfile
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

# Whisper dil kodu → FLEURS klasör adı
FLEURS_CODES = {
    "en": "en_us", "tr": "tr_tr", "de": "de_de", "fr": "fr_fr", "es": "es_419", "it": "it_it",
    "ru": "ru_ru", "ar": "ar_eg", "ja": "ja_jp", "ko": "ko_kr", "zh": "cmn_hans_cn", "pt": "pt_br",
    "nl": "nl_nl", "pl": "pl_pl", "uk": "uk_ua", "fa": "fa_ir", "hi": "hi_in", "az": "az_az",
}
SAMPLE_RATE = 16000
REPO = "google/fleurs"


def say(message: str) -> None:
    print(message, flush=True)


def fetch(filename: str, folder: Path) -> Path:
    """FLEURS deposundan bir dosya indirir; bağlantı koparsa kaldığı yerden yeniden dener."""
    target = folder / filename
    if target.is_file():
        return target
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")  # düz HTTP indirmesi yarım dosyadan devam eder
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
    from huggingface_hub import hf_hub_download

    for attempt in range(1, 21):
        try:
            say(f"İndiriliyor: {filename}")
            return Path(hf_hub_download(REPO, filename, repo_type="dataset", local_dir=str(folder)))
        except Exception as exc:  # ağ hataları
            say(f"  İndirme kesildi ({exc.__class__.__name__}); yeniden deneniyor ({attempt}/20)…")
            time.sleep(min(60, 5 * attempt))
    raise SystemExit(f"HATA: {filename} indirilemedi.")


def read_tsv(path: Path) -> dict[int, list[tuple[str, str]]]:
    """id → [(ses dosyası, ham metin), …] (aynı cümlenin farklı okuyuşları)."""
    rows: dict[int, list[tuple[str, str]]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE):
            if len(row) >= 3:
                rows.setdefault(int(row[0]), []).append((row[1], row[2].strip()))
    return rows


def extract_wavs(archive: Path, names: set[str]) -> dict[str, np.ndarray]:
    """Arşivden yalnızca istenen wav dosyalarını okur (float32, 16 kHz, mono)."""
    from faster_whisper.audio import decode_audio  # FLEURS kayıtları kayan noktalı WAV

    found: dict[str, np.ndarray] = {}
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            base = member.name.rsplit("/", 1)[-1]
            if base not in names or not member.isfile():
                continue
            data = tar.extractfile(member).read()
            found[base] = decode_audio(io.BytesIO(data), sampling_rate=SAMPLE_RATE)
            if len(found) == len(names):
                break
    missing = names - set(found)
    if missing:
        raise SystemExit(f"Arşivde bulunamayan kayıtlar: {sorted(missing)[:5]}")
    return found


def speech_bounds(audio: np.ndarray) -> tuple[float, float]:
    """Kayıttaki konuşmanın başlangıç ve bitişi (saniye), Silero VAD ile."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    options = VadOptions(min_speech_duration_ms=120, min_silence_duration_ms=1000, speech_pad_ms=30)
    stamps = get_speech_timestamps(audio, options, sampling_rate=SAMPLE_RATE)
    if not stamps:
        return 0.0, len(audio) / SAMPLE_RATE
    return stamps[0]["start"] / SAMPLE_RATE, stamps[-1]["end"] / SAMPLE_RATE


def level(clip: np.ndarray, start: float, end: float, target_db: float = -23.0) -> np.ndarray:
    """Konuşma bölümünün ortalama düzeyini hedefe getirir (tepe −1 dBFS'yi aşmadan).

    FLEURS kayıtlarının düzeyleri −20 ile −65 dBFS arasında değişir; art arda eklenince
    gerçek videolarda görülmeyen ani düzey sıçramaları oluşur.
    """
    speech = clip[int(start * SAMPLE_RATE): max(int(end * SAMPLE_RATE), int(start * SAMPLE_RATE) + 1)]
    rms = float(np.sqrt(np.mean(np.square(speech)))) if speech.size else 0.0
    peak = float(np.abs(clip).max()) if clip.size else 0.0
    if rms <= 0 or peak <= 0:
        return clip
    gain = min(10 ** (target_db / 20) / rms, 0.89 / peak)
    return clip * gain


def write_wav(path: Path, audio: np.ndarray) -> None:
    pcm = np.clip(audio * 32768.0, -32768, 32767).astype("<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())


def write_srt(path: Path, cues: list[tuple[float, float, str]]) -> None:
    def stamp(t: float) -> str:
        ms = int(round(t * 1000))
        h, rem = divmod(ms, 3_600_000)
        m, rem = divmod(rem, 60_000)
        s, ms = divmod(rem, 1000)
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    blocks = [f"{n}\n{stamp(a)} --> {stamp(b)}\n{text}\n" for n, (a, b, text) in enumerate(cues, 1)]
    path.write_text("\n".join(blocks), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="FLEURS kayıtlarından ölçüm seti hazırlar.")
    parser.add_argument("--diller", default="en,tr", help="Kaynak diller (virgülle; varsayılan en,tr)")
    parser.add_argument("--oge", type=int, default=3, help="Dil başına öğe ('video') sayısı")
    parser.add_argument("--cumle", type=int, default=20, help="Öğe başına cümle sayısı")
    parser.add_argument("--bosluk", type=float, default=0.5, help="Kayıtlar arasına eklenen sessizlik (sn)")
    parser.add_argument("--klasor", default=str(ROOT / "olcum"), help="Ölçüm klasörü")
    parser.add_argument("--ekle", default="", help="Yalnızca bu dillerin öğelerini üret/yenile (virgülle)")
    args = parser.parse_args()

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    langs = [c.strip().lower() for c in args.diller.split(",") if c.strip()]
    added = [c.strip().lower() for c in args.ekle.split(",") if c.strip()]
    langs += [c for c in added if c not in langs]
    produce = added or langs  # öğesi üretilecek diller
    unknown = [c for c in langs if c not in FLEURS_CODES]
    if unknown or len(langs) < 2:
        say(f"HATA: En az iki dil gerekli; desteklenenler: {', '.join(sorted(FLEURS_CODES))}")
        return 1

    base = Path(args.klasor)
    source_dir = base / "kaynak" / "fleurs"
    media_dir, ref_dir = base / "medya", base / "referans"
    media_dir.mkdir(parents=True, exist_ok=True)
    ref_dir.mkdir(parents=True, exist_ok=True)

    tables = {
        lang: read_tsv(fetch(f"data/{FLEURS_CODES[lang]}/test.tsv", source_dir)) for lang in langs
    }
    common = sorted(set.intersection(*(set(t) for t in tables.values())))
    need = args.oge * args.cumle
    if len(common) < need:
        say(f"HATA: Ortak cümle sayısı yetersiz ({len(common)} < {need}).")
        return 1
    # Öğeleri listeye yayarak seç: her öğe ardışık 'cumle' kadar ortak cümle alır.
    stride = len(common) // args.oge
    groups = [common[k * stride : k * stride + args.cumle] for k in range(args.oge)]

    items = []
    for lang in produce:
        rows = tables[lang]
        picks = {i: rows[i][i % len(rows[i])] for group in groups for i in group}
        archive = fetch(f"data/{FLEURS_CODES[lang]}/audio/test.tar.gz", source_dir)
        say(f"{lang}: {len(picks)} kayıt arşivden okunuyor…")
        audio = extract_wavs(archive, {name for name, _ in picks.values()})

        for k, group in enumerate(groups, 1):
            item_id = f"fleurs-{lang}-{k}"
            gap = np.zeros(int(args.bosluk * SAMPLE_RATE), dtype=np.float32)
            parts: list[np.ndarray] = [gap]
            cursor = len(gap) / SAMPLE_RATE
            spans: list[tuple[float, float]] = []
            for i in group:
                clip = audio[picks[i][0]]
                start, end = speech_bounds(clip)
                clip = level(clip, start, end)
                spans.append((cursor + start, cursor + end))
                parts += [clip, gap]
                cursor += (len(clip) + len(gap)) / SAMPLE_RATE
            write_wav(media_dir / f"{item_id}.wav", np.concatenate(parts))

            write_srt(ref_dir / f"{item_id}.{lang}.srt",
                      [(a, b, picks[i][1]) for (a, b), i in zip(spans, group)])
            translations = {}
            for other in langs:
                if other == lang:
                    continue
                texts = [tables[other][i][0][1] for i in group]
                write_srt(ref_dir / f"{item_id}.{other}.srt",
                          [(a, b, t) for (a, b), t in zip(spans, texts)])
                translations[other] = f"referans/{item_id}.{other}.srt"
            items.append({
                "id": item_id,
                "media": f"medya/{item_id}.wav",
                "language": lang,
                "reference": f"referans/{item_id}.{lang}.srt",
                "translations": translations,
                "source": f"FLEURS test (CC-BY 4.0), {len(group)} cümle, id {group[0]}–{group[-1]}",
            })
            say(f"  {item_id}: {cursor / 60:.1f} dk")

    manifest = base / "set.json"
    data = {"items": []}
    if manifest.is_file():
        data = json.loads(manifest.read_text(encoding="utf-8"))
    replaced = tuple(f"fleurs-{lang}-" for lang in produce) if added else ("fleurs-",)
    own = [it for it in data.get("items", []) if not str(it.get("id", "")).startswith(replaced)]
    data["items"] = (own + items) if added else (items + own)
    manifest.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    say(f"Hazır: {manifest} ({len(items)} yeni FLEURS öğesi, {len(own)} öğe korundu)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
