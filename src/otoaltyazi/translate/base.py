"""Çeviri altyapısı: cümle birimleri, çeviriyi satırlara dağıtma, önbellek."""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
import threading
from pathlib import Path
from typing import Callable, Protocol

from .. import languages, phrases
from ..models import Cue, Project
from ..segment import ends_sentence

log = logging.getLogger(__name__)

FractionFn = Callable[[float], None]


class TranslationError(RuntimeError):
    """Kullanıcıya gösterilebilecek, Türkçe açıklamalı çeviri hatası."""


class Translator(Protocol):
    name: str
    model_id: str

    def translate(self, texts: list[str], src: str, tgt: str, progress: FractionFn | None = None) -> list[str]:
        ...


# --- Cümle birimleri -----------------------------------------------------------


def group_units(
    cues: list[Cue],
    texts: list[str],
    *,
    max_chars: int = 300,
    max_span: float = 20.0,
    max_gap: float = 1.5,
    lang: str | None = None,
) -> list[list[int]]:
    """Ardışık satırları, cümle sonuyla biten satıra kadar tek çeviri biriminde toplar.

    Konuşmacı değişen yerde birim her zaman biter: bir kişinin sözleri ötekinin satırına dağıtılmasın.
    Noktalamasız Japonca çıktıda (lang="ja") cümle sonu, satırdan sonraki duraklama ve cümle sonu
    biçimlerinden çıkarılır; yoksa birimler 20 saniyelik, noktasız tek bir metne dönüşüyordu.
    """
    infer = phrases.infers_sentences(lang)
    units: list[list[int]] = []
    cur: list[int] = []
    cur_len = 0
    for i, cue in enumerate(cues):
        text = texts[i].strip()
        if cur:
            prev = cues[cur[-1]]
            if (
                cue.start - prev.end > max_gap
                or cue.end - cues[cur[0]].start > max_span
                or cur_len + len(text) > max_chars
                or (cue.speaker is not None and prev.speaker is not None and cue.speaker != prev.speaker)
            ):
                units.append(cur)
                cur, cur_len = [], 0
        cur.append(i)
        cur_len += len(text) + 1
        if ends_sentence(text) or (infer and i + 1 < len(cues)
                                   and phrases.likely_sentence_end(text, pause_after(cues, i))):
            units.append(cur)
            cur, cur_len = [], 0
    if cur:
        units.append(cur)
    return units


def pause_after(cues: list[Cue], i: int) -> float:
    """i. satırdaki konuşmanın bitişi ile sonraki satırın başlangıcı arasındaki sessizlik (sn)."""
    if i + 1 >= len(cues):
        return float("inf")
    cue = cues[i]
    end = cue.words[-1].end if cue.words else cue.end
    return max(0.0, cues[i + 1].start - end)


_JOIN_MARK_PAUSE = 0.3  # boşluksuz dilde satırlar arası bu kadar duraklama varsa araya 、 konur


def unit_text(texts: list[str], indices: list[int], no_space: bool, cues: list[Cue] | None = None,
              lang: str | None = None) -> str:
    """Birimin satırlarını tek metne birleştirir.

    Noktalamasız Japonca satırlar duraklamalı yerlerden 、 ile birleştirilir: çeviri motoru
    "…だよでもまだ…" yerine "…だよ、でもまだ…" görür. Satır metinleri değişmez.
    """
    parts = [i for i in indices if texts[i].strip()]
    if not no_space:
        return " ".join(texts[i].strip() for i in parts)
    if cues is None or not phrases.infers_sentences(lang):
        return "".join(texts[i].strip() for i in parts)
    out = ""
    for n, i in enumerate(parts):
        piece = texts[i].strip()
        if n and out and out[-1] not in "、。，．！？!?…‥」』）)" and pause_after(cues, parts[n - 1]) >= _JOIN_MARK_PAUSE:
            out += "、"
        out += piece
    return out


_BREAK_CHARS = ".,;:!?…。，、；：！？"


