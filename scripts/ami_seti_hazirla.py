"""AMI toplantı derleminden İngilizce kısa söz / zamanlama ölçüm seti hazırlar (CC BY 4.0).

Her toplantının karışık kulaklık sesi (Mix-Headset) indirilir, ilk --dakika dakikası 16 kHz tek kanala
çevrilir. Elle yazılmış kelime zamanlarından (ami_public_manual 1.6.2) konuşmacı başına söz satırları
kurulur: 0,7 sn'den uzun duraklama ya da cümle sonu yeni satır başlatır. Dolgu sesleri (um, uh, mm-hmm)
Whisper bunları yazmadığı için referanstan çıkarılır. Satırlar SRT olarak yazılır ve set dosyasına
eklenir (mevcut öğelere dokunulmaz).

    python scripts/ami_seti_hazirla.py            # ES2004a, IS1009a, TS3003a; ilk 15 dakika
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OLCUM = ROOT / "olcum"
AUDIO_URL = "https://groups.inf.ed.ac.uk/ami/AMICorpusMirror/amicorpus/{m}/audio/{m}.Mix-Headset.wav"
ANNOT_URL = "https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip"
FILLERS = {"um", "uh", "hmm", "mm", "mm-hmm", "uh-huh", "uh-uh", "mm-mm", "er", "erm", "hm", "mhm", "huh"}
GAP = 0.7


def download(url: str, target: Path) -> Path:
    if target.is_file() and target.stat().st_size > 0:
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".part")
    print(f"İndiriliyor: {url}")
    with urllib.request.urlopen(url, timeout=60) as resp, tmp.open("wb") as fh:
        while block := resp.read(1 << 20):
            fh.write(block)
    tmp.replace(target)
    return target


def speaker_words(archive: zipfile.ZipFile, meeting: str, limit: float):
    """(başlangıç, bitiş, konuşmacı, metin, noktalama mı) listesi."""
    out = []
    pattern = re.compile(rf"words/{meeting}\.([A-Z])\.words\.xml$")
    for name in archive.namelist():
        m = pattern.search(name)
        if not m:
            continue
        root = ET.fromstring(archive.read(name))
        for el in root:
            if not el.tag.endswith("w") or el.get("starttime") is None:
                continue
            start, end = float(el.get("starttime")), float(el.get("endtime", el.get("starttime")))
            if start >= limit:
                continue
            out.append((start, end, m.group(1), (el.text or "").strip(), el.get("punc") == "true"))
    return sorted(out)


def build_lines(words) -> list[tuple[float, float, str, str]]:
    lines: list[tuple[float, float, str, str]] = []
    current: dict[str, list] = {}
    for start, end, spk, text, punc in sorted(words, key=lambda w: (w[2], w[0])):
        cur = current.get(spk)
        if punc:
            if cur:
                cur[2].append(text)
                if text in ".?!":
                    lines.append((cur[0], cur[1], spk, cur[2]))
                    current.pop(spk)
            continue
        if text.lower() in FILLERS:
            continue
        if cur and start - cur[1] > GAP:
            lines.append((cur[0], cur[1], spk, cur[2]))
            cur = None
        if cur is None:
            cur = current[spk] = [start, end, []]
        cur[1] = end
        cur[2].append(text)
    lines += [(c[0], c[1], spk, c[2]) for spk, c in current.items()]
    out = []
    for start, end, spk, parts in lines:
        text = ""
        for p in parts:
            text += p if p in ".,?!" or p.startswith("'") else (" " + p if text else p)
        if re.search(r"[A-Za-z0-9]", text):
            out.append((start, end, spk, text))
    return sorted(out)


def srt_time(t: float) -> str:
    ms = round(t * 1000)
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--toplantilar", default="ES2004a,IS1009a,TS3003a")
    ap.add_argument("--dakika", type=float, default=15.0)
    ap.add_argument("--set", default=str(OLCUM / "set.json"))
    args = ap.parse_args()
    limit = args.dakika * 60
    raw = OLCUM / "kaynak" / "ami"
    annot = download(ANNOT_URL, raw / "ami_public_manual_1.6.2.zip")
    set_path = Path(args.set)
    data = json.loads(set_path.read_text(encoding="utf-8"))
    items = {it["id"]: it for it in data["items"]}
    with zipfile.ZipFile(annot) as archive:
        for meeting in args.toplantilar.split(","):
            meeting = meeting.strip()
            src = download(AUDIO_URL.format(m=meeting), raw / f"{meeting}.Mix-Headset.wav")
            wav = OLCUM / "medya" / f"ami-{meeting}.wav"
            subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", str(src), "-t", str(limit),
                            "-ac", "1", "-ar", "16000", str(wav)], check=True)
            lines = build_lines(speaker_words(archive, meeting, limit))
            ref = OLCUM / "referans" / f"ami-{meeting}.en.srt"
            with ref.open("w", encoding="utf-8") as fh:
                for n, (start, end, _spk, text) in enumerate(lines, 1):
                    fh.write(f"{n}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n\n")
            short = sum(len(t.split()) <= 3 for *_x, t in lines)
            print(f"{meeting}: {len(lines)} satır ({short} kısa), {wav.name}")
            items[f"ami-{meeting}"] = {
                "id": f"ami-{meeting}",
                "media": f"medya/{wav.name}",
                "language": "en",
                "reference": f"referans/{ref.name}",
                "translations": {},
                "source": f"AMI {meeting} Mix-Headset, ilk {args.dakika:g} dk (CC BY 4.0), elle yazım 1.6.2",
            }
    data["items"] = list(items.values())
    set_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
