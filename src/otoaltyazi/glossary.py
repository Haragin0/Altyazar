"""Proje sözlüğü ve video bilgisi: çeviri terimleri, konuşma tanıma ipuçları, çeviri bağlamı."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path
from typing import Iterable

from . import languages

# Whisper ipuçları istem (prompt) olarak verilir; istem ~220 jetonla sınırlı ve uzun ipucu
# modeli ipucundaki kelimeleri "duymaya" yatkın hale getirebilir. Bu yüzden kısa tutulur.
HOTWORD_CHARS = 300
MAX_TAGS = 15
CONTEXT_CHARS = 2000


def fold(text: str, lang: str | None = None) -> str:
    """Büyük/küçük harf ve boşluk farkını yok sayan karşılaştırma biçimi (Türkçe I/ı, İ/i dahil)."""
    if lang in ("tr", "az"):
        text = text.replace("I", "ı").replace("İ", "i")
    return " ".join(text.casefold().split())


def contains_term(text: str, term: str, lang: str | None = None) -> bool:
    """Terim metinde geçiyor mu? Kelime başından eşleşir, ekler serbesttir ("Kubernetes'in", "clusters")."""
    term = fold(term, lang)
    if not term:
        return False
    text = fold(text, lang)
    if languages.is_no_space(lang):
        return term in text
    return re.search(r"(?<!\w)" + re.escape(term), text) is not None


def clean_entries(entries: dict[str, str]) -> dict[str, str]:
    """Boş, yinelenen ve sekme/satır sonu içeren girdileri temizler (DeepL bunları kabul etmez)."""
    out: dict[str, str] = {}
    seen: set[str] = set()
    for source, target in entries.items():
        source = " ".join(str(source).split())
        target = " ".join(str(target).split())
        if not source or not target or source.casefold() in seen:
            continue
        seen.add(source.casefold())
        out[source] = target
    return out


def entries_hash(entries: dict[str, str]) -> str:
    data = json.dumps(sorted(entries.items()), ensure_ascii=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def missing_terms(
    source_text: str, translation: str, entries: dict[str, str], src: str, tgt: str
) -> list[tuple[str, str]]:
    """Kaynakta geçen ama karşılığı çeviride kullanılmamış sözlük terimleri."""
    if not translation.strip():
        return []
    return [
        (source, target)
        for source, target in entries.items()
        if contains_term(source_text, source, src) and not contains_term(translation, target, tgt)
    ]


# --- Ortak sözlük (tüm projelerde geçerli) -------------------------------------------------


def shared_path() -> Path:
    from . import config

    return config.config_dir() / "ortak_sozluk.json"


def _clean_glossary(data) -> dict[str, dict[str, str]]:
    if not isinstance(data, dict):
        raise ValueError("sözlük bir nesne olmalı: {\"tr\": {\"kaynak\": \"karşılık\"}}")
    out: dict[str, dict[str, str]] = {}
    for lang, entries in data.items():
        info = languages.get(str(lang))
        if info is None or not isinstance(entries, dict):
            continue
        cleaned = clean_entries({str(k): str(v) for k, v in entries.items()})
        if cleaned:
            out[info.code] = cleaned
    return out


def load_shared(path: Path | None = None) -> dict[str, dict[str, str]]:
    """Ortak sözlük; dosya yoksa ya da bozuksa boş."""
    path = path or shared_path()
    try:
        return _clean_glossary(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        import logging

        logging.getLogger(__name__).warning("Ortak sözlük okunamadı (%s): %s", path, exc)
        return {}


def save_shared(glossary: dict[str, dict[str, str]], path: Path | None = None) -> None:
    path = path or shared_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(_clean_glossary(glossary), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _read_text(path: Path) -> str:
    """UTF-8 (BOM'lu ya da BOM'suz), UTF-16 ("Unicode metin") ya da Excel'in Türkçe Windows'ta yazdığı cp1254."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1254", errors="replace")


