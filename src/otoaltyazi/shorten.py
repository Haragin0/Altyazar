"""Uzun çevirileri kısaltma: okuma hızını ya da satır sınırını aşan çeviri birimlerini bulur, yerel dil
modelinin kısalttığı biçimlerden uygun olanı seçer ve birimin satırlarına dağıtır.

Kısaltma anlamı değiştirebilir (ölçümde birkaç örnekte değiştirdi); bu yüzden sonuçlar uygulanmadan
önce kullanıcıya gösterilir. Bu modül projeyi değiştirmez.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import languages
from .glossary import contains_term
from .models import Project
from .segment import CPS_SLACK, SegmentRules, too_fast, wrap_lines
from .translate.base import distribute, group_units, unit_text

TARGET_RATIO = 0.85  # birim zaten sığıyorsa (satırlara dağılım bozuksa) bile en az %15 kısaltma istenir
MIN_KEEP = 0.35  # bundan kısa sonuç anlamı büyük ölçüde atmış sayılır
MIN_GAIN = 3  # en az bu kadar karakter kısalmalı
LINE_FILL = 0.92


def overflows(text: str, duration: float, rules: SegmentRules, no_space: bool = False,
              lang: str | None = None) -> bool:
    """Metin, kısaltınca düzelebilecek bir kuralı aşıyor mu (okuma hızı, satır sayısı ya da uzunluğu)?"""
    text = text.strip()
    if not text:
        return False
    if too_fast(len(text), duration, rules.max_cps):
        return True
    width = rules.line_chars(no_space)
    lines = wrap_lines(text, width, rules.max_lines, no_space, lang).split("\n")
    if len(lines) > rules.max_lines:
        return True
    # Tek başına sığmayan uzun bir kelime kısaltmayla düzelmez.
    return any(len(line) > width and (no_space or " " in line) for line in lines)


def row_budget(duration: float, rules: SegmentRules, no_space: bool = False) -> int:
    """Satıra sığan en fazla karakter: okuma hızı ve satır sınırının küçüğü."""
    by_speed = math.floor((rules.max_cps + CPS_SLACK) * duration) if duration > 0 else 0
    # Kelime sınırından kırılan satırlar tam dolmaz: satır sınırının ~%92'si sığar.
    by_lines = math.floor(rules.line_chars(no_space) * rules.max_lines * LINE_FILL)
    return max(1, min(by_speed, by_lines))


@dataclass
class ShortenJob:
    unit: list[int]  # birimin bütün satırları
    filled: list[int]  # kaynak metni olan satırlar (çeviri bunlara dağıtılır)
    source: str
    old: str
    limit: int
    budgets: list[int] = field(default_factory=list)
    before: list[str] = field(default_factory=list)
    after: list[str] = field(default_factory=list)


def jobs_for(project: Project, tgt: str, rules: SegmentRules, rows: set[int] | None = None) -> list[ShortenJob]:
    """Çevirisi kısaltılması gereken birimler (rows verilirse yalnızca bu satırları içerenler)."""
    if tgt not in project.translations or not project.cues:
        return []
    track = project.ensure_track(tgt)
    src = project.language
    src_ns, tgt_ns = languages.is_no_space(src), languages.is_no_space(tgt)
    texts = [c.text for c in project.cues]
    units = group_units(project.cues, texts, lang=src)
    out: list[ShortenJob] = []
    for k, unit in enumerate(units):
        if rows is not None and not rows.intersection(unit):
            continue
        if not any(overflows(track.texts[i], project.cues[i].duration, rules, tgt_ns, tgt) for i in unit):
            continue
        # Orijinali çeviriden sonra değişmiş birim önce yeniden çevrilmeli: kısaltma eski anlamı kısaltır.
        if any(track.texts[i].strip() and track.sources[i] != texts[i] for i in unit):
            continue
        filled = [i for i in unit if texts[i].strip() and track.texts[i].strip()]
        if not filled:
            continue
        old = unit_text(track.texts, filled, tgt_ns, None, tgt)
        budgets = [row_budget(project.cues[i].duration, rules, tgt_ns) for i in filled]
        limit = min(sum(budgets), math.floor(len(old) * TARGET_RATIO))
        out.append(ShortenJob(
            unit=list(unit), filled=filled, source=unit_text(texts, unit, src_ns, project.cues, src), old=old,
            limit=max(1, limit), budgets=budgets,
            before=[unit_text(texts, u, src_ns, project.cues, src) for u in units[max(0, k - 2):k]],
            after=[unit_text(texts, u, src_ns, project.cues, src) for u in units[k + 1:k + 2]],
        ))
    return out


def spread(job: ShortenJob, text: str, tgt: str) -> dict[int, str]:
    """Metni birimin satırlarına, her satırın sığdırabileceği karaktere göre dağıtır."""
    parts = distribute(text, job.budgets, languages.is_no_space(tgt), tgt)
    rows = {i: "" for i in job.unit}
    rows.update(dict(zip(job.filled, parts)))
    return rows


def spread_text(project: Project, unit: list[int], text: str, tgt: str, rules: SegmentRules) -> dict[int, str]:
    """Elle düzeltilmiş kısaltmayı birimin satırlarına dağıtır (jobs_for'daki satır seçimiyle aynı)."""
    track = project.ensure_track(tgt)
    no_space = languages.is_no_space(tgt)
    filled = [i for i in unit if project.cues[i].text.strip() and track.texts[i].strip()] or list(unit)
    job = ShortenJob(unit=list(unit), filled=filled, source="", old="", limit=0,
                     budgets=[row_budget(project.cues[i].duration, rules, no_space) for i in filled])
    return spread(job, text, tgt)


def fits(project: Project, rows: dict[int, str], rules: SegmentRules, tgt: str) -> bool:
    no_space = languages.is_no_space(tgt)
    return not any(overflows(t, project.cues[i].duration, rules, no_space, tgt) for i, t in rows.items())


def required_terms(job: ShortenJob, glossary: dict[str, str], src: str, tgt: str) -> list[str]:
    """Bugünkü çeviride kullanılmış sözlük karşılıkları: kısaltılmış biçimde de kalmalı."""
    return [target for source, target in glossary.items()
            if contains_term(job.source, source, src) and contains_term(job.old, target, tgt)]


def acceptable(job: ShortenJob, text: str, terms: list[str], tgt: str) -> bool:
    text = text.strip()
    if not text or len(text) > len(job.old) - MIN_GAIN or len(text) < MIN_KEEP * len(job.old):
        return False
    return all(contains_term(text, term, tgt) for term in terms)


def pick(job: ShortenJob, candidates: list[str], terms: list[str], tgt: str) -> str | None:
    """Sınıra sığanlardan en uzunu (en çok anlamı koruyan); hiçbiri sığmıyorsa en kısası."""
    valid = [c.strip() for c in candidates if acceptable(job, c, terms, tgt)]
    if not valid:
        return None
    within = [c for c in valid if len(c) <= job.limit]
    if within:
        return max(within, key=len)
    return min(valid, key=len)
