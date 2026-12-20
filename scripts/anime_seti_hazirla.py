"""Kendi videolarınızdan ve insan yapımı altyazılarınızdan kişisel ölçüm seti hazırlar.

Kaynak dilde doğru transkript yoksa da ölçüm yapılabilir: insan çevirisinin zamanlaması, hangi
konuşmanın kaçırıldığını (kapsam), altyazı sınırlarının ne kadar uyduğunu ve uçtan uca çevirinin
kalitesini (chrF) ölçmeye yeter. Örnek (Re:Zero Break Time bölümleri, Türkçe ASS altyazılarla):

    .venv\\Scripts\\python scripts\\anime_seti_hazirla.py ^
        --video "C:\\...\\Breaktime" --altyazi "C:\\...\\Breaktime\\tr" --bolum 8-16

Video ve altyazı adları aynı bölüm numarasını taşımalıdır (BT-S4B8.mp4 ↔ BT_S4B8.ass gibi).
Set, mutlak yollarla olcum/yerel/ altına yazılır; bu klasör git'e girmez (kişisel dosyalar).
Dosyalarınız yalnızca okunur.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

VIDEO_EXT = {".mp4", ".mkv", ".webm", ".m4v", ".mov", ".avi"}
SUB_EXT = {".ass", ".ssa", ".srt", ".vtt"}

# Re:Zero adları (Türkçe çeviride Latin harfli yazılanlar). Türkçe sözcüklerle karışabilecek kısa
# adlar (Al → "al", Ana → "ana", Rem → "rem uykusu") bilerek yok; Aldebaran, Anastasia kullanılır.
REZERO_TERMS = [
    "Subaru", "Emilia", "Beatrice", "Ram", "Roswaal", "Otto", "Garfiel", "Echidna", "Elsa", "Reinhard",
    "Felt", "Aldebaran", "Priscilla", "Russell", "Fellow", "Crusch", "Felix", "Ferris", "Wilhelm",
    "Anastasia", "Julius", "Petra", "Frederica", "Meili", "Shaula", "Capella", "Regulus", "Sirius",
    "Puck", "Heinkel", "Schult", "Vollachia", "Lugunica", "Volcanica", "Reid", "Satella", "Flugel",
    "Theresia", "Kenrou", "Halibel", "Ricardo", "Louanna", "Natsuki", "Vincent", "Liliana", "Clind",
    "Rom", "Echidna", "Minerva", "Typhon", "Daphne", "Sekhmet", "Carmilla", "Pandora", "Hector",
]


def episode(name: str) -> int | None:
    match = re.search(r"(\d+)\D*$", Path(name).stem)
    return int(match.group(1)) if match else None


def parse_range(text: str) -> set[int]:
    chosen: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            chosen.update(range(int(a), int(b) + 1))
        elif part:
            chosen.add(int(part))
    return chosen


def main() -> int:
    parser = argparse.ArgumentParser(description="Kişisel ölçüm seti hazırlar (video + insan altyazısı).")
    parser.add_argument("--video", required=True, help="Videoların klasörü")
    parser.add_argument("--altyazi", required=True, help="İnsan altyazılarının klasörü")
    parser.add_argument("--bolum", default="", help="Bölüm numaraları (ör. 8-16 ya da 8,9,12); boşsa hepsi")
    parser.add_argument("--dil", default="ja", help="Konuşma dili (varsayılan ja)")
    parser.add_argument("--hedef", default="tr", help="Altyazıların dili (varsayılan tr)")
    parser.add_argument("--onek", default="anime", help="Öğe kimliği öneki")
    parser.add_argument("--adlar", default="rezero", help="'rezero' ya da virgülle ad listesi; 'yok' için boş")
    parser.add_argument("--cikti", default=str(ROOT / "olcum" / "yerel" / "set-anime.json"))
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    from otoaltyazi.bench import read_reference, term_counts

    videos = {episode(p.name): p for p in Path(args.video).iterdir() if p.suffix.lower() in VIDEO_EXT}
    subs = {episode(p.name): p for p in Path(args.altyazi).iterdir() if p.suffix.lower() in SUB_EXT}
    wanted = parse_range(args.bolum) if args.bolum else set(videos) & set(subs)
    terms = REZERO_TERMS if args.adlar == "rezero" else [t.strip() for t in args.adlar.split(",") if t.strip()]

    items = []
    for n in sorted(k for k in wanted if k is not None):
        if n not in videos or n not in subs:
            print(f"  {n}. bölüm atlandı: {'video' if n not in videos else 'altyazı'} yok")
            continue
        lines = read_reference(subs[n])
        text = " ".join(line.text for line in lines)
        present = sorted({t for t, c in term_counts(text, terms).items() if c})
        items.append({
            "id": f"{args.onek}-{n:02d}",
            "media": str(videos[n].resolve()),
            "language": args.dil,
            "translations": {args.hedef: str(subs[n].resolve())},
            "terms": present,
            "source": f"{videos[n].name} + {subs[n].name} ({len(lines)} satır)",
        })
        print(f"  {items[-1]['id']}: {len(lines)} satır, adlar: {', '.join(present) or '–'}")
    if not items:
        print("HATA: eşleşen video/altyazı bulunamadı.")
        return 1
    out = Path(args.cikti)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"items": items}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Hazır: {out} ({len(items)} öğe)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
