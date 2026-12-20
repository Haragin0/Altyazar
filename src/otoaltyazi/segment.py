"""Kelime zaman damgalarından okunaklı altyazı satırları oluşturma ve satır kırma."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from . import languages, phrases
from .models import Cue, Word

SENTENCE_END = ".?!…。？！؟।"
CLAUSE_END = ",;:，、；：—–-"
_TRAILING = "\"'”’»)]}」』）"
_NO_SPACE_BREAK = "。！？，、；：」』）"


@dataclass
class SegmentRules:
    max_line_chars: int = 42
    max_lines: int = 2
    max_duration: float = 6.0
    min_duration: float = 1.0
    min_gap: float = 0.08  # ardışık altyazılar arası boşluk (sn)
    pause_split: float = 0.8  # bu kadar sessizlik yeni altyazı başlatır
    linger: float = 0.3  # konuşma bittikten sonra ekranda kalma payı
    min_sentence_chars: int = 12  # daha kısa cümleler sonrakiyle aynı altyazıda kalabilir
    max_cps: float = 20.0
    cjk_line_chars: int = 18
    # Boşluksuz dillerde yalnızca ifade sınırından böl (BudouX) ve noktalamasız Japoncada cümle
    # sonunu duraklamadan çıkar. Kapatmak eski davranışı verir (ölçümde karşılaştırma için).
    phrase_breaks: bool = True

    def line_chars(self, no_space: bool) -> int:
        return self.cjk_line_chars if no_space else self.max_line_chars

    @classmethod
    def from_settings(cls, settings) -> SegmentRules:
        return cls(
            max_line_chars=max(10, int(settings.max_line_chars)),
            max_lines=max(1, int(settings.max_lines)),
            max_duration=max(1.0, float(settings.max_cue_duration)),
            min_duration=max(0.3, float(settings.min_cue_duration)),
            max_cps=max(5.0, float(settings.max_cps)),
            phrase_breaks=bool(getattr(settings, "phrase_breaks", True)),
        )


def _strip_trailing(text: str) -> str:
    return text.rstrip().rstrip(_TRAILING).rstrip()


def ends_sentence(text: str) -> bool:
    t = _strip_trailing(text)
    return bool(t) and t[-1] in SENTENCE_END


def ends_clause(text: str) -> bool:
    t = _strip_trailing(text)
    return bool(t) and t[-1] in CLAUSE_END


def join_words(words: list[Word]) -> str:
    return re.sub(r"\s+", " ", "".join(w.text for w in words)).strip()


# --- Elle satır bölme -----------------------------------------------------------

_SPLIT_PREFER = ".,;:!?…。，、；：！？"  # bu işaretlerden sonra bölmek tercih edilir


def split_cue(cue: Cue, lang: str | None, at: float | None = None,
              rules: SegmentRules | None = None) -> tuple[Cue, Cue] | None:
    """Satırı ikiye böler; bölünemiyorsa (tek kelime ya da ifade) None.

    Kelime zamanları metne uyuyorsa kelime sınırından bölünür ve iki parça kendi kelimelerinin
    zamanlarını alır; değilse metindeki boşluktan (boşluksuz dillerde ifade sınırından) bölünür.
    at satırın içindeyse ona en yakın sınır seçilir, değilse ortaya en yakın sınır (noktalamadan
    sonrası tercih edilir).
    """
    rules = rules or SegmentRules()
    if cue.end - cue.start < 0.05:
        return None
    no_space = languages.is_no_space(lang)
    inside = at is not None and cue.start < at < cue.end
    if len(cue.words) >= 2 and join_words(cue.words) == cue.text.strip():
        halves = _split_by_words(cue, lang, no_space, at if inside else None, rules)
        if halves is not None:
            return halves
    return _split_by_text(cue, lang, no_space, at if inside else None)


def _middle_choice(candidates: list[tuple[int, int]], text: str) -> tuple[int, int]:
    """(anahtar, karakter konumu) adaylarından ortaya en yakını; noktalamadan sonrası öne geçer."""
    half = len(text) / 2

    def score(c: tuple[int, int]) -> float:
        before = text[:c[1]].rstrip()
        bonus = 0.35 * half if before and before[-1] in _SPLIT_PREFER else 0.0
        return abs(c[1] - half) - bonus

    return min(candidates, key=score)


def _phrase_offsets(text: str, lang: str | None) -> set[int]:
    offsets, pos = set(), 0
    for part in phrases.split_phrases(text, lang):
        pos += len(part)
        offsets.add(pos)
    return offsets


def _split_by_words(cue: Cue, lang: str | None, no_space: bool, at: float | None,
                    rules: SegmentRules) -> tuple[Cue, Cue] | None:
    words, text = cue.words, cue.text.strip()
    allowed = _phrase_offsets(text, lang) if no_space else None
    candidates: list[tuple[int, int]] = []
    for k in range(1, len(words)):
        if not no_space and not words[k].text.startswith(" "):
            continue  # kelimenin parçası (ek, kesme işareti)
        offset = len(join_words(words[:k]))
        if allowed is not None and offset not in allowed:
            continue
        candidates.append((k, offset))
    if not candidates:
        return None
    if at is not None:
        k, _ = min(candidates, key=lambda c: abs((words[c[0] - 1].end + words[c[0]].start) / 2 - at))
    else:
        k, _ = _middle_choice(candidates, text)
    last, nxt = words[k - 1], words[k]
    end1 = max(last.end, min(last.end + rules.linger, nxt.start - rules.min_gap))
    end1 = min(max(end1, cue.start + 0.01), cue.end - 0.01)
    start2 = min(max(nxt.start, end1), cue.end - 0.01)
    return (Cue(cue.start, end1, join_words(words[:k]), list(words[:k]), cue.speaker),
            Cue(start2, cue.end, join_words(words[k:]), list(words[k:]), cue.speaker))


def _split_by_text(cue: Cue, lang: str | None, no_space: bool, at: float | None) -> tuple[Cue, Cue] | None:
    text = cue.text.strip()
    tokens = phrases.split_phrases(text, lang) if no_space else re.findall(r"\S+\s*", text)
    if len(tokens) < 2:
        return None
    candidates, pos = [], 0
    for i, token in enumerate(tokens[:-1]):
        pos += len(token)
        candidates.append((i, pos))
    duration = cue.end - cue.start
    if at is not None:
        target = (at - cue.start) / duration * len(text)
        _, offset = min(candidates, key=lambda c: abs(c[1] - target))
        t = at
    else:
        _, offset = _middle_choice(candidates, text)
        t = cue.start + duration * offset / len(text)
    t = min(max(t, cue.start + 0.01), cue.end - 0.01)
    first, second = text[:offset].strip(), text[offset:].strip()
    if not first or not second:
        return None
    return Cue(cue.start, t, first, [], cue.speaker), Cue(t, cue.end, second, [], cue.speaker)


# --- Kelimelerden altyazı satırlarına ----------------------------------------


def segment_words(words: list[Word], lang: str | None, rules: SegmentRules | None = None,
                  speakers: list[int | None] | None = None) -> list[Cue]:
    """Kelimeleri altyazı satırlarına böler.

    speakers verilirse (kelimelerle hizalı konuşmacı numaraları) konuşmacı değişen yerde her zaman yeni
    satır başlar ve her satır çoğunluktaki konuşmacıyla etiketlenir.
    """
    rules = rules or SegmentRules()
    no_space = languages.is_no_space(lang)
    if no_space and rules.phrase_breaks:
        words = phrases.retime_orphans(words, lang)
    who = {id(w): s for w, s in zip(words, speakers)} if speakers else {}
    max_chars = rules.line_chars(no_space) * rules.max_lines
    breaks = _break_map(words, lang, rules) if no_space else {}
    ends = _sentence_end_map(words, lang, breaks) if no_space and rules.phrase_breaks else set()

    def can_break(w: Word) -> bool:
        return breaks.get(id(w), True) if no_space else _can_break_before(w, False)

    def closes(w: Word) -> bool:
        return ends_sentence(w.text) or id(w) in ends

    groups: list[list[Word]] = []
    cur: list[Word] = []

    def too_big(ws: list[Word]) -> bool:
        return len(join_words(ws)) > max_chars or (ws[-1].end - ws[0].start) > rules.max_duration

    for w in words:
        if cur and w.start - cur[-1].end >= rules.pause_split and can_break(w):
            groups.append(cur)
            cur = []
        if cur and who and _speaker_changes(who.get(id(cur[-1])), who.get(id(w))) and can_break(w):
            groups.append(cur)
            cur = []
        cur.append(w)
        while len(cur) > 1 and too_big(cur):
            k = _best_split(cur, too_big, max_chars, no_space, can_break, closes)
            groups.append(cur[:k])
            cur = cur[k:]
        if closes(w):
            text_len = len(join_words(cur))
            if text_len >= rules.min_sentence_chars or cur[-1].end - cur[0].start >= 1.5:
                groups.append(cur)
                cur = []
    if cur:
        groups.append(cur)

    cues = [Cue(g[0].start, g[-1].end, join_words(g), list(g), _majority(g, who)) for g in groups if join_words(g)]
    fix_timings(cues, rules)
    return cues


def _break_map(words: list[Word], lang: str | None, rules: SegmentRules) -> dict[int, bool]:
    """Boşluksuz dillerde her parçadan önce bölmenin uygun olup olmadığı (ifade sınırı + kinsoku)."""
    if not rules.phrase_breaks or not words:
        return {}
    allowed = phrases.word_breaks(words, lang)
    return {id(w): ok for w, ok in zip(words, allowed)}


def _sentence_end_map(words: list[Word], lang: str | None, breaks: dict[int, bool]) -> set[int]:
    """Noktalaması olmayan Japonca çıktıda cümleyi bitirdiği düşünülen parçalar (id kümesi)."""
    if not phrases.infers_sentences(lang) or not breaks:
        return set()
    ends: set[int] = set()
    tail = ""
    for w, nxt in zip(words, words[1:]):
        tail = (tail + w.text)[-12:]
        if breaks.get(id(nxt), True) and phrases.likely_sentence_end(tail, nxt.start - w.end):
            ends.add(id(w))
            tail = ""
    return ends


def _speaker_changes(prev: int | None, cur: int | None) -> bool:
    return prev is not None and cur is not None and prev != cur


def _majority(ws: list[Word], who: dict) -> int | None:
    """Kelimelerin konuştuğu süreye göre çoğunluktaki konuşmacı."""
    totals: dict[int, float] = {}
    for w in ws:
        s = who.get(id(w))
        if s is not None:
            totals[s] = totals.get(s, 0.0) + max(0.05, w.end - w.start)
    return max(totals, key=totals.get) if totals else None


def _can_break_before(word: Word, no_space: bool) -> bool:
    """Boşluklu dillerde boşluksuz başlayan parça (ör. Çin + 'in) önceki kelimenin devamıdır."""
    return no_space or not word.text or word.text[0].isspace()


def _best_split(ws: list[Word], too_big, max_chars: int, no_space: bool = False,
                can_break=None, closes=None) -> int:
    """ws'yi ws[:k] + ws[k:] olarak bölmek için en iyi k (ön kısım sığmalı).

    Son kelime cümleyi bitiriyorsa geri kalan kısım da bellidir: iki parça dengeli tutulur, yoksa
    son kelime ("ball.") tek başına bir altyazı olarak kalıyordu. Aksi halde geri kalan kısım
    sonraki kelimelerle büyüyeceği için uzun ön kısım tercih edilir. Uygun bölme yeri yoksa
    (ör. sığmayan tek bir uzun ifade) her parça arası aday sayılır.
    """
    if can_break is None:
        def can_break(w: Word) -> bool:
            return _can_break_before(w, no_space)
    if closes is None:
        def closes(w: Word) -> bool:
            return ends_sentence(w.text)

    n = len(ws)
    closing = closes(ws[-1])
    total = max(1, len(join_words(ws)))
    for strict in (True, False):
        best_k, best_score = 0, -math.inf
        for k in range(1, n):
            prefix = ws[:k]
            if too_big(prefix):
                break  # daha uzun ön kısımlar da sığmaz
            if strict and not can_break(ws[k]):
                continue
            gap = max(0.0, ws[k].start - ws[k - 1].end)
            prefix_len = len(join_words(prefix))
            if closing:
                suffix_len = len(join_words(ws[k:]))
                score = 1.0 - abs(prefix_len - suffix_len) / total
                if suffix_len < max_chars * 0.3:
                    score -= 1.0
            else:
                score = k / n
            if closes(ws[k - 1]):
                score += 3.0
            elif ends_clause(ws[k - 1].text):
                score += 1.5
            score += min(gap, 1.0) * 2.0
            if prefix_len < max_chars * 0.3:
                score -= 1.0
            if score >= best_score:
                best_k, best_score = k, score
        if best_k:
            return best_k
    return 1


def fix_timings(cues: list[Cue], rules: SegmentRules) -> None:
    """En kısa süre, ekranda kalma payı ve çakışmasızlık kurallarını uygular."""
    for i, cue in enumerate(cues):
        nxt = cues[i + 1].start if i + 1 < len(cues) else math.inf
        speech_end = cue.end
        end = max(speech_end + rules.linger, cue.start + rules.min_duration)
        end = min(end, nxt - rules.min_gap)
        end = max(end, min(speech_end, nxt))  # konuşmanın ortasında kesme, ama üst üste binme
        cue.end = max(end, cue.start + 0.05)


# --- Sahne geçişleri ------------------------------------------------------------

# Netflix ve BBC altyazı kılavuzları: geçişten birkaç kare önce ya da sonra başlayan/biten altyazı
# göz kırpması gibi algılanır ve izleyici aynı satırı yeniden okur. Giriş geçişin yakınındaysa
# geçişe taşınır, çıkış geçişin yakınındaysa geçişten 2 kare önce biter.
SHOT_IN_BEFORE = 0.5  # geçiş girişten en çok bu kadar önceyse giriş öne alınır (altyazı erken görünür)
SHOT_IN_AFTER = 0.3  # geçiş girişten en çok bu kadar sonraysa giriş geciktirilir (konuşma başlamış olur)
SHOT_OUT = 0.5  # çıkış geçişe bu kadar yakınsa (iki yönde) geçişe hizalanır
SHOT_OUT_FRAMES = 2  # çıkış geçişten bu kadar kare önce
SPEECH_CUT = 0.1  # çıkış, konuşma bittikten en çok bu kadar önceye çekilebilir


def _floor_cs(seconds: float) -> float:
    """Santisaniyeye aşağı yuvarlar: ASS'te de aynı kareye düşer, geçiş karesini kaçırmaz."""
    return math.floor(seconds * 100 + 1e-6) / 100


def shot_in(cut: float) -> float:
    """Geçişe hizalanan giriş: geçişin ilk karesinde görünür."""
    return _floor_cs(cut)


def shot_out(cut: float, frame_rate: float = 0.0) -> float:
    """Geçişe hizalanan çıkış: geçişten SHOT_OUT_FRAMES kare önce kaybolur."""
    frame = 1.0 / frame_rate if frame_rate > 0 else 1.0 / 24
    return _floor_cs(cut - SHOT_OUT_FRAMES * frame)


def _speech_span(cue: Cue, rules: SegmentRules) -> tuple[float, float]:
    """Satırdaki konuşmanın başı ve sonu (kelime zamanlarından; yoksa ekranda kalma payı düşülür)."""
    words = [w for w in cue.words if w.end > cue.start and w.start < cue.end]
    if words:
        return max(cue.start, words[0].start), min(cue.end, words[-1].end)
    return cue.start, max(cue.start, cue.end - rules.linger)


def snap_to_shots(cues: list[Cue], cuts: list[float], rules: SegmentRules | None = None,
                  frame_rate: float = 0.0, floor: float = 0.0, ceiling: float = math.inf) -> int:
    """Giriş ve çıkışları sahne geçişlerine hizalar; değişen satır sayısını döndürür.

    Konuşma kesilmez, satırlar üst üste binmez ve en kısa süre kuralı (satır zaten daha kısa
    değilse) korunur; bunlardan birini bozacak hizalama yapılmaz. floor/ceiling, listenin dışındaki
    komşu satırlar için: ilk giriş floor'dan önce, son çıkış ceiling'den sonra olamaz.
    """
    import bisect

    if not cues or not cuts:
        return 0
    rules = rules or SegmentRules()
    cuts = sorted(cuts)
    frame = 1.0 / frame_rate if frame_rate > 0 else 1.0 / 24
    out_gap = SHOT_OUT_FRAMES * frame
    speech = [_speech_span(c, rules) for c in cues]
    changed: set[int] = set()

    def near(t: float, before: float, after: float) -> list[float]:
        lo, hi = bisect.bisect_left(cuts, t - before), bisect.bisect_right(cuts, t + after)
        return sorted(cuts[lo:hi], key=lambda c: abs(c - t))

    def end_ok(i: int, end: float, shortest: float) -> bool:
        """Satır bu anda bitebilir mi: konuşma kesilmez, en kısa süre korunur."""
        return end >= speech[i][1] - SPEECH_CUT and end - cues[i].start >= shortest

    for i, cue in enumerate(cues):
        shortest = min(rules.min_duration, cue.end - cue.start)
        for cut in near(cue.start, SHOT_IN_BEFORE, SHOT_IN_AFTER):
            start = shot_in(cut)
            if abs(start - cue.start) < 0.005:
                break  # zaten geçişte
            if start > cue.start and (start >= speech[i][1] or cue.end - start < shortest):
                continue
            if i == 0 and start < min(floor, cue.start):
                continue
            prev_end = None
            if i and start < cue.start:  # öne alınan giriş önceki satıra çarpmasın
                prev = cues[i - 1]
                limit = _floor_cs(start - max(out_gap, rules.min_gap))
                if prev.end > limit:
                    if not end_ok(i - 1, limit, min(rules.min_duration, prev.end - prev.start)):
                        continue
                    prev_end = limit
            if prev_end is not None:
                cues[i - 1].end = prev_end
                changed.add(i - 1)
            cue.start = start
            changed.add(i)
            break

    for i, cue in enumerate(cues):
        nxt = cues[i + 1].start if i + 1 < len(cues) else max(ceiling, cue.end) + rules.min_gap
        shortest = min(rules.min_duration, cue.end - cue.start)
        for cut in near(cue.end, SHOT_OUT, SHOT_OUT):
            end = shot_out(cut, frame_rate)
            if nxt < math.inf:
                end = min(end, _floor_cs(nxt - rules.min_gap))
            if abs(end - cue.end) < 0.005:
                break
            if not end_ok(i, end, shortest):
                continue  # konuşmanın ortasında ya da çok kısa
            if end > cue.end and cut > nxt:
                continue  # geçiş sonraki satırın içinde: uzatmak bir şey kazandırmaz
            cue.end = end
            changed.add(i)
            break
    return len(changed)


# --- Satır kırma ---------------------------------------------------------------


def wrap_lines(text: str, max_chars: int = 42, max_lines: int = 2, no_space: bool = False,
               lang: str | None = None) -> str:
    """Metni en fazla max_lines satıra, mümkünse dengeli biçimde böler.

    Boşluksuz dillerde lang verilirse yalnızca ifade sınırlarından kırılır (BudouX + kinsoku).
    """
    if no_space:
        text = re.sub(r"\s*\n\s*", "", text).strip()
        offsets = phrases.break_offsets(text, lang) if lang else None
        if offsets is not None:
            return _wrap_phrases(text, max_chars, max_lines, offsets)
        return _wrap_no_space(text, max_chars, max_lines)
    text = " ".join(text.split())
    if len(text) <= max_chars or max_lines <= 1:
        return text
    words = text.split(" ")
    if max_lines >= 2:
        best, best_score = None, math.inf
        for i in range(1, len(words)):
            l1, l2 = " ".join(words[:i]), " ".join(words[i:])
            if len(l1) > max_chars or len(l2) > max_chars:
                continue
            score = abs(len(l1) - len(l2))
            if ends_sentence(words[i - 1]) or ends_clause(words[i - 1]):
                score -= 8
            if score < best_score:
                best, best_score = (l1, l2), score
        if best:
            return "\n".join(best)
    width = max(max_chars, math.ceil(len(text) / max_lines) + 2)
    return "\n".join(_greedy(words, width))


def _greedy(words: list[str], width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for w in words:
        candidate = f"{cur} {w}" if cur else w
        if cur and len(candidate) > width:
            lines.append(cur)
            cur = w
        else:
            cur = candidate
    if cur:
        lines.append(cur)
    return lines


def _wrap_phrases(text: str, max_chars: int, max_lines: int, offsets: set[int]) -> str:
    """İfade sınırlarından dengeli satır kırma; satır başı/sonu kurallarına (kinsoku) uyar."""
    if len(text) <= max_chars or max_lines <= 1:
        return text
    marks = "、。，！？!?…‥ "
    cands = sorted(k for k in offsets | {i + 1 for i, ch in enumerate(text[:-1]) if ch in marks}
                   if 0 < k < len(text) and phrases.kinsoku_ok(text, k))
    if not cands:
        return _wrap_no_space(text, max_chars, max_lines)
    n_lines = min(max_lines, max(2, math.ceil(len(text) / max_chars)))
    if n_lines == 2:
        def cost(k: int) -> float:
            a, b = len(text[:k].rstrip()), len(text[k:].lstrip())
            over = max(0, a - max_chars) + max(0, b - max_chars)
            bonus = 3 if text[k - 1] in marks else 0
            return over * 100 + abs(a - b) - bonus
        k = min(cands, key=cost)
        return text[:k].rstrip() + "\n" + text[k:].lstrip()
    # Üç ve daha fazla satır: hedef genişliğe en yakın ifade sınırlarından açgözlü kırma.
    width = math.ceil(len(text) / n_lines)
    lines, start = [], 0
    for _ in range(n_lines - 1):
        target = start + width
        options = [k for k in cands if start < k < len(text)]
        if not options:
            break
        k = min(options, key=lambda k: abs(k - target))
        lines.append(text[start:k].strip())
        start = k
    lines.append(text[start:].strip())
    return "\n".join(line for line in lines if line)


def _wrap_no_space(text: str, max_chars: int, max_lines: int) -> str:
    if len(text) <= max_chars or max_lines <= 1:
        return text
    n_lines = max(2, math.ceil(len(text) / max_chars))
    if n_lines > max_lines:
        width = math.ceil(len(text) / max_lines)
    else:
        width = math.ceil(len(text) / n_lines)
    lines, start = [], 0
    while start < len(text):
        end = min(len(text), start + width)
        if end < len(text):
            # yakındaki noktalamadan kır
            for j in range(end, max(start + width // 2, end - 5), -1):
                if text[j - 1] in _NO_SPACE_BREAK:
                    end = j
                    break
        lines.append(text[start:end])
        start = end
    return "\n".join(lines)


# --- Kalite kontrolü -----------------------------------------------------------

CPS_SLACK = 0.01  # sınırın tam üstündeki satır (1 saniyede 20 karakter) yuvarlama yüzünden aşmış sayılmasın


def too_fast(chars: int, duration: float, max_cps: float) -> bool:
    """Okuma hızı sınırı aşılıyor mu?"""
    return duration > 0 and chars / duration > max_cps + CPS_SLACK


def cue_issues(text: str, duration: float, rules: SegmentRules, no_space: bool = False,
               lang: str | None = None) -> list[str]:
    """Okunabilirlik sorunlarını Türkçe açıklamalarla döndürür (tabloda renklendirme için)."""
    issues: list[str] = []
    text = text.strip()
    if not text:
        return issues
    max_chars = rules.line_chars(no_space)
    lines = wrap_lines(text, max_chars, rules.max_lines, no_space, lang).split("\n")
    if len(lines) > rules.max_lines:
        issues.append(f"{len(lines)} satıra sığıyor (en fazla {rules.max_lines})")
    elif any(len(line) > max_chars for line in lines):
        issues.append(f"satır {max_chars} karakteri aşıyor")
    if too_fast(len(text), duration, rules.max_cps):
        cps = len(text) / duration
        shown = f"{cps:.0f}" if round(cps) > rules.max_cps else f"{cps:.1f}".replace(".", ",")
        issues.append(f"okuma hızı yüksek: {shown} krk/sn")
    if 0 < duration < 0.7:
        issues.append("çok kısa süre ekranda")
    return issues
