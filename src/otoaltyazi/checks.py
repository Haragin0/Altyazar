"""Çeviri satırlarında gözden geçirilmesi gereken durumları bulur (tabloda turuncu işaretlenir).

Kontroller bilerek kabadır: amaç hatayı kesin bulmak değil, bakılması gereken satırları
öne çıkarmaktır. Eşikler insan çevirileri (FLEURS referansları) üzerinde yanlış alarm
neredeyse vermeyecek şekilde seçildi; bkz. tests/test_checks.py.
"""

from __future__ import annotations

import re
import unicodedata

from . import languages
from .glossary import fold

# Yazı sistemi → Unicode karakter adlarının başlangıcı
_SCRIPT_PREFIXES = {
    "latn": ("LATIN",),
    "cyrl": ("CYRILLIC",),
    "grek": ("GREEK",),
    "arab": ("ARABIC",),
    "hebr": ("HEBREW",),
    "deva": ("DEVANAGARI",),
    "beng": ("BENGALI",),
    "guru": ("GURMUKHI",),
    "taml": ("TAMIL",),
    "thai": ("THAI",),
    "kore": ("HANGUL", "CJK"),
    "hans": ("CJK",),
    "hant": ("CJK",),
    "jpan": ("CJK", "HIRAGANA", "KATAKANA"),
}
_WORD = re.compile(r"\w+", re.UNICODE)

MIN_LETTERS_SAME = 10  # daha kısa satırlar (isimler, "OK") kaynakla aynı kalabilir
MIN_LETTERS_SCRIPT = 6
MIN_LETTERS_RATIO = 20


def _letters(text: str) -> list[str]:
    return [ch for ch in text if ch.isalpha()]


def _letters_only(text: str, lang: str) -> str:
    return "".join(_letters(fold(text, lang)))


def _base(code: str) -> str:
    info = languages.get(code)
    return (info.code if info else code).split("-")[0].lower()


def foreign_script_share(text: str, lang: str) -> float | None:
    """Harflerin ne kadarı hedef dilin yazı sisteminde değil (0–1); bilinmiyorsa None."""
    info = languages.get(lang)
    prefixes = _SCRIPT_PREFIXES.get(info.script if info else "")
    letters = _letters(text)
    if not prefixes or len(letters) < MIN_LETTERS_SCRIPT:
        return None
    foreign = sum(not unicodedata.name(ch, "").startswith(prefixes) for ch in letters)
    return foreign / len(letters)


def repeated_phrase(text: str, lang: str, times: int = 3, max_n: int = 4) -> str | None:
    """Art arda en az `times` kez tekrar eden 1–4 kelimelik ifade (ör. model döngüsü)."""
    if languages.is_no_space(lang):
        return None
    words = [w.lower() for w in _WORD.findall(text)]
    for n in range(1, max_n + 1):
        for i in range(len(words) - n * times + 1):
            gram = words[i:i + n]
            if all(words[i + k * n:i + (k + 1) * n] == gram for k in range(1, times)):
                return " ".join(gram)
    return None


def translation_issues(
    source: str,
    translation: str,
    src_lang: str,
    tgt_lang: str,
    previous: str | None = None,
    previous_source: str | None = None,
) -> list[str]:
    """Bir çeviri satırı için Türkçe uyarılar; boş çeviri ya da kaynakla aynı dil için []."""
    source, translation = source.strip(), translation.strip()
    if not source or not translation or _base(src_lang) == _base(tgt_lang):
        return []
    issues: list[str] = []

    same = _letters_only(source, src_lang)
    if len(same) >= MIN_LETTERS_SAME and same == _letters_only(translation, tgt_lang):
        issues.append("Çevrilmemiş görünüyor: kaynak metinle aynı.")

    share = foreign_script_share(translation, tgt_lang)
    if share is not None and share > 0.5:
        issues.append(f"Çevirinin çoğu {languages.name_of(tgt_lang)} yazısında değil.")

    phrase = repeated_phrase(translation, tgt_lang)
    if phrase and repeated_phrase(source, src_lang) is None:
        issues.append(f"Aynı ifade art arda tekrarlanıyor: “{phrase}”.")

    if previous and previous_source is not None:
        prev = _letters_only(previous, tgt_lang)
        if (len(prev) >= MIN_LETTERS_SAME and prev == _letters_only(translation, tgt_lang)
                and _letters_only(previous_source, src_lang) != _letters_only(source, src_lang)):
            issues.append("Önceki satırın çevirisiyle aynı, oysa kaynaklar farklı.")

    if not (languages.is_no_space(src_lang) or languages.is_no_space(tgt_lang)):
        s, t = len(_letters(source)), len(_letters(translation))
        if s >= MIN_LETTERS_RATIO and t > 2.5 * s + 15:
            issues.append("Çeviri kaynağa göre çok uzun: fazladan metin eklenmiş olabilir.")
        elif s >= MIN_LETTERS_RATIO and t < 0.35 * s:
            issues.append("Çeviri kaynağa göre çok kısa: bir kısmı atlanmış olabilir.")
    return issues