def distribute(translation: str, weights: list[int], no_space: bool = False, lang: str | None = None) -> list[str]:
    """Çevrilmiş birim metnini, kaynak satırların uzunluk oranlarına göre kelime sınırlarından böler.

    Boşluksuz hedef dilde lang verilirse karakterlerden değil ifade sınırlarından bölünür.
    """
    k = len(weights)
    text = translation.strip()
    if k <= 1:
        return [text]
    if not text:
        return [""] * k
    if no_space:
        tokens = phrases.split_phrases(text, lang) if lang else list(text)
        if len(tokens) < k:  # her satıra en az bir parça düşsün
            tokens = list(text)
    else:
        tokens = text.split()
    joiner = "" if no_space else " "
    n = len(tokens)
    cum: list[int] = []
    acc = 0
    for i, tok in enumerate(tokens):
        acc += len(tok) + (1 if i and not no_space else 0)
        cum.append(acc)
    total = cum[-1]
    w = [max(1, x) for x in weights]
    w_total = sum(w)
    avg = total / k

    boundaries: list[int] = []
    prev = 0
    running = 0
    for j in range(1, k):
        running += w[j - 1]
        target = total * running / w_total
        lo, hi = prev + 1, n - (k - j)
        if lo > hi:  # her satıra en az bir kelime düşmüyor
            boundaries.append(min(max(prev, round(n * running / w_total)), n))
            prev = boundaries[-1]
            continue
        best_p, best_score = lo, float("inf")
        for p in range(lo, hi + 1):
            score = abs(cum[p - 1] - target)
            if tokens[p - 1][-1] in _BREAK_CHARS:
                score -= 0.35 * avg
            if score < best_score:
                best_p, best_score = p, score
        boundaries.append(best_p)
        prev = best_p

    chunks, start = [], 0
    for p in boundaries + [n]:
        p = max(p, start)
        chunks.append(joiner.join(tokens[start:p]).strip())
        start = p
    return chunks


def split_sentences(text: str, no_space: bool = False) -> list[str]:
    text = text.strip()
    if not text:
        return []
    pattern = r"(?<=[。！？])" if no_space else r"(?<=[.!?…؟])\s+"
    return [s.strip() for s in re.split(pattern, text) if s.strip()]


# --- Önbellek ---------------------------------------------------------------------


