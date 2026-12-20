"""TED konuşmalarından İngilizce zamanlama / satır bölme ölçüm seti hazırlar (yalnızca yerel ölçüm).

TED altyazıları insan yapımıdır (çeviri gönüllüleri, gözden geçirilmiş) ve CC BY-NC-ND lisanslıdır:
bu yüzden set ve dosyalar git dışındaki olcum/yerel altına yazılır. Ses ve en/tr altyazıları yt-dlp
ile indirilir, ilk --dakika dakikası 16 kHz tek kanala çevrilir. Videonun başındaki tanıtım yüzünden
altyazılar kayık olabilir: altyazı başlarının konuşma başlarına (Silero VAD) en çok denk geldiği kaydırma uygulanır;
--kalibre ile bir bench sonucundaki kelime başlangıcı sapması da eklenir. Bu yüzden TED seti mutlak
zamanlama sapmasını değil, satır bölmeyi ve sınır uyumunu ölçer. TED altyazıları okunabilirlik için
düzenlendiğinden (tekrar ve dolgu sözler çıkarılır) WER de yüksek çıkar; kelime doğruluğu için AMI/FLEURS.

    python scripts/ted_seti_hazirla.py
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
YEREL = ROOT / "olcum" / "yerel"
TALKS = ("sir_ken_robinson_do_schools_kill_creativity", "brene_brown_the_power_of_vulnerability",
         "amy_cuddy_your_body_language_may_shape_who_you_are")
_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[.,](\d{3})")


def _secs(m: re.Match) -> float:
    h, mi, s, ms = (int(x) for x in m.groups())
    return h * 3600 + mi * 60 + s + ms / 1000


def read_vtt(path: Path) -> list[tuple[float, float, str]]:
    cues, block = [], []
    for line in path.read_text(encoding="utf-8").splitlines() + [""]:
        if line.strip():
            block.append(line)
            continue
        for i, row in enumerate(block):
            if "-->" in row:
                a, b = _TIME.search(row.split("-->")[0]), _TIME.search(row.split("-->")[1])
                text = " ".join(re.sub(r"<[^>]+>", "", t).strip() for t in block[i + 1:]).strip()
                if a and b and text:
                    cues.append((_secs(a), _secs(b), text))
                break
        block = []
    return cues


def best_shift(cues, regions, span: float = 30.0, step: float = 0.05) -> float:
    """Altyazı başlarının konuşma başlarına (Silero VAD) en çok denk geldiği kaydırma (sn).

    Altyazı başı konuşma başından en çok 0,5 sn önce ya da 0,2 sn sonra ise denk sayılır (örtüşme
    yöntemi alkış ve uzun kesintisiz konuşmada yanılabiliyor; başlangıçlar keskindir).
    """
    import bisect

    import numpy as np

    onsets = sorted(a for a, _b in regions)
    best, best_score = 0.0, -1
    for shift in np.arange(-span, span, step):
        score = 0
        for a, _b, _t in cues:
            t = a + shift
            k = bisect.bisect_left(onsets, t - 0.2)
            score += k < len(onsets) and onsets[k] <= t + 0.5
        if score > best_score:
            best, best_score = float(shift), score
    return round(best, 2)


def srt_time(t: float) -> str:
    ms = max(0, round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def write_srt(cues, path: Path, shift: float, limit: float) -> int:
    n = 0
    with path.open("w", encoding="utf-8") as fh:
        for a, b, text in cues:
            a, b = a + shift, b + shift
            if b <= 0 or a >= limit:
                continue
            n += 1
            fh.write(f"{n}\n{srt_time(a)} --> {srt_time(min(b, limit))}\n{text}\n\n")
    return n


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dakika", type=float, default=10.0)
    ap.add_argument("--kalibre", help="bench sonucu (JSON): öğelerin kelime başlangıcı sapması kaydırmaya eklenir")
    args = ap.parse_args()
    bias = {}
    if args.kalibre:
        for it in json.loads(Path(args.kalibre).read_text(encoding="utf-8"))["items"]:
            bias[it["id"]] = it["asr"]["onset_bias_ms"] / 1000
    old_shift = {}
    set_file = YEREL / "set-ted.json"
    if set_file.is_file():
        old_shift = {it["id"]: it.get("shift", 0.0) for it in json.loads(set_file.read_text(encoding="utf-8"))["items"]}
    limit = args.dakika * 60
    sys.path.insert(0, str(ROOT / "src"))
    from faster_whisper.audio import decode_audio

    from otoaltyazi.transcribe import speech_regions

    items = []
    for n, slug in enumerate(TALKS, 1):
        raw = YEREL / "kaynak" / "ted" / slug
        raw.mkdir(parents=True, exist_ok=True)
        if not list(raw.glob("ses.*")):
            subprocess.run([sys.executable, "-m", "yt_dlp", "-f", "bestaudio/best", "-o", str(raw / "ses.%(ext)s"),
                            "--write-subs", "--sub-langs", "en,tr", "--sub-format", "vtt",
                            f"https://www.ted.com/talks/{slug}"], check=True)
        audio_src = next(p for p in raw.glob("ses.*") if p.suffix != ".vtt")
        wav = YEREL / "medya" / f"ted-{n}.wav"
        wav.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(audio_src), "-t", str(limit),
                        "-ac", "1", "-ar", "16000", str(wav)], check=True)
        en = read_vtt(next(raw.glob("*.en.vtt")))
        tr = read_vtt(next(raw.glob("*.tr.vtt")))
        regions = speech_regions(decode_audio(str(wav), sampling_rate=16000))
        speech_cues = [c for c in en if not re.fullmatch(r"\s*\([^)]*\)\s*", c[2])]  # (Laughter) değil
        shift = best_shift(speech_cues, regions)
        if f"ted-{n}" in bias:  # sapma = tanınan − insan: insan zamanlaması o kadar kaydırılır
            shift = round(old_shift.get(f"ted-{n}", shift) + bias[f"ted-{n}"], 2)
        ref_dir = YEREL / "referans"
        ref_dir.mkdir(parents=True, exist_ok=True)
        n_en = write_srt(en, ref_dir / f"ted-{n}.en.srt", shift, limit)
        write_srt(tr, ref_dir / f"ted-{n}.tr.srt", shift, limit)
        print(f"ted-{n}: {slug}, {n_en} satır, kaydırma {shift:+.2f} sn")
        items.append({
            "id": f"ted-{n}",
            "media": str(wav),
            "language": "en",
            "reference": str(ref_dir / f"ted-{n}.en.srt"),
            "translations": {"tr": str(ref_dir / f"ted-{n}.tr.srt")},
            "source": f"TED {slug}, ilk {args.dakika:g} dk (CC BY-NC-ND, yalnızca yerel ölçüm)",
            "shift": shift,
        })
    (YEREL / "set-ted.json").write_text(json.dumps({"items": items}, ensure_ascii=False, indent=2) + "\n",
                                        encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
