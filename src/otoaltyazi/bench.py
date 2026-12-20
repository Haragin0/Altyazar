"""Kalite ölçümü: transkripti ve çeviriyi insan yapımı referans altyazılarla karşılaştırır.

Ölçüm seti bir JSON dosyasıdır (varsayılan: <proje>/olcum/set.json); her öğe bir medya dosyası,
konuşmanın dili, doğru transkript (SRT/VTT ya da düz metin) ve isteğe bağlı olarak başka dillerdeki
doğru çevirilerden oluşur. Ölçütler:

- WER / CER: kelime ve karakter hata oranı (düşük daha iyi). Büyük/küçük harf ve noktalama farkı
  sayılmaz; Türkçede I/ı ve İ/i doğru eşlenir.
- Başlangıç sapması: referans satırın başladığı an ile o satırın ilk kelimesinin tanındığı an
  arasındaki fark (ortanca, ms; ortalama işaretli: + geç, − erken).
- chrF: çevirinin referans çeviriyle karakter n-gram örtüşmesi (0–100, yüksek daha iyi).
  "Uçtan uca" tanınan metnin çevirisidir; "doğru metinden" doğru transkriptin çevirisidir ve
  yalnızca çeviri motorunu ölçer.
- Kapsam (insan zamanlamasıyla; kaynak referans yoksa zamanlı çeviri referansı kullanılır):
  kaçan satır = hiç kelime tanınmayan insan satırı oranı; yüksek sesli satırlar (öğede ses düzeyi
  en yüksek dörtte bir: bağırma, çağırma) ve kısa sözler (en çok 3 kelime, başka konuşmayla
  örtüşmeyen: "Yeah.", "Okay.") ayrıca sayılır. Fazla altyazı = hiçbir insan
  satırıyla örtüşmeyen altyazı (halüsinasyon, şarkı). Sınır uyumu = insan satır başlangıcına en
  yakın altyazı başlangıcının uzaklığı.
- Kelime ortasından bölme (Japonca): altyazı ve satır sınırlarının MeCab kelimelerinin içine düşme
  oranı (fugashi + unidic-lite gerekir; yoksa ölçülmez).
- İsim isabeti: setteki "terms" listesindeki adların referans çevirideki geçişlerinden kaçının
  çıktıda da geçtiği.
"""

from __future__ import annotations

import gc
import json
import logging
import math
import re
import statistics
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import __version__, config, languages
from .importsub import is_sign
from .models import Cue, Project, Word
from .segment import SegmentRules, segment_words

log = logging.getLogger(__name__)

DEFAULT_SET = config.PROJECT_ROOT / "olcum" / "set.json"
PREPARE_HINT = "Önce ölçüm setini hazırlayın: .venv\\Scripts\\python scripts\\olcum_seti_hazirla.py"
MISSING_DEPS = 'Ölçüm için ek paketler gerekli: .venv\\Scripts\\pip install -e ".[bench]"'

StageProgress = Callable[[str, float, str], None]


def _noop(stage: str, value: float, message: str = "") -> None:
    pass


class BenchError(ValueError):
    """Kullanıcıya gösterilecek ölçüm hatası."""


# --- Ölçüm seti ------------------------------------------------------------------------


@dataclass
class BenchItem:
    id: str
    media: Path
    language: str  # Whisper dil kodu
    reference: Path | None = None
    translations: dict[str, Path] = field(default_factory=dict)
    source: str = ""
    terms: list[str] = field(default_factory=list)  # çeviride doğru geçmesi beklenen adlar


@dataclass
class RefLine:
    start: float | None
    end: float | None
    text: str