class TranslationCache:
    """(motor, model, kaynak, hedef, metin) → çeviri; aynı metin ikinci kez çevrilmez."""

    def __init__(self, path: Path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS ceviri (engine TEXT, model TEXT, src TEXT, tgt TEXT, "
            "hash TEXT, source TEXT, result TEXT, PRIMARY KEY (engine, model, src, tgt, hash))"
        )
        self._conn.commit()

    @staticmethod
    def _hash(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def get_many(self, engine: str, model: str, src: str, tgt: str, texts: list[str]) -> dict[str, str]:
        found: dict[str, str] = {}
        with self._lock:
            for text in set(texts):
                row = self._conn.execute(
                    "SELECT result FROM ceviri WHERE engine=? AND model=? AND src=? AND tgt=? AND hash=?",
                    (engine, model, src, tgt, self._hash(text)),
                ).fetchone()
                if row is not None:
                    found[text] = row[0]
        return found

    def put_many(self, engine: str, model: str, src: str, tgt: str, pairs: list[tuple[str, str]]) -> None:
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO ceviri VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(engine, model, src, tgt, self._hash(s), s, r) for s, r in pairs],
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()


class CachedTranslator:
    def __init__(self, inner: Translator, cache: TranslationCache):
        self.inner = inner
        self.cache = cache
        self.name = inner.name
        self.model_id = inner.model_id
        if hasattr(inner, "configure"):
            self.configure = inner.configure  # bağlam ve sözlük (DeepL, yerel dil modeli)
        if hasattr(inner, "alternatives"):
            self.alternatives = inner.alternatives  # alternatifler önbelleğe bakmadan üretilir

    def close(self) -> None:
        """Motorun tuttuğu kaynakları (ör. yerel dil modeli sunucusu) bırakır."""
        close = getattr(self.inner, "close", None)
        if close is not None:
            close()

    def _key(self, src: str, tgt: str) -> str:
        """Önbellek anahtarı: çeviriyi etkileyen her seçenek (bağlam, sözlük, hitap…) dahil."""
        cache_key = getattr(self.inner, "cache_key", None)
        return cache_key(src, tgt) if cache_key is not None else self.inner.model_id

    def translate(self, texts: list[str], src: str, tgt: str, progress: FractionFn | None = None) -> list[str]:
        found = self.cache.get_many(self.name, self._key(src, tgt), src, tgt, texts)
        missing = list(dict.fromkeys(t for t in texts if t not in found and t.strip()))
        if missing:
            log.info("%d birim çevriliyor (%d tanesi önbellekte).", len(missing), len(found))
            results = self.inner.translate(missing, src, tgt, progress)
            if len(results) != len(missing):
                raise TranslationError("Çeviri motoru eksik sonuç döndürdü.")
            pairs = [(s, r) for s, r in zip(missing, results) if r.strip()]
            # Anahtar çeviriden sonra yeniden alınır: motor bir seçeneği bırakmış olabilir (DeepL).
            self.cache.put_many(self.name, self._key(src, tgt), src, tgt, pairs)
            found.update(dict(zip(missing, results)))
        elif progress:
            progress(1.0)
        return [found.get(t, "") for t in texts]


# --- Projeyi çevirme -------------------------------------------------------------


def translate_project(
    project: Project,
    tgt: str,
    translator: Translator,
    *,
    progress: FractionFn | None = None,
    force: bool = False,
    phrase_aware: bool = True,
) -> int:
    """Projenin değişmiş ya da çevrilmemiş birimlerini çevirir; çevrilen birim sayısını döndürür.

    phrase_aware=False: boşluksuz dillerde cümle sonu çıkarımı ve ifade sınırından dağıtma yok
    (eski davranış; ölçümde karşılaştırma için).
    """
    src = project.language
    texts = [c.text for c in project.cues]
    track = project.ensure_track(tgt)
    src_lang, tgt_lang = (src, tgt) if phrase_aware else (None, None)
    units = group_units(project.cues, texts, lang=src_lang)

    def needs(unit: list[int]) -> bool:
        return force or any(
            texts[i].strip() and (track.sources[i] != texts[i] or not track.texts[i].strip()) for i in unit
        )

    todo = [u for u in units if needs(u)]
    if not todo:
        if progress:
            progress(1.0)
        return 0

    src_no_space = languages.is_no_space(src)
    tgt_no_space = languages.is_no_space(tgt)
    unit_texts = [unit_text(texts, u, src_no_space, project.cues, src_lang) for u in todo]
    results = translator.translate(unit_texts, src, tgt, progress)
    if len(results) != len(todo):
        raise TranslationError("Çeviri sonucu sayısı birim sayısıyla uyuşmuyor.")

    for unit, translated in zip(todo, results):
        filled = [i for i in unit if texts[i].strip()]
        parts = distribute(translated, [len(texts[i]) for i in filled], tgt_no_space, tgt_lang) if filled else []
        for i in unit:
            track.texts[i] = ""
            track.sources[i] = texts[i]
        for i, part in zip(filled, parts):
            track.texts[i] = part
    track.engine = translator.name
    return len(todo)


def translation_alternatives(project: Project, row: int, tgt: str, translator: Translator, count: int = 3) -> dict:
    """Satırın içinde bulunduğu birim için alternatif çeviriler; proje değiştirilmez.

    Her seçenek, birimin satırlarına bugünkü çeviriyle aynı biçimde dağıtılmış olarak döner:
    {"row", "unit": [satırlar], "source": birim metni, "options": [{"text", "rows": {satır: metin}}]}.
    Önbellek kullanılmaz; motorun alternatives yöntemi yoksa yalnızca taze bir çeviri döner.
    """
    if not (0 <= row < len(project.cues)):
        raise TranslationError(f"Satır bulunamadı: {row + 1}")
    src = project.language
    texts = [c.text for c in project.cues]
    units = group_units(project.cues, texts, lang=src)
    idx = next(k for k, u in enumerate(units) if row in u)
    unit = units[idx]
    src_no_space, tgt_no_space = languages.is_no_space(src), languages.is_no_space(tgt)
    text = unit_text(texts, unit, src_no_space, project.cues, src)
    if not text.strip():
        raise TranslationError("Bu satırda çevrilecek metin yok.")
    before = [unit_text(texts, u, src_no_space, project.cues, src) for u in units[max(0, idx - 2):idx]]
    after = [unit_text(texts, u, src_no_space, project.cues, src) for u in units[idx + 1:idx + 3]]
    inner = getattr(translator, "inner", translator)
    alternatives = getattr(inner, "alternatives", None)
    if alternatives is not None:
        options = alternatives(text, src, tgt, count, before=before, after=after)
    else:
        options = inner.translate([text], src, tgt)
    filled = [i for i in unit if texts[i].strip()]
    result = []
    for option in dict.fromkeys(o.strip() for o in options if o and o.strip()):
        parts = distribute(option, [len(texts[i]) for i in filled], tgt_no_space, tgt)
        rows = {i: "" for i in unit}
        rows.update(dict(zip(filled, parts)))
        result.append({"text": option, "rows": rows})
    return {"row": row, "unit": unit, "source": text, "options": result}
