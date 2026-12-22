"""Komut satırı arayüzü.

Masaüstü uygulaması bu komutları ayrı bir süreçte '--json-progress' ile çalıştırır: ilerleme,
sonuç ve hatalar stdout'a satır başına bir JSON nesnesi olarak yazılır; diğer her şey stderr'e gider.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import __version__, config, languages

log = logging.getLogger("otoaltyazi")

STAGE_NAMES = {
    "download": "İndirme",
    "transcribe": "Transkript",
    "translate": "Çeviri",
    "export": "Dışa aktarma",
    "bench": "Ölçüm",
}


class Reporter:
    def __init__(self, json_mode: bool, out=None):
        self.json_mode = json_mode
        self._out = out or sys.stdout
        self._last_time = 0.0
        self._last_value: dict[str, float] = {}
        if json_mode:
            sys.stdout = sys.stderr  # kütüphanelerin yazdıkları protokolü bozmasın

    def _emit(self, payload: dict) -> None:
        self._out.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self._out.flush()

    def progress(self, stage: str, value: float, message: str = "") -> None:
        now = time.monotonic()
        last = self._last_value.get(stage)
        if (
            value not in (0.0, 1.0, -1.0)
            and last is not None
            and now - self._last_time < 0.2
            and abs(value - last) < 0.02
        ):
            return
        self._last_time, self._last_value[stage] = now, value
        if self.json_mode:
            self._emit({"type": "progress", "stage": stage, "value": round(value, 4), "message": message})
            return
        label = STAGE_NAMES.get(stage, stage)
        pct = "  ..." if value < 0 else f"{value * 100:5.1f}%"
        sys.stderr.write(f"\r[{label}] {pct} {message[:80]:<80}")
        if value >= 1.0:
            sys.stderr.write("\n")
        sys.stderr.flush()

    def result(self, data: dict) -> None:
        if self.json_mode:
            self._emit({"type": "result", "data": data})
            return
        for key, value in data.items():
            if isinstance(value, list):
                print(f"{key}:")
                for item in value:
                    print(f"  {item}")
            else:
                print(f"{key}: {value}")

    def error(self, message: str, detail: str = "") -> None:
        if self.json_mode:
            self._emit({"type": "error", "message": message, "detail": detail})
        else:
            print(f"\nHATA: {message}", file=sys.stderr)


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def setup_logging(json_mode: bool, filename: str = "isci.log") -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    try:
        file_handler = RotatingFileHandler(
            config.log_dir() / filename, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root.addHandler(file_handler)
    except OSError:
        pass
    stream = logging.StreamHandler(sys.stderr)
    stream.setLevel(logging.INFO if json_mode else logging.WARNING)
    stream.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))
    root.addHandler(stream)
    for noisy in ("httpx", "httpx2", "urllib3", "huggingface_hub", "faster_whisper"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# --- Argümanlar ---------------------------------------------------------------------


def _split(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _lang_list(value: str) -> list[str]:
    result = []
    for code in _split(value):
        lang = languages.get(code)
        if lang is None:
            raise ValueError(f"Bilinmeyen dil kodu: {code}")
        result.append(lang.code)
    return result


def _add_common(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--json-progress", action="store_true", help=argparse.SUPPRESS)
    sp.add_argument("--settings", dest="settings_file",
                    help="Ayarları bu dosyadan oku (varsayılan: kullanıcı ayar dosyası); iş kuyruğu kullanır")
    sp.add_argument("--whisper", help="Whisper modeli (ör. large-v3-turbo, large-v3, medium, small)")
    mode = sp.add_mutually_exclusive_group()
    mode.add_argument("--batched", dest="batched", action="store_true", default=None,
                      help="Toplu çözümleme (GPU'da birkaç kat hızlı)")
    mode.add_argument("--sequential", dest="batched", action="store_false",
                      help="Sıralı çözümleme (önceki kesitin zamanlamasını kullanır)")
    sp.add_argument("--chunk", type=int, help="Toplu çözümlemede en uzun parça (sn, 5–30)")
    sp.add_argument("--nllb-model", help="NLLB model klasörü (ör. nllb-200-distilled-1.3B, nllb-200-3.3B)")
    sp.add_argument("--device", choices=config.DEVICES, help="auto, cuda ya da cpu")
    sp.add_argument("--from", dest="source_lang", help="Kaynak dil kodu ya da 'auto' (varsayılan)")
    sp.add_argument("--to", dest="targets", help="Hedef diller, virgülle ayrılmış (ör. tr,en)")
    sp.add_argument("--engine", choices=config.ENGINES,
                    help="Çeviri motoru: nllb (çevrimdışı), deepl ya da llm (yerel dil modeli)")
    sp.add_argument("--llm-model", help="Yerel dil modeli: models\\llm içindeki GGUF dosyası "
                                        "(ör. Hy-MT3-7B-Q4_K_M.gguf)")
    sp.add_argument("--profile", help="Hazır profil: youtube, yayin (Netflix tarzı), dikey (Shorts/Reels) "
                                      "ya da kendi şablonunuzun adı; kuralları, çıktıları ve yakma stilini ayarlar")
    sp.add_argument("--outputs", help="Çıktılar, virgülle: srt,vtt,ass,soft,hard")
    sp.add_argument("--bilingual", action="store_true",
                    help="Hedef dil altyazılarını orijinalle birlikte yaz (çift dilli: video.tr+en.srt)")
    sp.add_argument("--out", dest="output_dir", help="Çıktı klasörü (varsayılan: Belgeler/Altyazar)")
    sp.add_argument("--hard-langs", help="Videoya yakılacak diller (varsayılan: ilk hedef dil)")
    sp.add_argument("--hotwords", help="Tanınmasına yardım edilecek özel isim/terimler")
    sp.add_argument("--no-source-subs", action="store_true", help="Kaynak dildeki altyazıyı ekleme")
    sp.add_argument("--no-shots", action="store_true",
                    help="Altyazı giriş ve çıkışlarını sahne geçişlerine hizalama")
    sp.add_argument("--no-classify", action="store_true",
                    help="Olası atlanmış konuşmaları ses sınıflandırıcıyla ayıklama (hepsi gösterilir)")
    sp.add_argument("--highlight-words", action="store_true",
                    help="Yakılmış altyazıda konuşulan kelimeyi vurgula (orijinalde gerçek, çeviride tahmini zaman)")
    sp.add_argument("--no-existing-subs", action="store_true",
                    help="Linkteki videonun hazır (insan yapımı) altyazısını indirme ve kullanma; transkript çıkar")
    sp.add_argument("--speakers", nargs="?", const=0, type=int, metavar="SAYI",
                    help="Konuşmacıları ayır; sayı verilmezse kendiliğinden bulunur")
    sp.add_argument("--speaker-style", choices=("none", "dash", "name"),
                    help="Altyazıda konuşmacı değişimi: none, dash (- …) ya da name (Ad: …)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="otoaltyazi", description="Videolardan otomatik transkript ve çok dilli altyazı üretir."
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="Tam akış: (linkse indir) → transkript → çeviri → dışa aktar")
    run.add_argument("input", help="Video dosyası ya da link")
    run.add_argument("--project", help="Proje dosyasının yolu (varsayılan: video adı + .altyazi.json)")
    run.add_argument("--audio-only", action="store_true", help="Linkten yalnızca sesi indir")
    _add_common(run)

    dl = sub.add_parser("download", help="Linkten video ya da ses indir")
    dl.add_argument("url")
    dl.add_argument("--audio-only", action="store_true")
    dl.add_argument("--quality", choices=("best", "1080", "720", "480"))
    _add_common(dl)

    tr = sub.add_parser("transcribe", help="Transkript çıkar ve proje dosyası oluştur")
    tr.add_argument("input")
    tr.add_argument("--project")
    tr.add_argument("--keep-from", help="Sözlüğü ve video bilgisini bu proje dosyasından al "
                                        "(varsayılan: --project dosyası varsa o)")
    _add_common(tr)

    tl = sub.add_parser("translate", help="Proje dosyasındaki satırları çevir")
    tl.add_argument("--project", required=True)
    tl.add_argument("--force", action="store_true", help="Güncel olanlar dahil hepsini yeniden çevir")
    _add_common(tl)

    al = sub.add_parser("alternatives", help="Bir satır için taze ve alternatif çeviriler üret (proje değişmez)")
    al.add_argument("--project", required=True)
    al.add_argument("--row", type=int, required=True, help="Satır numarası (1'den başlar)")
    al.add_argument("--lang", required=True, help="Hedef dil kodu (ör. tr)")
    al.add_argument("--count", type=int, default=3, help="En çok kaç seçenek (varsayılan 3)")
    _add_common(al)

    sh = sub.add_parser("shorten", help="Okuma hızını aşan çevirileri yerel dil modeliyle kısalt")
    sh.add_argument("--project", required=True)
    sh.add_argument("--lang", required=True, help="Hedef dil kodu (ör. tr)")
    sh.add_argument("--rows", type=parse_rows, default=None,
                    help="Yalnızca bu satırları içeren cümleler (ör. 3,7-9; 1'den başlar)")
    sh.add_argument("--apply", action="store_true", help="Önerileri projeye yaz (varsayılan: yalnızca göster)")
    _add_common(sh)

    rt = sub.add_parser("retranscribe",
                        help="Projede bir zaman aralığını VAD'sız yeniden çöz (atlanmış konuşma için)")
    rt.add_argument("--project", required=True)
    rt.add_argument("--start", dest="range_start", type=parse_time, required=True,
                    help="Başlangıç: saniye ya da dk:sn (ör. 83.5 ya da 1:23.5)")
    rt.add_argument("--end", dest="range_end", type=parse_time, required=True, help="Bitiş (aynı biçim)")
    rt.add_argument("--dry-run", action="store_true", help="Projeyi değiştirme, yalnızca sonucu yaz")
    _add_common(rt)

    su = sub.add_parser("suspects", help="Olası atlanmış konuşma bölgelerini ses sınıflandırıcıyla puanla")
    su.add_argument("--project", required=True)
    su.add_argument("--dry-run", action="store_true", help="Projeyi değiştirme, yalnızca puanları yaz")
    _add_common(su)

    im = sub.add_parser("import-subs", help="Hazır altyazı dosyasından (.srt/.vtt/.ass) proje oluştur, "
                                            "transkript çıkarmadan")
    im.add_argument("subtitle", help="Altyazı dosyası")
    im.add_argument("--media", required=True, help="Altyazının ait olduğu video ya da ses dosyası")
    im.add_argument("--lang", help="Altyazının dili (varsayılan: dosya adından ya da yazı sisteminden tahmin)")
    im.add_argument("--project", help="Proje dosyası (varsayılan: videonun proje yolu)")
    _add_common(im)

    sh = sub.add_parser("shots", help="Projenin videosunda sahne geçişlerini bul ve altyazıları onlara hizala")
    sh.add_argument("--project", required=True)
    sh.add_argument("--dry-run", action="store_true",
                    help="Projeyi değiştirme, yalnızca geçişleri ve hizalanan satır sayısını yaz")
    _add_common(sh)

    sv = sub.add_parser("serve", help=argparse.SUPPRESS)  # masaüstü uygulamasının kalıcı işçisi
    sv.add_argument("--idle", type=float, default=SERVE_IDLE_SECONDS,
                    help="Bu kadar saniye istek gelmezse çık (modeller bellekten çıkar)")
    sv.add_argument("--json-progress", action="store_true", help=argparse.SUPPRESS)

    sk = sub.add_parser("speakers", help="Var olan projenin satırlarını konuşmacılarla etiketle (bölmeden)")
    sk.add_argument("--project", required=True)
    _add_common(sk)

    ex = sub.add_parser("export", help="Altyazı dosyalarını ve videoları üret")
    ex.add_argument("--project", required=True)
    _add_common(ex)

    dr = sub.add_parser("doctor", help="Sistem kontrolü")
    dr.add_argument("--quick", action="store_true", help="Ağ ve GPU denemelerini atla")
    dr.add_argument("--gpu-test", action="store_true", help=argparse.SUPPRESS)
    _add_common(dr)

    bn = sub.add_parser(
        "bench", help="Ölçüm setiyle transkript ve çeviri kalitesini ölç",
        description="Ayarlar, kendi ayar dosyanızdan değil varsayılanlardan başlar (yalnızca yollar ve "
                    "cihaz alınır); değiştirmek için --whisper, --sequential, --engine gibi seçenekleri kullanın.",
    )
    bn.add_argument("--set", dest="bench_set", help="Ölçüm seti dosyası (varsayılan: olcum/set.json)")
    bn.add_argument("--items", help="Yalnızca bu öğeler; virgülle, önek de olur (ör. fleurs-tr)")
    bn.add_argument("--label", help="Sonuç için kısa ad (varsayılan: model ve ayarlardan)")
    bn.add_argument("--no-translate", action="store_true", help="Yalnızca konuşma tanımayı ölç")
    bn.add_argument("--cache", action="store_true", help="Transkript ve çeviri önbelleğini kullan")
    bn.add_argument("--no-snap", action="store_true", help="Kelime zamanlarını konuşma bölgelerine hizalama")
    bn.add_argument("--no-level", action="store_true", help="Kısık konuşma bölgelerini yükseltme")
    bn.add_argument("--no-repair", action="store_true", help="Toplu çözümlemenin atladığı konuşmayı yeniden çözme")
    bn.add_argument("--no-loud", action="store_true",
                    help="VAD'ın kaçırdığı yüksek sesli bölgeleri yeniden çözme (karşılaştırma için)")
    bn.add_argument("--no-phrases", action="store_true",
                    help="Boşluksuz dillerde ifade sınırı kullanma (eski bölme; karşılaştırma için)")
    bn.add_argument("--report", action="store_true", help="Kaydedilmiş ölçümleri karşılaştır")
    _add_common(bn)
    return parser


def apply_overrides(settings: config.Settings, args: argparse.Namespace) -> None:
    if getattr(args, "profile", None):  # önce profil; ardından gelen seçenekler onu ezebilir
        from . import profiles

        profile = profiles.find(args.profile)
        profiles.apply_profile(settings, profile.key if profile else args.profile)
    if args.whisper:
        settings.whisper_model = args.whisper
        settings.language_models = {}  # açıkça seçilen model, dile özel modele de üstün gelir
    if args.batched is not None:
        settings.whisper_batched = args.batched
    if getattr(args, "chunk", None):
        settings.whisper_chunk_length = args.chunk
    if args.nllb_model:
        from .translate.nllb import NLLB_MODELS

        if args.nllb_model not in NLLB_MODELS:
            raise ValueError(f"Bilinmeyen NLLB modeli: {args.nllb_model} (geçerli: {', '.join(NLLB_MODELS)})")
        settings.nllb_model = args.nllb_model
    if args.llm_model:
        name = Path(args.llm_model).name
        settings.llm_model = name if name.lower().endswith(".gguf") else name + ".gguf"
    if args.device:
        settings.device = args.device
    if args.source_lang:
        src = args.source_lang.strip().lower()
        if src != "auto":
            lang = languages.get(src)
            if lang is None or not lang.whisper:
                raise ValueError(f"Konuşma tanıma bu dili desteklemiyor ya da kod bilinmiyor: {src}")
            src = lang.whisper
        settings.source_lang = src
    if args.targets:
        settings.target_langs = _lang_list(args.targets)
    if args.engine:
        settings.engine = args.engine
    if args.outputs:
        outputs = _split(args.outputs)
        bad = [o for o in outputs if o not in config.OUTPUT_KINDS]
        if bad:
            raise ValueError(f"Bilinmeyen çıktı türü: {', '.join(bad)} (geçerli: {', '.join(config.OUTPUT_KINDS)})")
        settings.outputs = outputs
    if args.output_dir:
        settings.output_dir = args.output_dir
    if args.hard_langs:
        settings.hard_langs = _lang_list(args.hard_langs)
    if args.hotwords is not None:
        settings.hotwords = args.hotwords
    if args.no_source_subs:
        settings.include_source_subs = False
    if getattr(args, "no_classify", False):
        settings.classify_suspects = False
    if getattr(args, "bilingual", False):
        settings.bilingual = True
    if getattr(args, "highlight_words", False):
        settings.burn_highlight = True
    if getattr(args, "no_existing_subs", False):
        settings.use_existing_subs = False
    if getattr(args, "no_shots", False):
        settings.snap_to_shots = False
    if getattr(args, "quality", None):
        settings.download_quality = args.quality
    if getattr(args, "speakers", None) is not None:
        if args.speakers < 0 or args.speakers > 20:
            raise ValueError("Konuşmacı sayısı 0 (kendiliğinden) ile 20 arasında olmalı.")
        settings.diarize = True
        settings.num_speakers = args.speakers
    if getattr(args, "speaker_style", None):
        settings.speaker_style = args.speaker_style


# --- Komutlar -----------------------------------------------------------------------


def cmd_run(args, settings, rep: Reporter) -> None:
    from . import pipeline

    kept: list[str] = []
    project, written, path = pipeline.run_all(
        args.input, settings, rep.progress, project_path=args.project, audio_only=args.audio_only or None,
        on_backup=kept.append,
    )
    rep.result({
        "project": str(path),
        "media": project.media_path,
        "language": project.language,
        "cues": len(project.cues),
        "files": [str(p) for p in written],
        **({"backup": kept[0]} if kept else {}),
    })


def cmd_download(args, settings, rep: Reporter) -> None:
    from . import pipeline

    path = pipeline.download_media(args.url, settings, rep.progress, audio_only=args.audio_only or None)
    rep.result({"media": str(path)})


def cmd_transcribe(args, settings, rep: Reporter) -> None:
    from . import pipeline

    path = Path(args.project) if args.project else pipeline.default_project_path(args.input, settings)
    previous = pipeline.load_previous(args.keep_from or path, args.input)  # sözlük ve video bilgisi korunur
    project = pipeline.transcribe_media(args.input, settings, rep.progress, previous=previous)
    kept = _save_over(project, path)
    rep.result({"project": str(path), "language": project.language, "cues": len(project.cues), **kept})


def _save_over(project, path: Path) -> dict:
    """Projeyi yazar; aynı adlı eski proje farklıysa kopyası saklanır: {"backup": yol} ya da {}."""
    from . import pipeline

    backup = pipeline.ProjectBackup(path)
    backup.take()
    project.save(path)
    kept = backup.finish(project)
    return {"backup": kept} if kept else {}


def cmd_translate(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    project = Project.load(args.project)
    counts = pipeline.translate_targets(project, settings, rep.progress, force=args.force)
    project.save(args.project)
    rep.result({"project": args.project, "translated_units": counts})


def cmd_alternatives(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    project = Project.load(args.project)
    result = pipeline.line_alternatives(project, args.row - 1, args.lang, settings,
                                        max(1, min(args.count, 8)), rep.progress)
    if rep.json_mode:
        rep.result(result)
        return
    print(f"Kaynak: {result['source']}")
    for n, option in enumerate(result["options"], 1):
        print(f"{n}. {option['text']}")


def parse_rows(text: str) -> set[int]:
    """'3,7-9' → {2, 6, 7, 8} (satır numaraları 1'den başlar, sonuç 0'dan)."""
    rows: set[int] = set()
    try:
        for part in str(text).split(","):
            part = part.strip()
            if not part:
                continue
            first, _, last = part.partition("-")
            a, b = int(first), int(last or first)
            if a < 1 or b < a:
                raise ValueError
            rows.update(range(a - 1, b))
    except ValueError:
        raise argparse.ArgumentTypeError(f"Geçersiz satır listesi: {text}") from None
    return rows


def cmd_shorten(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    project = Project.load(args.project)
    result = pipeline.shorten_translations(project, args.lang, settings, args.rows, rep.progress)
    if args.apply and result["items"]:
        track = project.ensure_track(result["lang"])
        for item in result["items"]:
            for row, text in item["rows"].items():
                track.texts[row] = text
                track.sources[row] = project.cues[row].text
        project.save(args.project)
    if rep.json_mode:
        rep.result(result)
        return
    for item in result["items"]:
        span = f"{item['unit'][0] + 1}" + (f"–{item['unit'][-1] + 1}" if len(item["unit"]) > 1 else "")
        mark = "" if item["fits"] else "  (hâlâ sığmıyor)"
        print(f"{span}: [{len(item['old'])}→{len(item['new'])}/{item['limit']}]{mark}")
        print(f"   - {item['old']}\n   + {item['new']}")
    print(f"{result['checked']} cümle sınırı aşıyordu; {len(result['items'])} tanesi için kısaltma önerildi"
          + ("" if args.apply else " (--apply ile projeye yazılır)."))


def parse_time(text: str) -> float:
    """'83.5', '1:23.5' ya da '0:01:23,5' → saniye."""
    parts = str(text).strip().replace(",", ".").split(":")
    try:
        value = 0.0
        for part in parts:
            value = value * 60 + float(part)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Geçersiz zaman: {text}") from None
    if value < 0 or len(parts) > 3:
        raise argparse.ArgumentTypeError(f"Geçersiz zaman: {text}")
    return value


def cmd_retranscribe(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    if args.range_end <= args.range_start:
        raise ValueError("Bitiş başlangıçtan sonra olmalı.")
    project = Project.load(args.project)
    model = args.whisper if getattr(args, "whisper", None) else ""
    result = pipeline.retranscribe_range(project, args.range_start, args.range_end, settings, model, rep.progress)
    if not args.dry_run:
        first, count = pipeline.apply_retranscription(project, result)
        project.save(args.project)
        result["first"], result["count"] = first, count
    if rep.json_mode:
        rep.result(result)
        return
    print(f"{len(result['rows'])} satır yerine {len(result['cues'])} satır ({result['model']}):")
    for cue in result["cues"]:
        print(f"  {cue['start']:8.2f} → {cue['end']:8.2f}  {cue['text']}")
    if args.dry_run:
        print("(--dry-run: proje değiştirilmedi)")


def cmd_shots(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    project = Project.load(args.project)
    found = pipeline.find_shots(project, settings, rep.progress)
    snapped = pipeline.snap_project_to_shots(project, settings)
    if not args.dry_run:
        project.save(args.project)
    if rep.json_mode:
        rep.result({"shot_changes": [round(t, 3) for t in project.shot_changes],
                    "frame_rate": round(project.frame_rate, 3), "snapped": snapped})
        return
    print(f"{found} sahne geçişi bulundu; {snapped} satır hizalandı"
          + (" (--dry-run: proje değiştirilmedi)" if args.dry_run else "."))


def cmd_suspects(args, settings, rep: Reporter) -> None:
    from . import audiotag, pipeline
    from .models import Project

    project = Project.load(args.project)
    unlikely = pipeline.score_suspects(project, settings, rep.progress)
    scored = len(project.suspect_scores) == len(project.suspects) and bool(project.suspects)
    if scored and not args.dry_run:
        project.save(args.project)
    if rep.json_mode:
        rep.result({"suspects": [[a, b] for a, b in project.suspects], "scores": project.suspect_scores,
                    "unlikely": unlikely, "scored": scored})
        return
    if not project.suspects:
        print("Projede olası atlanmış konuşma işareti yok.")
        return
    if not scored:
        print("Bölgeler sınıflandırılamadı (ayrıntı günlükte); hepsi gösterilmeye devam eder.")
        return
    for (a, b), score in zip(project.suspects, project.suspect_scores):
        mark = "konuşma olabilir" if audiotag.likely(score) else "müzik/efekt/kahkaha"
        print(f"{a:8.2f}–{b:8.2f} sn  puan {score:+.3f}  {mark}")
    print(f"{len(project.suspects)} bölgeden {unlikely} tanesi konuşma sayılmadı"
          + (" (--dry-run: proje değiştirilmedi)." if args.dry_run else "."))


def cmd_import_subs(args, settings, rep: Reporter) -> None:
    from . import languages, pipeline
    from .importsub import guess_language, project_from_subtitles, read_cues

    if not Path(args.media).is_file():
        raise FileNotFoundError(f"Dosya bulunamadı: {args.media}")
    lang = args.lang or guess_language(args.subtitle, read_cues(args.subtitle))
    if not lang:
        raise ValueError("Altyazının dili tahmin edilemedi; --lang ile belirtin (ör. --lang en).")
    path = Path(args.project) if args.project else pipeline.default_project_path(args.media, settings)
    previous = pipeline.load_previous(path, args.media)
    from .download import load_media_info

    project = project_from_subtitles(args.media, args.subtitle, lang, previous,
                                     load_media_info(args.media) or None)
    kept = _save_over(project, path)
    if rep.json_mode:
        rep.result({"project": str(path), "language": project.language, "cues": len(project.cues), **kept})
        return
    print(f"{len(project.cues)} satır ({languages.name_of(project.language)}) alındı: {path}")
    if kept:
        print(f"Önceki proje saklandı: {kept['backup']}")


def cmd_speakers(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    project = Project.load(args.project)
    found = pipeline.label_speakers(project, settings, rep.progress)
    project.save(args.project)
    rep.result({"project": args.project, "speakers": found})


def cmd_export(args, settings, rep: Reporter) -> None:
    from . import pipeline
    from .models import Project

    project = Project.load(args.project)
    written = pipeline.export_project(project, settings, rep.progress)
    rep.result({"files": [str(p) for p in written]})


def cmd_doctor(args, settings, rep: Reporter) -> None:
    from . import doctor

    if args.gpu_test:
        rep.result(doctor.gpu_selftest(settings))
        return
    checks = doctor.run_checks(settings, quick=args.quick)
    if rep.json_mode:
        rep.result({"checks": [c.to_dict() for c in checks]})
    else:
        print(doctor.format_report(checks))


def cmd_bench(args, settings, rep: Reporter) -> None:
    from . import bench

    set_path = Path(args.bench_set) if args.bench_set else bench.DEFAULT_SET
    results_dir = set_path.parent / "sonuclar"
    if args.report:
        print(bench.format_report(bench.load_results(results_dir)))
        return
    items = bench.load_set(set_path)
    if args.items:
        items = bench.filter_items(items, _split(args.items))
    if args.no_snap:
        settings.snap_to_speech = False
    if args.no_level:
        settings.level_quiet_speech = False
    if args.no_repair:
        settings.repair_gaps = False
    if args.no_phrases:
        settings.phrase_breaks = False
    if args.no_loud:
        settings.repair_loud = False
    result = bench.run_bench(
        items, settings,
        targets=settings.target_langs if args.targets else None,
        translate=not args.no_translate,
        use_cache=args.cache,
        label=args.label or "",
        progress=rep.progress,
    )
    path = bench.save_result(result, results_dir)
    if rep.json_mode:
        rep.result({"result": str(path), "summary": result["summary"]})
    else:
        print(bench.format_result(result))
        print(f"\nSonuç kaydedildi: {path}")


HANDLERS = {
    "run": cmd_run,
    "download": cmd_download,
    "transcribe": cmd_transcribe,
    "translate": cmd_translate,
    "export": cmd_export,
    "speakers": cmd_speakers,
    "alternatives": cmd_alternatives,
    "shorten": cmd_shorten,
    "retranscribe": cmd_retranscribe,
    "shots": cmd_shots,
    "suspects": cmd_suspects,
    "import-subs": cmd_import_subs,
    "doctor": cmd_doctor,
    "bench": cmd_bench,
}


# --- Kalıcı işçi -------------------------------------------------------------------

SERVE_IDLE_SECONDS = 600.0
# Kalıcı işçide çalışan komutlar: satır düzeyinde, sık tekrarlanan ve model yüklemesi baskın olanlar.
SERVE_COMMANDS = ("alternatives", "retranscribe", "shorten")


def serve(idle: float = SERVE_IDLE_SECONDS) -> int:
    """Masaüstü uygulamasının kalıcı işçisi: modeli istekler arasında bellekte tutar.

    stdin'den satır başına bir istek okur: {"args": ["alternatives", "--project", …]}. Her istek
    tek seferlik komutla aynı JSON satırlarını yazar, ardından {"type": "done", "ok": bool} gelir.
    stdin kapanınca model bırakılır ve süreç çıkar; 'idle' saniye istek gelmezse süreç kapanır.
    """
    import os
    import threading

    from . import pipeline

    out = sys.stdout
    sys.stdout = sys.stderr  # kütüphanelerin yazdıkları protokolü bozmasın
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    # stdin'i ana iş parçacığı okur, istekler arasında. Windows'ta bir iş parçacığı borudan okurken
    # yeni bir DLL yüklemek (numpy, CTranslate2) kilitleniyordu: DLL'in C çalışma zamanı standart
    # tanıtıcıları sorgular, sorgu da bekleyen okuma bitene kadar bekler. Boşta kalma süresini
    # bu yüzden ayrı bir bekçi izler; o yalnızca süreci kapatır, boruya dokunmaz.
    lock = threading.Lock()
    stop = threading.Event()
    state = {"busy": False, "last": time.monotonic()}

    def watchdog() -> None:
        while not stop.wait(min(5.0, max(0.05, idle / 4))):
            with lock:
                if state["busy"] or time.monotonic() - state["last"] < idle:
                    continue
                log.info("Kalıcı işçi boşta kaldı; kapanıyor.")
                logging.shutdown()
                # Modeller süreçle birlikte bellekten çıkar; yerel dil modeli sunucusu da iş
                # nesnesine bağlı olduğundan kapanır (llm._kill_with_parent).
                os._exit(0)

    threading.Thread(target=watchdog, name="bekci", daemon=True).start()
    pipeline.models.enabled = True
    log.info("Kalıcı işçi hazır (boşta en çok %.0f sn).", idle)
    try:
        for line in iter(sys.stdin.readline, ""):
            with lock:
                state["busy"] = True
            try:
                if line.strip():
                    _serve_request(line, Reporter(True, out))
            finally:
                with lock:
                    state["busy"], state["last"] = False, time.monotonic()
        return 0
    finally:
        stop.set()
        pipeline.models.release()
        pipeline.models.enabled = False
        sys.stdout = out


def _serve_request(line: str, rep: Reporter) -> None:
    try:
        request = json.loads(line)
        argv = [str(a) for a in request["args"]]
        if not argv or argv[0] not in SERVE_COMMANDS:
            raise ValueError(f"Kalıcı işçide çalışmayan komut: {argv[:1]}")
        args = build_parser().parse_args(argv)
    except SystemExit:  # argparse hatası (ayrıntı stderr'de)
        rep.error("Geçersiz istek.")
        ok = False
    except (ValueError, KeyError, TypeError) as exc:
        rep.error(f"Geçersiz istek: {exc}")
        ok = False
    else:
        ok = _run_command(args, rep) == 0
    rep._emit({"type": "done", "ok": ok})


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    if args.command == "serve":
        setup_logging(True, "kalici-isci.log")
        return serve(args.idle)
    rep = Reporter(bool(args.json_progress))
    setup_logging(rep.json_mode)
    return _run_command(args, rep)


def _run_command(args: argparse.Namespace, rep: Reporter) -> int:
    settings_file = getattr(args, "settings_file", None)
    if settings_file and not Path(settings_file).is_file():
        rep.error(f"Ayar dosyası bulunamadı: {settings_file}")
        return 1
    settings = config.load_settings(Path(settings_file) if settings_file else None)
    if args.command == "bench":
        from .bench import base_settings

        settings = base_settings(settings)

    from .download import DownloadError
    from .media import MediaError
    from .translate.base import TranslationError

    known = (TranslationError, MediaError, DownloadError, FileNotFoundError, ValueError)
    try:
        apply_overrides(settings, args)
        HANDLERS[args.command](args, settings, rep)
        return 0
    except KeyboardInterrupt:
        rep.error("İşlem iptal edildi.")
        return 130
    except PermissionError as exc:
        log.warning("İşlem başarısız: %s", exc, exc_info=True)
        rep.error(f"Dosyaya erişilemedi: {exc.filename or exc}\nDosya başka bir programda açık ya da salt okunur "
                  "olabilir; klasöre yazma izniniz de olmayabilir.")
        return 1
    except known as exc:
        log.warning("İşlem başarısız: %s", exc, exc_info=True)
        rep.error(str(exc))
        return 1
    except Exception as exc:  # beklenmeyen hata: ayrıntıyı da ilet
        log.exception("Beklenmeyen hata")
        rep.error(f"Beklenmeyen hata: {exc}", traceback.format_exc())
        return 1


if __name__ == "__main__":
    sys.exit(main())