def import_glossary(path: Path) -> dict[str, dict[str, str]]:
    """JSON ({"tr": {…}}) ya da iki sütunlu metin (tek hedef dil: "*").

    Sütunlar sekme, noktalı virgül (Türkçe Excel'in CSV'si) ya da virgülle ayrılır; tırnaklı alanlar okunur.
    """
    text = _read_text(path)
    if text.lstrip().startswith("{"):
        try:
            return _clean_glossary(json.loads(text))
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON dosyası bozuk (satır {exc.lineno}, sütun {exc.colno}).") from exc
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    by_semicolon = sum(";" in line for line in lines) * 2 > len(lines)  # tek tük geçen ";" karşılığın parçasıdır
    entries: dict[str, str] = {}
    for line in lines:
        sep = "\t" if "\t" in line else ";" if by_semicolon and ";" in line else ","
        if sep == "," and '"' not in line:
            parts = line.split(",", 1)  # karşılıkta da virgül olabilir: "Mr., Bay, Bayan"
        else:
            parts = next(csv.reader([line], delimiter=sep, skipinitialspace=True), [])
        if len(parts) >= 2:
            entries[parts[0].strip()] = parts[1].strip()
    return {"*": clean_entries(entries)} if entries else {}


def merged(project: dict[str, dict[str, str]], shared: dict[str, dict[str, str]] | None = None
           ) -> dict[str, dict[str, str]]:
    """Ortak sözlük + proje sözlüğü; aynı terimde proje sözlüğü geçerlidir."""
    shared = load_shared() if shared is None else shared
    out = {lang: dict(entries) for lang, entries in shared.items()}
    for lang, entries in project.items():
        base = out.setdefault(lang, {})
        folded = {k.casefold(): k for k in base}
        for source, target in entries.items():
            base.pop(folded.get(source.casefold(), source), None)
            base[source] = target
    return out


def source_terms(glossary: dict[str, dict[str, str]]) -> list[str]:
    """Tüm hedef dillerdeki sözlüklerin tekrarsız kaynak terimleri (konuşma tanıma ipucu olarak)."""
    terms: dict[str, str] = {}
    for entries in glossary.values():
        for source in entries:
            terms.setdefault(source.casefold(), source)
    return list(terms.values())


def media_terms(info: dict | None) -> list[str]:
    """Video başlığı ve etiketleri (linkten indirilen videolarda)."""
    if not info:
        return []
    out: list[str] = []
    title = " ".join(str(info.get("title") or "").split())
    if title:
        out.append(title)
    folded_title = title.casefold()
    for tag in (info.get("tags") or [])[: MAX_TAGS * 2]:
        tag = " ".join(str(tag).split())
        if len(tag) >= 3 and tag.casefold() not in folded_title:
            out.append(tag)
        if len(out) > MAX_TAGS:
            break
    return out


def build_hotwords(user: str, terms: Iterable[str] = (), info: dict | None = None,
                   limit: int = HOTWORD_CHARS) -> str:
    """Kullanıcının yazdıkları + sözlük terimleri + video başlık/etiketleri; tekrarsız ve kısa."""
    parts: list[str] = []
    seen: set[str] = set()
    for item in [user, *terms, *media_terms(info)]:
        item = " ".join(str(item).split()).strip(" ,")
        if not item or item.casefold() in seen:
            continue
        candidate = ", ".join(parts + [item])
        if len(candidate) > limit:
            if not parts:  # kullanıcının yazdığı tek başına uzunsa kırpılır
                parts.append(item[:limit])
            break
        parts.append(item)
        seen.add(item.casefold())
    return ", ".join(parts)


def media_context(info: dict | None, limit: int = CONTEXT_CHARS) -> str:
    """DeepL'e gönderilecek bağlam: video başlığı ve açıklaması (bağlam ücretlendirilmez)."""
    if not info:
        return ""
    title = " ".join(str(info.get("title") or "").split())
    description = str(info.get("description") or "")
    description = re.sub(r"https?://\S+", "", description)  # linkler bağlama bir şey katmaz
    description = "\n".join(line.strip() for line in description.splitlines() if line.strip())
    text = "\n".join(p for p in (title, description) if p)
    return text[:limit].strip()
