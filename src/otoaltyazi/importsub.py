"""Hazır altyazı dosyasından (.srt, .vtt, .ass, .ssa) proje: transkript yerine insan yapımı altyazı.

Satırlar kelime zamanı olmadan gelir; düzenleme, bölme, birleştirme, çeviri ve dışa aktarma bunlarla
da çalışır. Tabela, başlık kartı, jenerik ve karaoke satırları (ASS) konuşma olmadığı için alınmaz.
"""

from __future__ import annotations

import html
import logging
import re
from pathlib import Path

from . import languages
from .models import Cue, Project

log = logging.getLogger(__name__)

SUBTITLE_SUFFIXES = {".srt": "srt", ".vtt": "vtt", ".ass": "ass", ".ssa": "ssa"}
SUBTITLE_FILTER = "Altyazı dosyası (*.srt *.vtt *.ass *.ssa)"


class SubtitleImportError(ValueError):
    pass


def is_subtitle_file(path: str | Path) -> bool:
    return Path(path).suffix.lower() in SUBTITLE_SUFFIXES


# --- Tabela ve jenerik ayıklama (bench de kullanır) -------------------------------------------

_SIGN_TAGS = re.compile(r"\\an[789]|\\p[1-9]|\\k[fo]?\d", re.I)
# Konumlandırılmış satır (\pos) çakışan diyalog da olabilir; yazı tipi/döndürme/kırpma da varsa tabeladır.
_PLACED = re.compile(r"\\(pos|move)\(", re.I)
_SIGN_LOOK = re.compile(r"\\(fn|frz?|fr[xy]|org|i?clip|fa[xy])", re.I)
_SIGN_STYLES = re.compile(r"sign|tabela|title|başlık|note|not[ae]s?\b|karaoke|\bop\b|\bed\b", re.I)
_CREDITS = re.compile(r"^\W*(çeviri|çevirmen|redakte|edit|encode|translation|translator|typeset|timing|qc|tl|ts)\s*:",
                      re.I)


def is_sign(event, subs) -> bool:
    """ASS'deki tabela, başlık kartı, jenerik, çeviri notu ve karaoke satırları (konuşma değildir)."""
    if _SIGN_TAGS.search(event.text) or _SIGN_STYLES.search(event.style or ""):
        return True
    if _PLACED.search(event.text) and _SIGN_LOOK.search(event.text):
        return True
    if _CREDITS.search(event.plaintext):
        return True
    style = subs.styles.get(event.style)
    return style is not None and int(getattr(style, "alignment", 2)) in (7, 8, 9)


# --- Okuma ------------------------------------------------------------------------------------