def load_set(path: Path) -> list[BenchItem]:
    if not path.is_file():
        raise BenchError(f"Ölçüm seti bulunamadı: {path}\n{PREPARE_HINT}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        raise BenchError(f"Ölçüm seti okunamadı ({path.name}): {exc}") from exc
    base = path.parent

    def resolve(value: str) -> Path:
        p = Path(value)
        return p if p.is_absolute() else base / p

    items: list[BenchItem] = []
    for raw in data.get("items", []):
        item_id = str(raw.get("id") or "")
        lang = languages.get(str(raw.get("language", "")))
        if not item_id or "media" not in raw:
            raise BenchError(f"Ölçüm setinde 'id' ya da 'media' eksik: {raw}")
        if lang is None or not lang.whisper:
            raise BenchError(f"{item_id}: konuşma dili bilinmiyor: {raw.get('language')!r}")
        translations: dict[str, Path] = {}
        for code, ref in (raw.get("translations") or {}).items():
            target = languages.get(code)
            if target is None:
                raise BenchError(f"{item_id}: bilinmeyen çeviri dili: {code!r}")
            translations[target.code] = resolve(ref)
        items.append(BenchItem(
            id=item_id,
            media=resolve(raw["media"]),
            language=lang.whisper,
            reference=resolve(raw["reference"]) if raw.get("reference") else None,
            translations=translations,
            source=str(raw.get("source", "")),
            terms=[str(t) for t in raw.get("terms") or [] if str(t).strip()],
        ))
    if not items:
        raise BenchError(f"Ölçüm setinde öğe yok: {path}")
    return items


def filter_items(items: list[BenchItem], selectors: list[str]) -> list[BenchItem]:
    """Kimliği seçicilerden biriyle başlayan öğeler (ör. 'fleurs-tr' → fleurs-tr-1, -2, …)."""
    chosen = [it for it in items if any(it.id == s or it.id.startswith(s) for s in selectors)]
    if not chosen:
        raise BenchError(f"Seçilen öğe bulunamadı: {', '.join(selectors)}")
    return chosen


_SUB_FORMATS = {".srt": "srt", ".vtt": "vtt", ".ass": "ass", ".ssa": "ssa"}


def read_reference(path: Path) -> list[RefLine]:
    if not path.is_file():
        raise BenchError(f"Referans dosyası bulunamadı: {path}")
    text = path.read_text(encoding="utf-8-sig")
    fmt = _SUB_FORMATS.get(path.suffix.lower())
    if fmt is None:
        return [RefLine(None, None, " ".join(line.split())) for line in text.splitlines() if line.strip()]
    import pysubs2

    subs = pysubs2.SSAFile.from_string(text, format_=fmt)
    lines: list[RefLine] = []
    for event in subs:
        content = " ".join(_SOUND_NOTE.sub(" ", event.plaintext).split())
        if content.strip(" -–—♪") and not event.is_comment and not is_sign(event, subs):
            lines.append(RefLine(event.start / 1000, event.end / 1000, content))
    return lines


# Ses notları: "(Laughter)", "[Applause]", "♪ … ♪" konuşma değildir (TED, işitme engelliler için altyazı).
_SOUND_NOTE = re.compile(r"\([^)]{1,40}\)|\[[^\]]{1,40}\]|♪[^♪]*♪?")


# --- Metin normalleştirme ------------------------------------------------------------

# Ses açıklamaları köşeli parantezle yazılır ([Müzik]); normal parantez içi okunan metin olabilir.
_BRACKETS = re.compile(r"\[[^\]]*\]|\{[^}]*\}|<[^>]*>|♪[^♪]*♪")
_DIGIT_SEPARATOR = re.compile(r"(?<=\d)[.,'’](?=\d)")
_APOSTROPHES = re.compile(r"['’‘`´ʼ]")


def normalize(text: str, lang: str) -> str:
    """Karşılaştırma için: küçük harf; noktalama ve köşeli parantezli açıklamalar ([Müzik]) yok."""
    text = unicodedata.normalize("NFKC", text)
    text = _BRACKETS.sub(" ", text)
    if lang in ("tr", "az"):
        text = text.replace("I", "ı")
    text = text.replace("İ", "i").lower()
    text = _DIGIT_SEPARATOR.sub("", text)  # 1,000 → 1000
    text = _APOSTROPHES.sub("", text)  # USOC'nin → usocnin, don't → dont
    text = "".join(ch if unicodedata.category(ch)[0] in "LNM" else " " for ch in text)
    return " ".join(text.split())


def tokenize(text: str, lang: str) -> list[str]:
    norm = normalize(text, lang)
    if languages.is_no_space(lang):
        return [ch for ch in norm if not ch.isspace()]
    return norm.split()


def join_text(texts: list[str], lang: str) -> str:
    joiner = "" if languages.is_no_space(lang) else " "
    return joiner.join(t.strip() for t in texts if t.strip())


# --- Ölçütler ----------------------------------------------------------------------------


@dataclass
class AsrScore:
    ref_words: int = 0
    sub: int = 0
    dele: int = 0
    ins: int = 0
    ref_chars: int = 0
    char_errors: int = 0
    onsets: list[float] = field(default_factory=list)  # satır başlangıcı farkı, sn; + geç, − erken
    ends: list[float] = field(default_factory=list)  # satır sonu farkı, sn

    @property
    def wer(self) -> float:
        return (self.sub + self.dele + self.ins) / self.ref_words if self.ref_words else 0.0

    @property
    def cer(self) -> float:
        return self.char_errors / self.ref_chars if self.ref_chars else 0.0

    def merge(self, other: AsrScore) -> None:
        self.ref_words += other.ref_words
        self.sub += other.sub
        self.dele += other.dele
        self.ins += other.ins
        self.ref_chars += other.ref_chars
        self.char_errors += other.char_errors
        self.onsets += other.onsets
        self.ends += other.ends

    def to_dict(self) -> dict:
        data = {
            "wer": round(self.wer, 4),
            "cer": round(self.cer, 4),
            "ref_words": self.ref_words,
            "substitutions": self.sub,
            "deletions": self.dele,
            "insertions": self.ins,
        }
        for key, values in (("onset", self.onsets), ("end", self.ends)):
            if values:
                ms = [abs(x) * 1000 for x in values]
                data.update({
                    f"{key}_median_ms": round(statistics.median(ms)),
                    f"{key}_bias_ms": round(statistics.fmean(values) * 1000),
                    f"{key}_within_300ms": round(sum(m <= 300 for m in ms) / len(ms), 3),
                    f"{key}_count": len(ms),
                })
        return data


def _orthographic_words(words: list[Word], lang: str) -> list[tuple[str, float, float]]:
    """Whisper parçalarını yazımdaki kelimelere birleştirir: ' Çin' + "'in" → " Çin'in"."""
    if languages.is_no_space(lang):
        return [(w.text, w.start, w.end) for w in words]
    merged: list[list] = []
    for w in words:
        if merged and w.text and not w.text[0].isspace():
            merged[-1][0] += w.text
            merged[-1][2] = w.end
        else:
            merged.append([w.text, w.start, w.end])
    return [(text, start, end) for text, start, end in merged]


def score_asr(ref: list[RefLine], words: list[Word], lang: str) -> AsrScore:
    """Tanınan kelimeleri referans satırlarla karşılaştırır (hizalama: Levenshtein)."""
    import jiwer

    ref_tokens: list[str] = []
    bounds: dict[int, tuple[int, int]] = {}  # referans satırı → (ilk, son) kelimesinin sırası
    for n, line in enumerate(ref):
        tokens = tokenize(line.text, lang)
        if tokens:
            bounds[n] = (len(ref_tokens), len(ref_tokens) + len(tokens) - 1)
        ref_tokens += tokens
    hyp_tokens: list[str] = []
    hyp_times: list[tuple[float, float]] = []
    for text, start, end in _orthographic_words(words, lang):
        tokens = tokenize(text, lang)
        hyp_tokens += tokens
        hyp_times += [(start, end)] * len(tokens)

    joiner = "" if languages.is_no_space(lang) else " "
    ref_text, hyp_text = joiner.join(ref_tokens), joiner.join(hyp_tokens)
    score = AsrScore(ref_words=len(ref_tokens), ref_chars=len(ref_text))
    if not ref_tokens:
        return score
    if not hyp_tokens:
        score.dele, score.char_errors = len(ref_tokens), len(ref_text)
        return score

    out = jiwer.process_words(" ".join(ref_tokens), " ".join(hyp_tokens))
    score.sub, score.dele, score.ins = out.substitutions, out.deletions, out.insertions
    chars = jiwer.process_characters(ref_text, hyp_text)
    score.char_errors = chars.substitutions + chars.deletions + chars.insertions

    matched: dict[int, int] = {}
    for chunk in out.alignments[0]:
        if chunk.type == "equal":
            for k in range(chunk.ref_end_idx - chunk.ref_start_idx):
                matched[chunk.ref_start_idx + k] = chunk.hyp_start_idx + k
    for n, (first, last) in bounds.items():
        line = ref[n]
        if line.start is not None and first in matched:
            score.onsets.append(hyp_times[matched[first]][0] - line.start)
        if line.end is not None and last in matched:
            score.ends.append(hyp_times[matched[last]][1] - line.end)
    return score


def chrf(hypotheses: list[str], references: list[str]) -> float:
    """Belge düzeyinde chrF (sacrebleu); birden çok belge birlikte puanlanır."""
    from sacrebleu.metrics import CHRF

    return CHRF().corpus_score(hypotheses, [references]).score


# --- Kapsam, sınır ve bölme ölçütleri ----------------------------------------------------

SHORT_WORDS = 3  # öğenin ortanca satır düzeyinden bu kadar yüksek satırlar "yüksek sesli"
_TOLERANCE = 0.25  # insan zamanlaması payı (sn)


def line_levels(audio, lines: list[RefLine], rate: int = 16000) -> list[float]:
    """Her satırın ses düzeyi (RMS, dBFS)."""
    import numpy as np

    levels = []
    for line in lines:
        clip = audio[int(line.start * rate): max(int(line.end * rate), int(line.start * rate) + 1)]
        rms = float(np.sqrt(np.mean(np.square(clip, dtype=np.float64)))) if clip.size else 0.0
        levels.append(20 * math.log10(rms) if rms > 1e-9 else -120.0)
    return levels


@dataclass
class Coverage:
    lines: int = 0
    missed: int = 0
    loud_lines: int = 0
    loud_missed: int = 0
    short_lines: int = 0  # başka konuşmayla örtüşmeyen, en çok 3 kelimelik satırlar ("Yeah.", "Okay.")
    short_missed: int = 0
    cues: int = 0
    extra: int = 0
    extra_seconds: float = 0.0
    starts: list[float] = field(default_factory=list)  # insan satır başı → en yakın altyazı başı (sn)
    missed_at: list[float] = field(default_factory=list)  # kaçan satırların başlangıcı (inceleme için)

    def merge(self, other: Coverage) -> None:
        for name in ("lines", "missed", "loud_lines", "loud_missed", "short_lines", "short_missed", "cues", "extra"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.extra_seconds += other.extra_seconds
        self.starts += other.starts

    def to_dict(self) -> dict:
        data = {
            "lines": self.lines,
            "missed": self.missed,
            "missed_rate": round(self.missed / self.lines, 4) if self.lines else 0.0,
            "loud_lines": self.loud_lines,
            "loud_missed": self.loud_missed,
            "loud_missed_rate": round(self.loud_missed / self.loud_lines, 4) if self.loud_lines else 0.0,
            "short_lines": self.short_lines,
            "short_missed": self.short_missed,
            "short_missed_rate": round(self.short_missed / self.short_lines, 4) if self.short_lines else 0.0,
            "cues": self.cues,
            "extra": self.extra,
            "extra_seconds": round(self.extra_seconds, 1),
        }
        if self.starts:
            ms = [abs(x) * 1000 for x in self.starts]
            data["start_median_ms"] = round(statistics.median(ms))
            data["start_within_300ms"] = round(sum(m <= 300 for m in ms) / len(ms), 3)
        if self.missed_at:
            data["missed_at"] = [round(t, 1) for t in self.missed_at]
        return data


def score_coverage(lines: list[RefLine], words: list[Word], cues: list[Cue],
                   levels: list[float] | None = None, lang: str | None = None) -> Coverage:
    """İnsan satırlarını tanınan kelimeler ve altyazılarla zaman ekseninde karşılaştırır.

    Yüksek sesli satırlar: ses düzeyi en yüksek dörtte bir. Kısa sözler (boşluklu dillerde): en çok
    SHORT_WORDS kelimelik ve başka bir insan satırıyla örtüşmeyen satırlar (örtüşende öteki konuşmacının
    kelimeleri "yakalandı" gibi görünür).
    """
    timed = [(n, ln) for n, ln in enumerate(lines) if ln.start is not None and ln.end is not None]
    cov = Coverage(lines=len(timed), cues=len(cues))
    if not timed:
        return cov
    loud_floor = None
    if levels and len(timed) >= 4:
        loud_floor = statistics.quantiles([levels[n] for n, _ in timed], n=4)[2]
    spans = sorted((ln.start, ln.end) for _, ln in timed)
    short_ok = not languages.is_no_space(lang)
    mids = sorted((w.start + w.end) / 2 for w in words)
    import bisect

    for n, line in timed:
        lo = bisect.bisect_left(mids, line.start - _TOLERANCE)
        hit = lo < len(mids) and mids[lo] <= line.end + _TOLERANCE
        loud = loud_floor is not None and levels[n] >= loud_floor
        short = (short_ok and len(line.text.split()) <= SHORT_WORDS
                 and sum(a < line.end and line.start < b for a, b in spans) == 1)
        cov.loud_lines += loud
        cov.short_lines += short
        if not hit:
            cov.missed += 1
            cov.loud_missed += loud
            cov.short_missed += short
            cov.missed_at.append(line.start)
    for cue in cues:
        if not any(a - _TOLERANCE < cue.end and cue.start < b + _TOLERANCE for a, b in spans):
            cov.extra += 1
            cov.extra_seconds += cue.duration
    cue_starts = sorted(c.start for c in cues)
    if cue_starts:
        for _, line in timed:
            k = bisect.bisect_left(cue_starts, line.start)
            near = [cue_starts[j] for j in (k - 1, k) if 0 <= j < len(cue_starts)]
            cov.starts.append(min((s - line.start for s in near), key=abs))
    return cov


def timed_lines(item: BenchItem) -> list[RefLine]:
    """Kapsam ölçümü için insan zamanlaması: kaynak referans, yoksa ilk zamanlı çeviri referansı."""
    candidates = ([item.reference] if item.reference else []) + list(item.translations.values())
    for path in candidates:
        if path and path.suffix.lower() in _SUB_FORMATS:
            lines = read_reference(path)
            if any(ln.start is not None for ln in lines):
                return lines
    return []


def _mecab():
    try:
        import fugashi

        return fugashi.Tagger()
    except Exception:  # fugashi ya da sözlük yok
        return None


@dataclass
class Breaks:
    boundaries: int = 0
    mid_word: int = 0
    examples: list[str] = field(default_factory=list)

    def merge(self, other: Breaks) -> None:
        self.boundaries += other.boundaries
        self.mid_word += other.mid_word
        self.examples += other.examples[: max(0, 12 - len(self.examples))]

    def to_dict(self) -> dict:
        return {
            "boundaries": self.boundaries,
            "mid_word": self.mid_word,
            "mid_word_rate": round(self.mid_word / self.boundaries, 4) if self.boundaries else 0.0,
            "examples": self.examples[:12],
        }


def score_breaks(cues: list[Cue], tagger, rules: SegmentRules, lang: str) -> Breaks:
    """Altyazı ve satır sınırlarından kaçının bir kelimenin ortasına düştüğü (Japonca, MeCab ile)."""
    from .segment import wrap_lines

    pieces: list[str] = []
    for cue in cues:
        text = wrap_lines(cue.text, rules.line_chars(True), rules.max_lines, True,
                          lang if rules.phrase_breaks else None)
        pieces += [p for p in text.split("\n") if p]
    result = Breaks()
    if len(pieces) < 2:
        return result
    full = "".join(pieces)
    offsets, pos = [], 0
    for piece in pieces[:-1]:
        pos += len(piece)
        offsets.append(pos)
    inside: set[int] = set()
    pos = 0
    for token in tagger(full):
        surface = token.surface
        start = full.find(surface, pos) if surface else -1
        if start < 0:
            continue
        end = start + len(surface)
        inside.update(range(start + 1, end))
        pos = end
    result.boundaries = len(offsets)
    for off in offsets:
        if off in inside:
            result.mid_word += 1
            result.examples.append(full[max(0, off - 4):off] + "|" + full[off:off + 4])
    return result


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).replace("I", "ı").replace("İ", "i")
    return text.lower()


def term_counts(text: str, terms: list[str]) -> dict[str, int]:
    """Her adın metinde kaç kez geçtiği (ekler serbest: Subaru'nun da Subaru sayılır)."""
    folded = _fold(text)
    counts = {}
    for term in terms:
        t = re.escape(_fold(term))
        counts[term] = len(re.findall(rf"(?<![\w]){t}", folded))
    return counts


def term_recall(hypothesis: str, reference: str, terms: list[str]) -> tuple[int, int]:
    """(çıktıda doğru geçen, referansta geçen) ad sayısı."""
    ref, hyp = term_counts(reference, terms), term_counts(hypothesis, terms)
    return sum(min(hyp[t], ref[t]) for t in terms), sum(ref.values())


def punctuation_density(words: list[Word]) -> float:
    """100 karakter başına noktalama (Japonca transkriptte cümle ve satır bölmeyi etkiler)."""
    text = "".join(w.text for w in words)
    chars = sum(not ch.isspace() for ch in text)
    marks = sum(ch in "。、！？!?…,.，" for ch in text)
    return round(100 * marks / chars, 2) if chars else 0.0


# --- Çalıştırma --------------------------------------------------------------------------


def base_settings(user: config.Settings) -> config.Settings:
    """Ölçümler karşılaştırılabilir olsun diye varsayılan ayarlar; yalnızca yollar ve cihaz kullanıcıdan."""
    settings = config.Settings()
    settings.models_dir = user.models_dir
    settings.ffmpeg_path = user.ffmpeg_path
    settings.device = user.device
    return settings


def translation_model_name(settings: config.Settings) -> str:
    if settings.engine == "nllb":
        return settings.nllb_model
    if settings.engine == "deepl":
        return f"deepl ({settings.deepl_model})"
    if settings.engine == "llm":
        return settings.llm_model.removesuffix(".gguf")
    return settings.engine


def default_label(settings: config.Settings, translate: bool = True) -> str:
    from .transcribe import use_batching

    batched = use_batching(settings.whisper_model, settings.whisper_batched)
    mode = "toplu" if batched else "sıralı"
    if batched and settings.whisper_chunk_length != 30:
        mode += f" ({settings.whisper_chunk_length} sn parça)"
    if batched and not settings.repair_gaps:
        mode += " · onarımsız"
    if settings.snap_to_speech:
        mode += " + VAD hizalama"
    if not settings.level_quiet_speech:
        mode += " · düzey yükseltmesiz"
    if not settings.phrase_breaks:
        mode += " · ifade sınırsız"
    if not settings.repair_loud:
        mode += " · yüksek ses onarımsız"
    parts = [settings.whisper_model, mode]
    if translate:
        parts.append(translation_model_name(settings))
    return " · ".join(parts)


def _require_packages() -> None:
    try:
        import jiwer  # noqa: F401
        import sacrebleu  # noqa: F401
    except ImportError as exc:
        raise BenchError(MISSING_DEPS) from exc


def _cues_from_reference(lines: list[RefLine]) -> list[Cue]:
    cues = []
    for n, line in enumerate(lines):
        start = line.start if line.start is not None else n * 5.0
        end = line.end if line.end is not None else start + 4.0
        cues.append(Cue(start, end, line.text))
    return cues


def run_bench(
    items: list[BenchItem],
    settings: config.Settings,
    *,
    targets: list[str] | None = None,
    translate: bool = True,
    use_cache: bool = False,
    label: str = "",
    progress: StageProgress = _noop,
) -> dict:
    """Setteki öğeleri işler ve ölçütleri döndürür (JSON olarak kaydedilebilir)."""
    _require_packages()
    for item in items:
        if not item.media.is_file():
            raise BenchError(f"{item.id}: medya dosyası bulunamadı: {item.media}\n{PREPARE_HINT}")
    rules = SegmentRules.from_settings(settings)
    entries = {it.id: {"id": it.id, "language": it.language, "source": it.source} for it in items}
    projects: dict[str, Project] = {}
    asr_by_lang: dict[str, AsrScore] = {}
    cov_by_lang: dict[str, Coverage] = {}
    breaks_by_lang: dict[str, Breaks] = {}
    time_by_lang: dict[str, list[float]] = {}  # dil → [ses süresi, işlem süresi]
    tagger = _mecab() if any(it.language == "ja" for it in items) else None

    # 1) Konuşma tanıma: model bir kez yüklenir.
    from .transcribe import Transcriber, transcribe

    progress("bench", -1.0, f"Whisper modeli yükleniyor ({settings.whisper_model})…")
    started = time.perf_counter()
    transcriber = Transcriber(
        settings.whisper_model, settings.device, settings.resolved_models_dir(),
        batched=settings.whisper_batched, batch_size=settings.whisper_batch_size,
        snap=settings.snap_to_speech, level=settings.level_quiet_speech,
        chunk_length=settings.whisper_chunk_length, repair=settings.repair_gaps,
        loud=settings.repair_loud,
    )
    load_seconds = time.perf_counter() - started
    device, batched = transcriber.device, transcriber.batched
    for n, item in enumerate(items):
        def report(fraction: float, message: str, n=n, item=item) -> None:
            progress("bench", (n + max(0.0, fraction)) / len(items), f"{item.id}: {message}")

        started = time.perf_counter()
        result = transcribe(item.media, language=item.language, hotwords=settings.hotwords,
                            use_cache=use_cache, transcriber=transcriber, progress=report)
        seconds = time.perf_counter() - started
        projects[item.id] = Project(
            media_path=str(item.media), language=item.language, duration=result.duration,
            whisper_model=result.model, cues=segment_words(result.words, result.language, rules),
        )
        entry = entries[item.id]
        entry.update(duration=round(result.duration, 2), asr_seconds=round(seconds, 2),
                     cues=len(projects[item.id].cues))
        totals = time_by_lang.setdefault(item.language, [0.0, 0.0])
        totals[0] += result.duration
        totals[1] += seconds
        if item.reference:
            score = score_asr(read_reference(item.reference), result.words, item.language)
            entry["asr"] = score.to_dict()
            asr_by_lang.setdefault(item.language, AsrScore()).merge(score)
        _score_lines(item, result.words, projects[item.id].cues, entry, cov_by_lang)
        if languages.is_no_space(item.language):
            entry["punctuation"] = punctuation_density(result.words)
        if tagger is not None and item.language == "ja":
            breaks = score_breaks(projects[item.id].cues, tagger, rules, item.language)
            entry["breaks"] = breaks.to_dict()
            breaks_by_lang.setdefault(item.language, Breaks()).merge(breaks)
    del transcriber
    gc.collect()  # GPU belleği çeviri motoruna kalsın

    # 2) Çeviri: hem tanınan metin hem doğru transkript çevrilir.
    mt_docs: dict[str, list[tuple[str, str, str | None]]] = {}
    mt_seconds: dict[str, float] = {}
    mt_terms: dict[str, list[int]] = {}
    glossary_terms = 0
    model_id = ""
    jobs = [
        (item, tgt, path)
        for item in items
        for tgt, path in item.translations.items()
        if (targets is None or tgt in targets) and not languages.same_language(tgt, item.language)
    ]
    if translate and jobs:
        from .translate import make_translator

        progress("bench", -1.0, "Çeviri motoru hazırlanıyor…")
        started = time.perf_counter()
        translator = make_translator(settings, cached=use_cache)
        mt_load_seconds = time.perf_counter() - started
        model_id = translator.model_id
        configure = getattr(translator, "configure", None)
        if configure is not None:  # ortak sözlük (DeepL ve yerel dil modeli uygular)
            from .glossary import load_shared

            shared = load_shared()
            glossary_terms = sum(len(e) for e in shared.values())
            configure(glossary=shared)
        try:
            _translate_jobs(jobs, projects, translator, entries, mt_docs, mt_seconds, progress, mt_terms,
                            settings.phrase_breaks)
        finally:
            close = getattr(translator, "close", None)
            if close is not None:
                close()  # yerel dil modeli sunucusu
        progress("bench", 1.0, "Ölçüm tamamlandı")

    summary: dict = {"asr": {}, "mt": {}}
    for lang, (audio, seconds) in sorted(time_by_lang.items()):
        data = asr_by_lang[lang].to_dict() if lang in asr_by_lang else {}
        data.update(duration=round(audio, 1), seconds=round(seconds, 1),
                    speed=round(audio / seconds, 1) if seconds else 0.0)
        if lang in cov_by_lang:
            data["coverage"] = cov_by_lang[lang].to_dict()
        if lang in breaks_by_lang:
            data["breaks"] = breaks_by_lang[lang].to_dict()
        summary["asr"][lang] = data
    for pair, docs in sorted(mt_docs.items()):
        hyps, refs, oracle = zip(*docs)
        data = {"chrf": round(chrf(list(hyps), list(refs)), 2), "seconds": round(mt_seconds[pair], 1)}
        if all(o is not None for o in oracle):
            data["chrf_ref"] = round(chrf(list(oracle), list(refs)), 2)
        if mt_terms.get(pair, [0, 0])[1]:
            hit, total = mt_terms[pair]
            data["terms"] = round(hit / total, 4)
            data["terms_count"] = total
        summary["mt"][pair] = data

    translated = bool(mt_docs)
    result = {
        "label": label or default_label(settings, translated),
        "time": datetime.now().isoformat(timespec="seconds"),
        "version": __version__,
        "config": {
            "whisper_model": settings.whisper_model,
            "batched": bool(batched and device == "cuda"),
            "batch_size": settings.whisper_batch_size,
            "chunk_length": settings.whisper_chunk_length,
            "repair_gaps": settings.repair_gaps,
            "repair_loud": settings.repair_loud,
            "snap_to_speech": settings.snap_to_speech,
            "level_quiet_speech": settings.level_quiet_speech,
            "phrase_breaks": settings.phrase_breaks,
            "device": device,
            "engine": settings.engine if translated else "",
            "translation_model": model_id,
            "hotwords": settings.hotwords,
            "glossary_terms": glossary_terms,
            "cache": use_cache,  # önbellekten gelen transkriptin hızı anlamsızdır
        },
        "load_seconds": round(load_seconds, 1),
        "items": [entries[it.id] for it in items],
        "summary": summary,
    }
    if translated:
        result["mt_load_seconds"] = round(mt_load_seconds, 1)
    return result


def _translate_jobs(jobs, projects, translator, entries, mt_docs, mt_seconds, progress, mt_terms=None,
                    phrase_aware: bool = True) -> None:
    """Her öğeyi hem tanınan metinden hem doğru transkriptten çevirir ve chrF'i kaydeder."""
    from .translate import translate_project

    for n, (item, tgt, path) in enumerate(jobs):
        pair = f"{item.language}-{tgt}"
        progress("bench", n / len(jobs), f"{item.id}: {languages.name_of(tgt)} çevirisi")
        reference = join_text([line.text for line in read_reference(path)], tgt)
        project = projects[item.id]
        started = time.perf_counter()
        translate_project(project, tgt, translator, force=True, phrase_aware=phrase_aware)
        mt_seconds[pair] = mt_seconds.get(pair, 0.0) + time.perf_counter() - started
        hypothesis = join_text(project.translations[tgt].texts, tgt)
        from_reference = None
        if item.reference:
            ref_project = Project(language=item.language,
                                  cues=_cues_from_reference(read_reference(item.reference)))
            translate_project(ref_project, tgt, translator, force=True, phrase_aware=phrase_aware)
            from_reference = join_text(ref_project.translations[tgt].texts, tgt)
        mt_docs.setdefault(pair, []).append((hypothesis, reference, from_reference))
        scores = {"chrf": round(chrf([hypothesis], [reference]), 2)}
        if from_reference is not None:
            scores["chrf_ref"] = round(chrf([from_reference], [reference]), 2)
        if item.terms:
            hit, total = term_recall(hypothesis, reference, item.terms)
            if total:
                scores["terms"] = f"{hit}/{total}"
                if mt_terms is not None:
                    acc = mt_terms.setdefault(pair, [0, 0])
                    acc[0] += hit
                    acc[1] += total
        entries[item.id].setdefault("mt", {})[tgt] = scores


def _score_lines(item: BenchItem, words: list[Word], cues: list[Cue], entry: dict,
                 cov_by_lang: dict[str, Coverage]) -> None:
    lines = timed_lines(item)
    if not lines:
        return
    levels = None
    try:
        from .transcribe import decode_audio

        levels = line_levels(decode_audio(item.media),
                             [ln for ln in lines if ln.start is not None])
        it = iter(levels)
        levels = [next(it) if ln.start is not None else -120.0 for ln in lines]
    except Exception as exc:  # ses çözülemezse düzey kırılımı olmadan
        log.warning("%s: ses düzeyi ölçülemedi: %s", item.id, exc)
    cov = score_coverage(lines, words, cues, levels, item.language)
    entry["coverage"] = cov.to_dict()
    cov_by_lang.setdefault(item.language, Coverage()).merge(cov)


# --- Sonuçlar ----------------------------------------------------------------------------


def save_result(result: dict, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^0-9A-Za-z.]+", "-", result["label"]).strip("-")[:60] or "olcum"
    stamp = datetime.fromisoformat(result["time"]).strftime("%Y%m%d-%H%M%S")
    path = folder / f"{stamp}_{slug}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def load_results(folder: Path) -> list[dict]:
    results = []
    for path in sorted(folder.glob("*.json")):
        try:
            results.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            log.warning("Okunamayan sonuç dosyası atlandı: %s", path)
    return results


def _num(value: float, digits: int = 1) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


def _pair_name(pair: str) -> str:
    src, tgt = pair.split("-", 1)
    return f"{languages.name_of(src)} → {languages.name_of(tgt)}"


def format_result(result: dict) -> str:
    cfg = result["config"]
    audio = sum(v.get("duration", 0.0) for v in result["summary"]["asr"].values())
    lines = [
        f"Ölçüm: {result['label']}",
        f"{len(result['items'])} öğe · {_num(audio / 60)} dk ses · {cfg['device']} · "
        f"model yükleme {_num(result['load_seconds'])} sn",
        "",
        f"{'Konuşma tanıma':<22}{'WER':>8}{'CER':>8}{'Başlangıç':>18}{'Bitiş':>18}{'Hız':>7}",
        f"{'':<38}{'(ortanca / ort.)':>18}{'(ortanca / ort.)':>18}",
    ]

    def timing(s: dict, key: str) -> str:
        if f"{key}_median_ms" not in s:
            return "–"
        return f"{s[f'{key}_median_ms']} / {s[f'{key}_bias_ms']:+d} ms"

    for lang, s in result["summary"]["asr"].items():
        wer = f"%{_num(s['wer'] * 100)}" if "wer" in s else "–"
        cer = f"%{_num(s['cer'] * 100)}" if "cer" in s else "–"
        speed = "–" if cfg.get("cache") else _num(s["speed"], 0) + "×"
        lines.append(f"  {languages.name_of(lang):<20}{wer:>8}{cer:>8}{timing(s, 'onset'):>18}"
                     f"{timing(s, 'end'):>18}{speed:>7}")
    if cfg.get("cache"):
        lines.append("  (önbellek kullanıldı: konuşma tanıma hızı ölçülmedi; önbellekteki çeviriler süreyi kısaltır)")
    cov_rows = [(lang, s["coverage"]) for lang, s in result["summary"]["asr"].items() if "coverage" in s]
    if cov_rows:
        lines += ["", f"{'Kapsam':<22}{'Kaçan':>14}{'Yüksek sesli':>16}{'Kısa söz':>16}{'Fazla':>12}"
                      f"{'Sınır (ort.)':>14}"]
        for lang, c in cov_rows:
            missed = f"%{_num(c['missed_rate'] * 100)} ({c['missed']}/{c['lines']})"
            loud = f"%{_num(c['loud_missed_rate'] * 100)} ({c['loud_missed']}/{c['loud_lines']})"
            short = (f"%{_num(c.get('short_missed_rate', 0) * 100)} ({c.get('short_missed', 0)}/{c['short_lines']})"
                     if c.get("short_lines") else "–")
            extra = f"{c['extra']}/{c['cues']}"
            edge = f"{c['start_median_ms']} ms" if "start_median_ms" in c else "–"
            lines.append(f"  {languages.name_of(lang):<20}{missed:>14}{loud:>16}{short:>16}{extra:>12}{edge:>14}")
    for lang, s in result["summary"]["asr"].items():
        if "breaks" in s:
            b = s["breaks"]
            lines.append(f"  {languages.name_of(lang)}: kelime ortasından bölme %{_num(b['mid_word_rate'] * 100)} "
                         f"({b['mid_word']}/{b['boundaries']} sınır)")
    if result["summary"]["mt"]:
        lines += ["", f"{'Çeviri (chrF)':<26}{'Uçtan uca':>11}{'Doğru metinden':>16}{'Süre':>10}"]
        for pair, s in result["summary"]["mt"].items():
            ref = _num(s["chrf_ref"]) if "chrf_ref" in s else "–"
            terms = f"   adlar %{_num(s['terms'] * 100, 0)} ({s['terms_count']})" if "terms" in s else ""
            lines.append(f"  {_pair_name(pair):<24}{_num(s['chrf']):>11}{ref:>16}{_num(s['seconds']) + ' sn':>10}{terms}")
    return "\n".join(lines)


def format_report(results: list[dict]) -> str:
    """Kaydedilmiş ölçümleri yan yana gösterir (en eski üstte)."""
    if not results:
        return "Kaydedilmiş ölçüm yok. Önce 'otoaltyazi bench' çalıştırın."
    langs = sorted({lang for r in results for lang in r["summary"]["asr"]})
    pairs = sorted({pair for r in results for pair in r["summary"]["mt"]})
    head = [f"{'Tarih':<17}", f"{'Etiket':<48}"]
    head += [f"{lang + ' WER':>9}" for lang in langs]
    head += [f"{pair.replace('-', '→') + ' chrF':>13}" for pair in pairs]
    head += [f"{pair.replace('-', '→') + ' ref':>12}" for pair in pairs]
    cov_langs = sorted({lang for r in results for lang, s in r["summary"]["asr"].items() if "coverage" in s})
    head += [f"{lang + ' kaçan':>10}" for lang in cov_langs]
    head += [f"{'Hız':>6}"]
    lines = ["".join(head)]
    for r in results:
        asr, mt = r["summary"]["asr"], r["summary"]["mt"]
        audio = sum(v.get("duration", 0.0) for v in asr.values())
        seconds = sum(v.get("seconds", 0.0) for v in asr.values())
        row = [f"{r['time'][:16].replace('T', ' '):<17}", f"{r['label'][:47]:<48}"]
        row += [f"{'%' + _num(asr[lang]['wer'] * 100) if 'wer' in asr.get(lang, {}) else '–':>9}"
                for lang in langs]
        row += [f"{_num(mt[p]['chrf']) if p in mt else '–':>13}" for p in pairs]
        row += [f"{_num(mt[p]['chrf_ref']) if 'chrf_ref' in mt.get(p, {}) else '–':>12}" for p in pairs]
        row += [f"{'%' + _num(asr[lang]['coverage']['missed_rate'] * 100) if 'coverage' in asr.get(lang, {}) else '–':>10}"
                for lang in cov_langs]
        cached = r["config"].get("cache") or (seconds and audio / seconds > 1000)  # eski kayıtlarda bayrak yok
        row += [f"{_num(audio / seconds, 0) + '×' if seconds and not cached else '–':>6}"]
        lines.append("".join(row))
    return "\n".join(lines)
