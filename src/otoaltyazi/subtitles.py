"""Altyazı dosyası yazma: SRT, VTT ve videoya yakmak için stilli ASS."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import pysubs2

from . import languages
from .models import Cue
from .segment import SegmentRules, join_words, wrap_lines

Entry = tuple[float, float, str]  # (başlangıç, bitiş, tek satırlık metin)

# Konuşmacı ayrımı yapılmışsa altyazıda nasıl gösterileceği (yalnızca konuşmacı değişen satırlarda).
SPEAKER_STYLES = {
    "none": "Gösterme",
    "dash": "Konuşmacı değişince tire (- …)",
    "name": "Konuşmacı değişince adı (Ayşe: …)",
}


def speaker_prefixes(cues: list[Cue], style: str, name_of: Callable[[int], str]) -> list[str] | None:
    """Her satırın başına eklenecek konuşmacı işareti; ayrım yoksa ya da stil "none" ise None."""
    if style not in ("dash", "name") or all(c.speaker is None for c in cues):
        return None
    prefixes, prev = [], None
    for cue in cues:
        mark = ""
        if cue.speaker is not None and prev is not None and cue.speaker != prev:
            mark = "- " if style == "dash" else f"{name_of(cue.speaker)}: "
        elif cue.speaker is not None and prev is None and style == "name":
            mark = f"{name_of(cue.speaker)}: "  # ilk konuşanın adı da görünsün
        prefixes.append(mark)
        if cue.speaker is not None:
            prev = cue.speaker
    return prefixes


def build_entries(cues: list[Cue], texts: list[str] | None = None, prefixes: list[str] | None = None) -> list[Entry]:
    """Satırları dışa aktarım kayıtlarına çevirir.

    Çeviri dağıtımında boş kalan bir satır atlanır; konuşma kesintisizse süresi bir önceki
    kayda eklenir, böylece ekranda boşluk oluşmaz. prefixes: konuşmacı işaretleri (speaker_prefixes).
    """
    entries: list[list] = []
    for i, cue in enumerate(cues):
        text = (texts[i] if texts is not None and i < len(texts) else cue.text).strip()
        if not text:
            if entries and cue.start - entries[-1][1] < 1.0:
                entries[-1][1] = max(entries[-1][1], cue.end)
            continue
        if prefixes and i < len(prefixes):
            text = prefixes[i] + text
        entries.append([cue.start, cue.end, text])
    return [(float(s), float(e), t) for s, e, t in entries]


# --- Kelime vurgusu ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WordMark:
    """Yakılmış altyazıda vurgulanacak kelime: start anından sonraki kelimeye kadar text[a:b] vurgulu."""

    start: float
    a: int
    b: int
    exact: bool = True  # gerçek kelime zamanı mı (değilse tahmin)


def _exact_marks(cue: Cue, text: str) -> list[WordMark] | None:
    """Kelime zamanları metne uyuyorsa onlardan; uymuyorsa (metin düzenlenmiş) None."""
    if not cue.words or text != cue.text.strip() or join_words(cue.words) != text:
        return None
    marks, pos = [], 0
    for w in cue.words:
        token = w.text.strip()
        if not token:
            continue
        k = text.find(token, pos)
        if k < 0:
            return None
        marks.append(WordMark(float(w.start), k, k + len(token)))
        pos = k + len(token)
    return marks


def _tokens(text: str, lang: str | None) -> list[tuple[int, int]]:
    """Vurgu birimleri: boşluklu dillerde kelimeler, boşluksuzlarda ifadeler (BudouX) ya da 2'şer karakter."""
    if not languages.is_no_space(lang):
        return [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    from . import phrases

    spans, pos = [], 0
    pieces = phrases.split_phrases(text, lang) if phrases.available(lang) else [
        text[i:i + 2] for i in range(0, len(text), 2)]
    for piece in pieces:
        a, b = pos, pos + len(piece)
        pos = b
        while a < b and text[a].isspace():
            a += 1
        while b > a and text[b - 1].isspace():
            b -= 1
        if a < b:
            spans.append((a, b))
    return spans


def estimated_marks(text: str, start: float, end: float, lang: str | None) -> list[WordMark]:
    """Kelime zamanı yokken (çeviri, düzenlenmiş satır): konuşma süresi kelime uzunluklarına göre bölünür."""
    spans = _tokens(text, lang)
    if not spans or end <= start:
        return []
    weights = [b - a + 1 for a, b in spans]  # +1: kelimeler arası kısa duraklama
    total, acc, marks = float(sum(weights)), 0.0, []
    for (a, b), w in zip(spans, weights):
        marks.append(WordMark(start + (end - start) * acc / total, a, b, exact=False))
        acc += w
    return marks


def cue_marks(cue: Cue, text: str, lang: str | None, translated: bool) -> list[WordMark]:
    """Satırın kelime vurguları: kaynak dilde gerçek zamanlar, çeviride ve düzenlenmiş satırda tahmin."""
    if not translated:
        exact = _exact_marks(cue, text)
        if exact is not None:
            return exact
    words = [w for w in cue.words if w.text.strip()]
    start, end = (words[0].start, words[-1].end) if words else (cue.start, cue.end)
    start, end = max(cue.start, start), min(cue.end, end)
    if end - start < 0.2:
        start, end = cue.start, cue.end
    return estimated_marks(text, start, end, lang)


def build_marked_entries(cues: list[Cue], texts: list[str] | None = None, prefixes: list[str] | None = None,
                         lang: str | None = None) -> tuple[list[Entry], list[list[WordMark]]]:
    """build_entries ile aynı kayıtlar ve her kaydın kelime vurguları (konuşmacı işareti vurgulanmaz)."""
    entries: list[list] = []
    marks: list[list[WordMark]] = []
    for i, cue in enumerate(cues):
        text = (texts[i] if texts is not None and i < len(texts) else cue.text).strip()
        if not text:
            if entries and cue.start - entries[-1][1] < 1.0:
                entries[-1][1] = max(entries[-1][1], cue.end)
            continue
        own = cue_marks(cue, text, lang, translated=texts is not None)
        prefix = prefixes[i] if prefixes and i < len(prefixes) else ""
        if prefix:
            own = [WordMark(m.start, m.a + len(prefix), m.b + len(prefix), m.exact) for m in own]
        entries.append([cue.start, cue.end, prefix + text])
        marks.append(own)
    return [(float(s), float(e), t) for s, e, t in entries], marks


def _ms(seconds: float) -> int:
    return int(round(seconds * 1000))


def _ssafile(entries: list[Entry], lang: str | None, rules: SegmentRules) -> pysubs2.SSAFile:
    no_space = languages.is_no_space(lang)
    max_chars = rules.line_chars(no_space)
    subs = pysubs2.SSAFile()
    for start, end, text in entries:
        event = pysubs2.SSAEvent(start=_ms(start), end=_ms(end))
        wrapped = wrap_lines(text, max_chars, rules.max_lines, no_space, lang if rules.phrase_breaks else None)
        event.text = _literal(wrapped).replace("\n", "\\N")
        subs.append(event)
    return subs


def _clock(ms: int, comma: bool) -> str:
    h, rest = divmod(max(0, ms), 3_600_000)
    m, rest = divmod(rest, 60_000)
    s, ms = divmod(rest, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{',' if comma else '.'}{ms:03d}"


def _save_text(path: str | Path, rows: list[tuple[float, float, str, str]], fmt: str) -> Path:
    """.srt / .vtt yazar; satır: (başlangıç, bitiş, italik üst metin ya da "", metin), metinler kırılmış.

    pysubs2 ile yazılmaz: o, metindeki {…} ve \\N, \\h dizilerini ASS komutu sayıp siliyordu. Süslü
    parantez normal paranteze döner: bazı oynatıcılar (ve videoya gömerken ffmpeg) {…} yazısını gizler.
    """
    vtt = fmt == "vtt"
    out = ["WEBVTT\n\n"] if vtt else []

    def clean(text: str) -> str:  # VTT'de &, < ve > kaçırılır; SRT'de düz yazılır
        text = text.replace("{", "(").replace("}", ")")
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") if vtt else text

    for n, (start, end, top, text) in enumerate(rows, 1):
        body = (f"<i>{clean(top)}</i>\n" if top else "") + clean(text)
        out.append(f"{n}\n{_clock(_ms(start), not vtt)} --> {_clock(_ms(end), not vtt)}\n{body}\n\n")
    path = Path(path)
    # BOM'lu UTF-8: Windows oynatıcılarının Türkçe karakterleri doğru tanıması için.
    path.write_text("".join(out), encoding="utf-8" if vtt else "utf-8-sig")
    return path


def write_srt(path: str | Path, entries: list[Entry], lang: str | None, rules: SegmentRules) -> Path:
    return _save_text(path, [(a, b, "", _wrap(text, lang, rules)) for a, b, text in entries], "srt")


def write_vtt(path: str | Path, entries: list[Entry], lang: str | None, rules: SegmentRules) -> Path:
    return _save_text(path, [(a, b, "", _wrap(text, lang, rules)) for a, b, text in entries], "vtt")


BURN_POSITIONS = ("bottom", "raised", "top")
RAISED_MARGIN = 0.22  # dikey videolarda alttaki açıklama ve düğmelerin kapladığı pay


@dataclass
class BurnStyle:
    font_scale: float = 1.0
    position: str = "bottom"  # bottom | raised (dikey videolarda düğmelerin üstü) | top
    color: str = "white"  # white | yellow
    box: bool = False  # yarı saydam kutu arka planı
    highlight: bool = False  # konuşulan kelimeyi başka renkle göster (kelime vurgusu)

    @classmethod
    def from_settings(cls, settings) -> BurnStyle:
        return cls(
            font_scale=min(max(float(settings.burn_font_scale), 0.5), 2.0),
            position=settings.burn_position if settings.burn_position in BURN_POSITIONS else "bottom",
            color=settings.burn_color if settings.burn_color in ("white", "yellow") else "white",
            box=bool(settings.burn_box),
            highlight=bool(getattr(settings, "burn_highlight", False)),
        )


def write_burn_ass(
    path: str | Path,
    entries: list[Entry],
    lang: str | None,
    rules: SegmentRules,
    width: int,
    height: int,
    style: BurnStyle | None = None,
    marks: list[list[WordMark]] | None = None,
) -> Path:
    """Video çözünürlüğüne göre ölçeklenmiş, dile uygun fontlu ASS dosyası yazar.

    style.highlight açıksa ve marks (kayıtlarla hizalı) verilmişse her kayıt, kelime başlarında bölünen
    olaylarla yazılır: her olayda o an konuşulan kelime vurgu renginde görünür.
    """
    style = style or BurnStyle()
    width = width or 1920
    height = height or 1080
    subs = _ssafile(entries, lang, rules)
    _ass_info(subs, width, height)
    subs.styles["Default"] = _ass_style(lang, rules, width, height, style)

    if style.highlight and marks is not None:
        color = HIGHLIGHT_ON_YELLOW if style.color == "yellow" else HIGHLIGHT_ON_WHITE
        subs.events = [ev for (start, end, text), event, own in zip(entries, list(subs), marks)
                       for ev in _highlight_events(event, text, own, start, end, color)]
    path = Path(path)
    subs.save(str(path), format_="ass", encoding="utf-8")
    return path


def _font_size(lang: str | None, rules: SegmentRules, width: int, height: int, scale: float) -> float:
    """Yazı boyu: yüksekliğin ~%5,5'i; dikey videolarda satırın genişliğe sığması için sınırlanır."""
    lang_info = languages.get_or_fallback(lang or "en")
    max_chars = rules.line_chars(lang_info.no_space)
    char_width_ratio = 1.0 if lang_info.no_space else 0.55
    size = min(height * 0.055, width * 0.9 / (max_chars * char_width_ratio)) * scale
    return max(12.0, round(size))


def _ass_info(subs: pysubs2.SSAFile, width: int, height: int) -> None:
    subs.info["PlayResX"] = str(width)
    subs.info["PlayResY"] = str(height)
    subs.info["ScaledBorderAndShadow"] = "yes"
    subs.info["WrapStyle"] = "0"


def _ass_style(lang: str | None, rules: SegmentRules, width: int, height: int, style: BurnStyle,
               scale: float = 1.0, color: pysubs2.Color | None = None) -> pysubs2.SSAStyle:
    """Dilin fontu, video boyutuna göre yazı boyu, konum, renk ve kenar/kutu ayarlı ASS stili."""
    size = _font_size(lang, rules, width, height, style.font_scale * scale)
    ssa = pysubs2.SSAStyle()
    ssa.fontname = languages.get_or_fallback(lang or "en").font
    ssa.fontsize = size
    if color is None:
        color = pysubs2.Color(255, 255, 255) if style.color == "white" else pysubs2.Color(255, 230, 40)
    ssa.primarycolor = color
    ssa.outlinecolor = pysubs2.Color(0, 0, 0)
    ssa.backcolor = pysubs2.Color(0, 0, 0, 110)
    ssa.bold = False
    if style.box:
        ssa.borderstyle = 3  # opak kutu
        ssa.outline = max(2.0, round(size * 0.18))
        ssa.shadow = 0
        ssa.outlinecolor = pysubs2.Color(0, 0, 0, 90)
    else:
        ssa.borderstyle = 1
        ssa.outline = max(1.5, round(size * 0.06, 1))
        ssa.shadow = max(0.5, round(size * 0.025, 1))
    ssa.alignment = pysubs2.Alignment.TOP_CENTER if style.position == "top" else pysubs2.Alignment.BOTTOM_CENTER
    ssa.marginv = int(height * (RAISED_MARGIN if style.position == "raised" else 0.06))
    ssa.marginl = ssa.marginr = int(width * 0.05)
    return ssa


# --- Çift dilli altyazı -------------------------------------------------------------------------

BiEntry = tuple[float, float, str, str]  # (başlangıç, bitiş, çeviri, orijinal)
ORIGINAL_SCALE = 0.8  # çift dilli ASS'te orijinalin yazı boyu (çeviriye göre)
ORIGINAL_COLOR = pysubs2.Color(200, 222, 255)  # açık mavi: çeviriden ayrılsın


def build_bilingual_entries(cues: list[Cue], texts: list[str], prefixes: list[str] | None = None) -> list[BiEntry]:
    """Çeviri ile orijinal yan yana. Çevirisi boş kalan satırın orijinali öncekine eklenir (build_entries gibi)."""
    entries: list[list] = []
    for i, cue in enumerate(cues):
        text = (texts[i] if i < len(texts) else "").strip()
        original = cue.text.strip()
        if not text:
            if entries and cue.start - entries[-1][1] < 1.0:
                entries[-1][1] = max(entries[-1][1], cue.end)
                if original:
                    entries[-1][3] = f"{entries[-1][3]} {original}".strip()
            continue
        if prefixes and i < len(prefixes):
            text = prefixes[i] + text
        entries.append([cue.start, cue.end, text, original])
    return [(float(a), float(b), t, o) for a, b, t, o in entries]


def _literal(text: str) -> str:
    """ASS'te komut sayılacak yazılar düz metin kalsın: {…} ayraca döner, \\N, \\n ve \\h görünmez
    bir karakterle (U+2060) bölünür."""
    return re.sub(r"\\(?=[Nnh])", "\\\\\u2060", text).replace("{", "(").replace("}", ")")


def write_bilingual_text(path: str | Path, entries: list[BiEntry], target: str | None, source: str | None,
                         rules: SegmentRules, fmt: str) -> Path:
    """Çift dilli .srt / .vtt: üstte italik orijinal, altta çeviri; her dil kendi kurallarıyla kırılır."""
    return _save_text(path, [(start, end, _wrap(original, source, rules), _wrap(text, target, rules))
                             for start, end, text, original in entries], fmt)


def _wrap(text: str, lang: str | None, rules: SegmentRules) -> str:
    no_space = languages.is_no_space(lang)
    return wrap_lines(text, rules.line_chars(no_space), rules.max_lines, no_space,
                      lang if rules.phrase_breaks else None)


def write_bilingual_ass(path: str | Path, entries: list[BiEntry], target: str | None, source: str | None,
                        rules: SegmentRules, width: int, height: int, style: BurnStyle | None = None) -> Path:
    """Çift dilli ASS (ayrı dosya ya da yakma için): çeviri her zamanki yerinde, orijinal onun hemen
    üstünde (üst konumda altında), daha küçük ve açık mavi.

    İki olayın arası her kayıtta çevirinin satır sayısına göre ayarlanır; oynatıcının çakışma
    düzenine bırakılmaz, böylece sıra hep aynı kalır.
    """
    style = style or BurnStyle()
    width = width or 1920
    height = height or 1080
    subs = pysubs2.SSAFile()
    _ass_info(subs, width, height)
    main = _ass_style(target, rules, width, height, style)
    orig = _ass_style(source, rules, width, height, style, ORIGINAL_SCALE, ORIGINAL_COLOR)
    subs.styles["Default"] = main
    subs.styles["Orijinal"] = orig
    top = style.position == "top"

    def block(lines: int, ssa: pysubs2.SSAStyle) -> int:
        pad = ssa.outline * 2 if ssa.borderstyle == 3 else ssa.outline
        return int(round(lines * ssa.fontsize * 1.2 + pad + ssa.fontsize * 0.2))

    for start, end, text, original in entries:
        bottom_text = _wrap(text, target, rules)
        top_text = _wrap(original, source, rules)
        translated = pysubs2.SSAEvent(start=_ms(start), end=_ms(end), style="Default")
        translated.text = _literal(bottom_text).replace("\n", "\\N")
        subs.append(translated)
        if not top_text:
            continue
        source_event = pysubs2.SSAEvent(start=_ms(start), end=_ms(end), style="Orijinal")
        source_event.text = _literal(top_text).replace("\n", "\\N")
        if top:  # üstte: orijinal kenarda, çeviri onun altında
            source_event.marginv = main.marginv
            translated.marginv = main.marginv + block(top_text.count("\n") + 1, orig)
        else:  # altta: çeviri kenarda, orijinal onun üstünde
            source_event.marginv = main.marginv + block(bottom_text.count("\n") + 1, main)
        subs.append(source_event)
    path = Path(path)
    subs.save(str(path), format_="ass", encoding="utf-8")
    return path


HIGHLIGHT_ON_WHITE = "&H28E6FF&"  # sarı (ASS renkleri BBGGRR)
HIGHLIGHT_ON_YELLOW = "&HFFFFFF&"  # sarı yazıda beyaz


def _highlight_events(event: pysubs2.SSAEvent, text: str, marks: list[WordMark], start: float, end: float,
                      color: str) -> list[pysubs2.SSAEvent]:
    """Kaydı kelime başlarında bölünen olaylara çevirir; her olayda o kelime vurgu renginde.

    Satır kırma yalnızca boşlukları değiştirir; işaretler boşluk dışı karakterlerin sırasıyla kırılmış
    metne taşınır, böylece olayların hepsi aynı biçimde kırılır ve yazı yerinde kalır.
    """
    wrapped = event.text  # kırılmış ({…} kaçırılmış, satır sonu \\N) metin
    plain = wrapped.replace("\\N", "\n")
    where = [k for k, ch in enumerate(plain) if not ch.isspace()]  # boşluk dışı n. karakterin yeri
    rank, n = [], 0
    for ch in text:  # metindeki her karakterden önce kaç boşluk dışı karakter var
        rank.append(n)
        n += not ch.isspace()
    if n != len(where):
        return [event]  # beklenmedik kırma: vurgusuz yaz
    cuts = []
    for mark in marks:
        if not 0 <= mark.a < mark.b <= len(text) or rank[mark.a] >= len(where):
            continue
        a = where[rank[mark.a]]
        b = where[min(len(where) - 1, rank[mark.b - 1])] + 1 if mark.b - 1 < len(rank) else len(plain)
        t = min(max(mark.start, start), end)
        if cuts and t <= cuts[-1][0]:
            t = cuts[-1][0]
        cuts.append((t, a, b))
    if not cuts:
        return [event]
    events = []
    if cuts[0][0] - start >= 0.04:  # ilk kelimeden önce: vurgusuz
        events.append((start, cuts[0][0], None))
    for k, (t, a, b) in enumerate(cuts):
        until = cuts[k + 1][0] if k + 1 < len(cuts) else end
        if until - t >= 0.01:
            events.append((t, until, (a, b)))
    out = []
    for t0, t1, span in events:
        ev = event.copy()
        ev.start, ev.end = _ms(t0), _ms(t1)
        if ev.end <= ev.start:
            continue
        if span is None:
            body = plain
        else:
            a, b = span
            body = plain[:a] + "{\\1c" + color + "}" + plain[a:b] + "{\\r}" + plain[b:]
        ev.text = body.replace("\n", "\\N")
        out.append(ev)
    return out or [event]