def read_text(path: Path) -> str:
    """Altyazı metni: UTF-8 (BOM'lu ya da değil), UTF-16; olmazsa Türkçe Windows kodlaması."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        log.info("%s UTF-8 değil; Windows-1254 olarak okunuyor.", path.name)
        return data.decode("cp1254", errors="replace")


def read_cues(path: str | Path, lang: str | None = None) -> list[Cue]:
    """Dosyadaki konuşma satırları, zamana göre sıralı. Satır kırmaları birleştirilir."""
    import pysubs2

    path = Path(path)
    fmt = SUBTITLE_SUFFIXES.get(path.suffix.lower())
    if fmt is None:
        raise SubtitleImportError(f"Desteklenmeyen altyazı biçimi: {path.suffix or path.name}")
    try:
        subs = pysubs2.SSAFile.from_string(read_text(path), format_=fmt)
    except OSError as exc:
        raise SubtitleImportError(f"Altyazı dosyası okunamadı: {exc}") from exc
    except Exception as exc:  # pysubs2 biçim hataları
        raise SubtitleImportError(f"Altyazı dosyası çözümlenemedi ({path.name}): {exc}") from exc
    joiner = "" if languages.is_no_space(lang) else " "
    cues: list[Cue] = []
    seen: set[tuple[int, int, str]] = set()
    signs = 0
    for event in subs:
        if event.is_comment or event.end <= event.start:
            continue
        if fmt in ("ass", "ssa") and is_sign(event, subs):
            signs += 1
            continue
        plain = event.plaintext
        if fmt in ("srt", "vtt"):  # {…} bu biçimlerde yalnızca ters bölüyle başlıyorsa komuttur
            plain = re.sub(r"\{\\[^}]*\}", "", event.text).replace("\\N", "\n").replace("\\h", " ")
        if fmt in ("srt", "vtt"):  # web altyazıları HTML kodları taşır (YouTube: &nbsp;, &amp;)
            plain = html.unescape(plain)
        text = joiner.join(part.strip() for part in plain.splitlines() if part.strip())
        text = " ".join(text.split())
        key = (event.start, event.end, text)
        if not text or key in seen:  # aynı satır birden çok katmanda (gölge, kontur) olabilir
            continue
        seen.add(key)
        cues.append(Cue(event.start / 1000, event.end / 1000, text))
    if signs:
        log.info("%s: %d tabela/jenerik satırı alınmadı.", path.name, signs)
    cues.sort(key=lambda c: (c.start, c.end))
    return cues


# --- Dil ----------------------------------------------------------------------------------------

_NAME_LANG = re.compile(r"\.([a-z]{2,3}(?:[-_][A-Za-z]{2,4})?)$")


def language_from_name(path: str | Path) -> str | None:
    """Dosya adındaki dil kodu: video.ja.srt, video.en-US.vtt (yt-dlp böyle adlandırır)."""
    match = _NAME_LANG.search(Path(path).stem)
    if not match:
        return None
    return normalize_language(match.group(1))


def normalize_language(code: str | None) -> str | None:
    """yt-dlp ya da dosya adındaki dil kodu → projenin kaynak dil kodu (Whisper kodu)."""
    if not code:
        return None
    code = code.replace("_", "-")
    lang = languages.get(code) or languages.get(code.split("-")[0])
    if lang is None:
        return None
    return lang.whisper or lang.code


_SCRIPTS = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),  # kana
    ("ko", re.compile(r"[\uac00-\ud7af]")),
    ("zh", re.compile(r"[\u4e00-\u9fff]")),
    ("ru", re.compile(r"[\u0400-\u04ff]")),
    ("ar", re.compile(r"[\u0600-\u06ff]")),
    ("el", re.compile(r"[\u0370-\u03ff]")),
    ("he", re.compile(r"[\u0590-\u05ff]")),
    ("th", re.compile(r"[\u0e00-\u0e7f]")),
    ("tr", re.compile(r"[ğĞışŞİ]")),
)


def guess_language(path: str | Path, cues: list[Cue]) -> str | None:
    """Önce dosya adından, olmazsa yazı sisteminden tahmin; Latin harfli dilleri ayıramaz (None)."""
    named = language_from_name(path)
    if named:
        return named
    text = " ".join(c.text for c in cues[:200])
    if not text:
        return None
    for code, pattern in _SCRIPTS:
        hits = len(pattern.findall(text))
        if hits >= max(3, len(text) // 200):
            return code
    return None


# --- Proje ---------------------------------------------------------------------------------------


def media_duration(media_path: str | Path) -> float:
    """Medyanın süresi (sn); okunamazsa 0."""
    try:
        import av

        with av.open(str(media_path), metadata_errors="ignore") as container:
            return float(container.duration or 0) / av.time_base
    except Exception as exc:
        log.warning("Medya süresi okunamadı (%s): %s", Path(media_path).name, exc)
        return 0.0


def project_from_subtitles(media_path: str | Path, subtitle_path: str | Path, language: str,
                           previous: Project | None = None, media_info: dict | None = None) -> Project:
    """Altyazı dosyasının satırlarıyla, transkriptsiz bir proje."""
    language = normalize_language(language) or language
    cues = read_cues(subtitle_path, language)
    if not cues:
        raise SubtitleImportError(f"{Path(subtitle_path).name} içinde konuşma satırı bulunamadı.")
    duration = media_duration(media_path) or max(c.end for c in cues)
    info = media_info if media_info is not None else (previous.media_info if previous else {})
    return Project(
        media_path=str(Path(media_path).resolve()),
        source_url=str(info.get("url") or "") or (previous.source_url if previous else ""),
        language=language,
        duration=duration,
        whisper_model=f"altyazı: {Path(subtitle_path).name}",
        cues=cues,
        media_info=dict(info),
        glossary=dict(previous.glossary) if previous else {},
    )
