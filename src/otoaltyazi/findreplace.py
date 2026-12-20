"""Düzenleyicide bul / değiştir: arama kalıbı, eşleşmeler ve değiştirme (arayüzden bağımsız).

Büyük/küçük harf duyarsız aramada Python'un Unicode kuralları geçerlidir: "istanbul" "İSTANBUL"u,
"ılık" "ILIK"ı bulur. Tam kelime, harf ve rakamlarla sınırlanır (Türkçe harfler dâhil).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


class PatternError(ValueError):
    """Geçersiz düzenli ifade ya da değiştirme metni."""


@dataclass(frozen=True)
class Query:
    text: str
    case_sensitive: bool = False
    whole_word: bool = False
    regex: bool = False

    def pattern(self) -> re.Pattern | None:
        """Boş aramada None; geçersiz düzenli ifadede PatternError."""
        if not self.text:
            return None
        body = self.text if self.regex else re.escape(self.text)
        if self.whole_word:
            body = rf"(?<!\w)(?:{body})(?!\w)"
        try:
            pattern = re.compile(body, 0 if self.case_sensitive else re.IGNORECASE)
        except re.error as exc:
            raise PatternError(f"Geçersiz düzenli ifade: {exc}") from exc
        if pattern.match("") is not None and self.regex:
            # Boş eşleşen ifade (ör. "a*") her harf arasında eşleşir; değiştirme metni çoğaltırdı.
            raise PatternError("Düzenli ifade boş metinle de eşleşiyor; en az bir karakter gerektirmeli.")
        return pattern


@dataclass(frozen=True)
class Match:
    row: int
    col: int
    start: int
    end: int


def find_in(text: str, pattern: re.Pattern) -> list[tuple[int, int]]:
    return [(m.start(), m.end()) for m in pattern.finditer(text) if m.end() > m.start()]


def find_all(cells: list[tuple[int, int, str]], pattern: re.Pattern) -> list[Match]:
    """cells: (satır, sütun, metin), tablo sırasıyla. Eşleşmeler aynı sırayla."""
    return [Match(row, col, a, b) for row, col, text in cells for a, b in find_in(text, pattern)]


def _expand(match: re.Match, replacement: str, regex: bool) -> str:
    if not regex:
        return replacement
    try:
        return match.expand(replacement)  # \1, \g<ad>
    except (re.error, IndexError) as exc:
        raise PatternError(f"Değiştirme metni geçersiz: {exc}") from exc


def clean(text: str) -> str:
    """Düzenleyicinin elle düzenlemede yaptığı gibi boşlukları sadeleştirir."""
    return " ".join(text.split())


def replace_all(text: str, pattern: re.Pattern, replacement: str, regex: bool = False) -> tuple[str, int]:
    """Bütün eşleşmeleri değiştirir; (yeni metin, değişen sayısı)."""
    count = 0

    def repl(match: re.Match) -> str:
        nonlocal count
        if match.end() == match.start():
            return match.group(0)
        count += 1
        return _expand(match, replacement, regex)

    new = pattern.sub(repl, text)
    return clean(new), count


def replace_one(text: str, pattern: re.Pattern, start: int, replacement: str, regex: bool = False) -> str | None:
    """start konumundaki eşleşmeyi değiştirir; orada eşleşme yoksa (metin değişmiş) None."""
    match = pattern.match(text, start)
    if match is None or match.end() == match.start():
        return None
    # Tam kelime gibi geriye bakan koşullar match(start) ile de doğru çalışır (pos öncesi görünür).
    return clean(text[:start] + _expand(match, replacement, regex) + text[match.end():])


def next_index(matches: list[Match], row: int, col: int, pos: int, forward: bool = True) -> int:
    """(row, col, pos) konumundan sonraki (ya da önceki) eşleşmenin sırası; sona gelince başa döner."""
    if not matches:
        return -1
    key = (row, col, pos)
    if forward:
        return next((i for i, m in enumerate(matches) if (m.row, m.col, m.start) > key), 0)
    return next((i for i in range(len(matches) - 1, -1, -1)
                 if (matches[i].row, matches[i].col, matches[i].start) < key), len(matches) - 1)
