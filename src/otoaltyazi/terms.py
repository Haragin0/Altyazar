"""Sözlük önerisi: transkriptteki adları ve terimleri bulur, çevirilerden karşılık önerir.

Aday terimler:
- Boşluklu dillerde cümle ortasında hep büyük harfle yazılan kelimeler (kişi, yer, marka adı),
  bunların ardışık dizileri ("Hollow Knight"), kısaltmalar (GPU) ve karışık yazımlar (iPhone, PS5).
  Almancada her ad büyük harfle yazıldığından yalnızca kısaltmalar ve karışık yazımlar alınır.
- Japoncada katakana dizileri (adların ve yabancı kökenli kelimelerin yazıldığı alfabe).
- Linkten inen videonun etiketleri (transkriptte de geçiyorsa).

Karşılık, terimin geçtiği satırların çevirilerinde birlikte geçme ölçüsüyle bulunur: terimin
satırlarının çoğunda geçen, öteki satırlarda pek geçmeyen ad. Aynı terim çeviride farklı yazılmışsa
(ör. "Emilia" / "Emiliya") öneri "tutarsız" diye işaretlenir; sözlüğe eklemek çeviriyi tek biçime
bağlar.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from dataclasses import dataclass, field

from . import languages
from .glossary import contains_term, fold
from .models import Project

MIN_COUNT = 2  # en az bu kadar satırda geçen terimler önerilir
MAX_SUGGESTIONS = 60
MIN_COVERAGE = 0.5  # karşılık, terimin çevrilmiş satırlarının en az yarısında geçmeli
MIN_PRECISION = 0.5  # …ve geçtiği satırların en az yarısı terimin satırları olmalı

# Cümle ortasında da büyük harfle yazılan ama ad olmayan kelimeler.
_STOP = {
    "i", "i'm", "i'll", "i've", "i'd", "ok", "okay", "oh", "mr", "mrs", "ms", "dr", "st", "tv",
    "ben", "sen", "o", "biz", "siz",  # Whisper'ın cümle başı sandığı kısa zamirler
}
_WORD = re.compile(r"[^\W_][\w'’.\-]*[^\W_]|[^\W_]", re.UNICODE)
_SENTENCE_END = re.compile(r"[.!?…。！？]\s*$")
_KATAKANA = re.compile(r"[ァ-ヺー・ㇰ-ㇿ]{2,}")
_APOSTROPHE = re.compile(r"['’].*$")
# Çeviride adın ardına eklenen Japonca hitap ekleri ("Subaru-kun"): karşılık yalnızca addır.
_HONORIFIC = re.compile(r"-(kun|san|chan|sama|tan|senpai|sensei|dono|jii|nee|nii)$", re.IGNORECASE)
# Katakanayla yazılan ama ad olmayan sık konuşma kelimeleri.
_KATAKANA_STOP = {
    "マジ", "ヤツ", "ホント", "ダメ", "オレ", "バカ", "ゴメン", "スゴイ", "ヤバイ", "ウソ", "ムリ", "イイ",
    "ハイ", "オイ", "コレ", "ソレ", "アレ", "ドコ", "ナニ", "モノ", "ココ", "ソコ", "ヤダ", "イヤ",
    "ネエ", "ネー", "ホラ", "ヤメ", "ボク", "ワタシ", "アタシ", "オマエ", "キミ", "アンタ", "ゲーム",
    "ウチ", "チャンス", "ペース", "タイミング", "ストップ", "オッケー", "オーケー", "ラッキー",
}


@dataclass
class TermSuggestion:
    source: str
    count: int  # geçtiği satır sayısı
    target: str = ""  # önerilen karşılık ("" = bilinmiyor; kullanıcı yazar)
    keep: bool = False  # karşılık terimin kendisi (çevrilmiyor)
    variants: list[tuple[str, int]] = field(default_factory=list)  # çeviride görülen biçimler, sıklık
    example: int = -1  # ilk geçtiği satır

    @property
    def inconsistent(self) -> bool:
        return len(self.variants) > 1

    def to_dict(self) -> dict:
        return {"source": self.source, "count": self.count, "target": self.target, "keep": self.keep,
                "variants": [list(v) for v in self.variants], "example": self.example,
                "inconsistent": self.inconsistent}


# --- Aday terimler --------------------------------------------------------------------------


def _strip_suffix(word: str) -> str:
    """Kesme işaretli eki atar: "Subaru'yu" → "Subaru", "Steve's" → "Steve"."""
    return _APOSTROPHE.sub("", word).strip(".-")


def _shape(word: str) -> str:
    """Yazım biçimi: 'upper' (GPU), 'mixed' (iPhone, PS5), 'title' (Emilia), 'lower'."""
    letters = [c for c in word if c.isalpha()]
    if not letters:
        return "lower"
    if any(c.isdigit() for c in word) and any(c.isupper() for c in letters):
        return "mixed"
    if len(letters) >= 2 and all(c.isupper() for c in letters):
        return "upper"
    if letters[0].isupper() and any(c.isupper() for c in letters[1:]):
        return "mixed"
    if not letters[0].isupper() and any(c.isupper() for c in letters):
        return "mixed"
    return "title" if letters[0].isupper() else "lower"


@dataclass
class _Token:
    word: str  # eki atılmış biçim
    key: str  # fold edilmiş
    shape: str
    initial: bool  # cümle başı
    joined: bool  # öncekiyle arasında yalnızca boşluk var (dizi sürer)


def _tokens(text: str, lang: str, sentence_start: bool) -> list[_Token]:
    out: list[_Token] = []
    prev_end = None
    start = sentence_start
    for m in _WORD.finditer(text):
        between = text[prev_end:m.start()] if prev_end is not None else ""
        if prev_end is not None and re.search(r"[.!?…:;]", between):
            start = True
        word = _strip_suffix(m.group(0))
        if word:
            joined = prev_end is not None and between.strip() == "" and not start
            out.append(_Token(word, fold(word, lang), _shape(word), start, joined))
            start = False
        prev_end = m.end()
    return out


class _Names:
    """Bir metin kümesinde hangi kelimelerin ad gibi yazıldığı (cümle ortasında hep büyük harf)."""

    def __init__(self, texts: list[str], lang: str, *, loose: bool = False):
        """loose: cümle başında geçen ama hiç küçük harfle yazılmamış kelimeler de ad sayılır (çeviri
        tarafı: aday karşılıkları geniş tutulur, eleme birlikte geçme ölçüsüyle yapılır)."""
        self.lang = lang
        self.loose = loose
        self.title_mid: Counter[str] = Counter()
        self.lower: Counter[str] = Counter()
        self.special: set[str] = set()
        self.shown: dict[str, Counter[str]] = {}
        self.tokens: list[list[_Token]] = []
        sentence_start = True
        for text in texts:
            tokens = _tokens(text, lang, sentence_start)
            self.tokens.append(tokens)
            for t in tokens:
                self.shown.setdefault(t.key, Counter())[t.word] += 1
                if t.shape in ("upper", "mixed"):
                    self.special.add(t.key)
                if t.shape == "lower":
                    self.lower[t.key] += 1
                elif not t.initial:
                    self.title_mid[t.key] += 1
            if text.strip():
                sentence_start = bool(_SENTENCE_END.search(text))

    def is_name(self, key: str) -> bool:
        if key in _STOP or len(key) < 2 or key.replace(".", "").isdigit():
            return False
        if key in self.special:
            return self.lower[key] == 0
        if self.loose:
            return self.lower[key] == 0
        if self.lang == "de":  # Almancada her ad büyük harfle yazılır
            return False
        return self.title_mid[key] >= 1 and self.lower[key] <= 0.1 * (self.title_mid[key] + self.lower[key])

    def runs(self, tokens: list[_Token]) -> list[list[_Token]]:
        """Ardışık ad dizileri (noktalamayla kesilir)."""
        out: list[list[_Token]] = []
        cur: list[_Token] = []
        for t in tokens:
            if self.is_name(t.key) and (not cur or t.joined):
                cur.append(t)
                continue
            if cur:
                out.append(cur)
            cur = [t] if self.is_name(t.key) else []
        if cur:
            out.append(cur)
        return out

    def display(self, key: str) -> str:
        return self.shown[key].most_common(1)[0][0]


def _spaced_candidates(texts: list[str], lang: str) -> dict[str, tuple[str, set[int]]]:
    """fold(terim) → (görünen biçim, geçtiği satırlar)."""
    names = _Names(texts, lang)
    out: dict[str, tuple[str, set[int]]] = {}
    phrase_rows: dict[str, set[int]] = {}
    for i, tokens in enumerate(names.tokens):
        for run in names.runs(tokens):
            for t in run:
                out.setdefault(t.key, (names.display(t.key), set()))[1].add(i)
            if len(run) >= 2:
                phrase = " ".join(names.display(t.key) for t in run)
                key = fold(phrase, lang)
                out.setdefault(key, (phrase, set()))[1].add(i)
                phrase_rows.setdefault(key, set()).add(i)
    # Tek kelime çoğunlukla bir dizinin parçası olarak geçiyorsa ayrıca önerilmez ("Hollow" / "Hollow Knight").
    for key in [k for k in out if " " not in k]:
        rows = out[key][1]
        if any(key in p.split() and len(prows) >= MIN_COUNT and len(prows) >= 0.7 * len(rows)
               for p, prows in phrase_rows.items()):
            del out[key]
    # Satır sayısı, terimin metinde geçtiği bütün satırlardır (cümle başında geçtikleri de).
    for key, (term, rows) in out.items():
        rows.update(i for i, text in enumerate(texts) if contains_term(text, term, lang))
    return out


def _katakana_candidates(texts: list[str]) -> dict[str, tuple[str, set[int]]]:
    out: dict[str, tuple[str, set[int]]] = {}
    for i, text in enumerate(texts):
        for m in _KATAKANA.finditer(text):
            term = m.group(0).strip("・ー") if m.group(0).startswith("ー") else m.group(0).strip("・")
            if len(term) >= 2 and term not in _KATAKANA_STOP:
                out.setdefault(term, (term, set()))[1].add(i)
    # Daha uzun bir terimin parçası olan kısa terim, çoğunlukla onunla geçiyorsa atılır.
    for key in sorted(out, key=len):
        rows = out[key][1]
        if any(key != other and key in other and len(out[other][1]) >= 0.7 * len(rows) for other in out):
            del out[key]
    return out


# --- Karşılık ------------------------------------------------------------------------------------


def _target_grams(names: _Names | None, i: int, text: str, lang: str) -> set[str]:
    """Çevirideki aday karşılıklar: ad gibi yazılan kelimeler ve dizileri, katakana dizileri."""
    if names is None:
        return {m.group(0) for m in _KATAKANA.finditer(text)}
    grams: set[str] = set()
    for run in names.runs(names.tokens[i]):
        words = [_HONORIFIC.sub("", t.word) for t in run]
        grams.update(words)
        grams.update(" ".join(words[k:k + 2]) for k in range(len(words) - 1))
    return grams


_KANA = dict(zip(
    "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホマミムメモヤユヨラリルレロワヲン"
    "ガギグゲゴザジズゼゾダヂヅデドバビブベボパピプペポヴ",
    "a i u e o ka ki ku ke ko sa shi su se so ta chi tsu te to na ni nu ne no ha hi fu he ho ma mi mu me mo "
    "ya yu yo ra ri ru re ro wa o n ga gi gu ge go za ji zu ze zo da ji zu de do ba bi bu be bo pa pi pu pe po "
    "vu".split()))
_SMALL_KANA = dict(zip("ァィゥェォャュョ", "a i u e o ya yu yo".split()))
MIN_READING = 0.4  # katakana adın okunuşuyla karşılığın en az benzerliği (adlar ≥0.57, çevrilmiş kelimeler ≤0.33)


def romaji(katakana: str) -> str:
    """Katakananın kaba Latin okunuşu ("フェルト" → "feruto"); yalnızca benzerlik ölçmek için."""
    out = ""
    double = False
    for ch in katakana:
        if ch == "ッ":
            double = True
            continue
        if ch == "ー":
            out += out[-1:]
            continue
        if ch in _SMALL_KANA:
            small = _SMALL_KANA[ch]
            out = (out[:-1] if out else out) + small  # フェ → fe, キャ → kya
            continue
        reading = _KANA.get(ch, "")
        if double and reading:
            out += reading[0]
        double = False
        out += reading
    return out


def _reading_ratio(reading: str, target: str) -> float:
    """Okunuşla karşılığın benzerliği; Japoncada ayrımı olmayan l/r, v/b ve "th" eşit sayılır."""
    def norm(text: str) -> str:
        return fold(text).replace("l", "r").replace("v", "b").replace("th", "t").replace("-", "")
    return difflib.SequenceMatcher(None, norm(reading), norm(target)).ratio()


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, fold(a), fold(b)).ratio()


def _choose_target(term: str, rows: set[int], translations: list[str], src: str, tgt: str
                   ) -> tuple[str, bool, list[tuple[str, int]]]:
    done = [i for i in rows if i < len(translations) and translations[i].strip()]
    if not done:
        return "", False, []
    kept = sum(1 for i in done if contains_term(translations[i], term, tgt))
    names = None if languages.is_no_space(tgt) else _Names(translations, tgt, loose=True)
    grams_of = {i: _target_grams(names, i, t, tgt) for i, t in enumerate(translations) if t.strip()}
    inside: Counter[str] = Counter(g for i in done for g in grams_of.get(i, ()))
    outside: Counter[str] = Counter(g for i, gs in grams_of.items() if i not in rows for g in gs)
    rows_in: dict[str, set[int]] = {}
    for i in done:
        for gram in grams_of.get(i, ()):
            rows_in.setdefault(gram, set()).add(i)

    def same_name(x: str, y: str) -> bool:
        """Aynı adın farklı yazımları mı? Çok benzer biçimler ("Emilia" / "Emiliya") ya da az benzeyip
        ayrı satırlarda geçenler ("Felt" / "Ferth"). Aynı satırda birlikte geçen iki biçim
        ("Rem ve Ram geldi") ayrı adlardır."""
        if x == y or " " in x or " " in y:
            return False
        r = _ratio(x, y)
        return r >= 0.75 or (r >= 0.5 and rows_in.get(x, set()).isdisjoint(rows_in.get(y, set())))

    # Katakana ad Latin harfli dile çevrildiyse karşılığı okunuşuna benzemelidir; benzemiyorsa kelime
    # çevrilmiştir ("ツラ" → "Gerçek"), ad değildir.
    reading = romaji(term) if _KATAKANA.fullmatch(term) and not languages.is_no_space(tgt) else ""
    sounds = {g: _reading_ratio(reading, g) for g in inside} if reading else {}

    scores: dict[str, float] = {}
    for gram, a in inside.items():
        coverage, precision = a / len(done), a / (a + outside[gram])
        if reading and sounds[gram] < MIN_READING:
            continue
        if coverage >= MIN_COVERAGE and precision >= MIN_PRECISION:
            scores[gram] = coverage * precision
    best = ""
    if scores:
        top = max(scores.values())
        ties = sorted((g for g, score in scores.items() if score >= top - 1e-9),
                      key=lambda g: (-sounds.get(g, 0.0), g))
        # Eşitlikte: iç içe biçimlerden ("Hollow" / "Hollow Knight") kaynağın kelime sayısına en yakını;
        # aynı adın yazımlarından ("Felt" / "Ferth") biri (öteki tutarsızlık olarak gösterilir);
        # birbirinden bağımsız adlar ("Rem ve Ram geldi") ayırt edilemez, karşılık boş kalır.
        want = 1 if languages.is_no_space(src) else len(term.split())

        def words(g: str) -> set[str]:
            return set(fold(g, tgt).split())

        # İç içe biçimlerin her öbeğinden bir temsilci: okunuşa en yakını ("ブレイクタイム" → "Break Time",
        # "フェルト" → "Ferth Efendi" değil "Ferth"), okunuş yoksa kaynağın kelime sayısına en yakını.
        reps: list[str] = []
        for g in sorted(ties, key=lambda g: (-round(sounds.get(g, 0.0), 2), abs(len(g.split()) - want),
                                             ties.index(g))):
            if not any(words(g) <= words(r) or words(r) <= words(g) for r in reps):
                reps.append(g)
        if len(reps) == 1 or all(same_name(x, y) for x in reps for y in reps if x != y):
            best = reps[0]
    if kept / len(done) >= MIN_COVERAGE and kept >= inside.get(best, 0):
        best = term
    if not best:
        return "", False, []
    # Aynı adın çeviride görülen öteki yazımları (tutarsızlık), çoğunlukla bu terimin satırlarında geçen.
    forms: Counter[str] = Counter()
    for gram, a in inside.items():
        if reading and sounds[gram] < MIN_READING:
            continue
        if gram == best or (same_name(gram, best) and a / (a + outside[gram]) >= MIN_PRECISION):
            forms[gram] = a
    if best == term or (kept and same_name(term, best)):
        forms[term] = max(forms[term], kept)
    variants = sorted(forms.items(), key=lambda v: (-v[1], v[0]))
    return best, best == term, variants


# --- Ana işlev -----------------------------------------------------------------------------


def suggest_terms(project: Project, tgt: str, known: dict[str, str] | None = None,
                  limit: int = MAX_SUGGESTIONS) -> list[TermSuggestion]:
    """Sözlüğe eklenmeye aday terimler, sıklığa göre (tutarsızlar önce).

    known: hedef dil için zaten sözlükte olan terimler (proje + ortak); bunlar önerilmez.
    """
    src = project.language or ""
    texts = [c.text for c in project.cues]
    if languages.is_no_space(src):
        found = _katakana_candidates(texts)
    else:
        found = _spaced_candidates(texts, src)
    tags = (project.media_info or {}).get("tags") or []
    for tag in tags[:40]:
        tag = " ".join(str(tag).split())
        key = fold(tag, src)
        if len(tag) >= 3 and key not in found:
            rows = {i for i, t in enumerate(texts) if contains_term(t, tag, src)}
            if rows and _shape(tag.split()[0]) != "lower":
                found[key] = (tag, rows)
    known_folded = {fold(k, src) for k in (known or {})}
    track = project.translations.get(tgt)
    translations = list(track.texts) if track is not None else []
    out: list[TermSuggestion] = []
    for key, (term, rows) in found.items():
        if len(rows) < MIN_COUNT or key in known_folded:
            continue
        if any(contains_term(term, k, src) or contains_term(k, term, src) for k in known_folded):
            continue
        target, keep, variants = _choose_target(term, rows, translations, src, tgt)
        if not target and not translations and not languages.is_no_space(src):
            target, keep = term, True  # henüz çeviri yok: adlar çoğunlukla çevrilmez
        out.append(TermSuggestion(term, len(rows), target, keep, variants, min(rows)))
    # Tutarsız yazılanlar önce, karşılığı bulunamayanlar (çoğunlukla ad olmayan kelimeler) sonra.
    out.sort(key=lambda s: (not s.inconsistent, not s.target, -s.count, s.source.casefold()))
    return out[:limit]
