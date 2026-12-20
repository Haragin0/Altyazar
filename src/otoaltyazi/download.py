"""Linkten video/ses indirme (yt-dlp)."""

from __future__ import annotations

import json
import logging
import re
import shutil
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

ProgressFn = Callable[[float, str], None]

QUALITIES = {"best": None, "1080": 1080, "720": 720, "480": 480}
INFO_SUFFIX = ".bilgi.json"


# --- Video bilgisi (başlık, açıklama, etiketler) -------------------------------------
# İndirilen dosyanın yanına yazılır; transkript adımı özel isimleri ipucu olarak, çeviri adımı da
# başlık ve açıklamayı DeepL'e bağlam olarak kullanır.


def media_info_path(media_path: str | Path) -> Path:
    media_path = Path(media_path)
    return media_path.with_name(media_path.name + INFO_SUFFIX)


def summarize_info(info: dict, url: str = "") -> dict:
    """yt-dlp bilgisinden işe yarayan, küçük bir özet."""
    chapters = [str(c.get("title") or "").strip() for c in info.get("chapters") or [] if isinstance(c, dict)]
    summary = {
        "title": str(info.get("title") or "").strip(),
        "description": str(info.get("description") or "")[:5000],
        "tags": [str(t) for t in (info.get("tags") or [])][:50],
        "categories": [str(c) for c in (info.get("categories") or [])][:10],
        "chapters": [c for c in chapters if c][:50],
        "uploader": str(info.get("uploader") or info.get("channel") or "").strip(),
        "language": str(info.get("language") or ""),
        "url": str(info.get("webpage_url") or url or ""),
    }
    return {k: v for k, v in summary.items() if v}


def save_media_info(media_path: str | Path, info: dict) -> None:
    try:
        media_info_path(media_path).write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError as exc:
        log.warning("Video bilgisi kaydedilemedi: %s", exc)


def load_media_info(media_path: str | Path) -> dict:
    """Videonun yanındaki bilgi dosyası; yoksa ya da okunamazsa boş sözlük."""
    path = media_info_path(media_path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.warning("Video bilgisi okunamadı (%s): %s", path.name, exc)
        return {}
    return data if isinstance(data, dict) else {}


class DownloadError(RuntimeError):
    pass


def pick_subtitle(subtitles: dict, language: str | None) -> str | None:
    """yt-dlp'nin insan yapımı altyazıları içinden verilen dildeki (ör. "en" için "en-US") anahtar."""
    from .importsub import normalize_language

    want = normalize_language(language)
    if not want or not subtitles:
        return None
    keys = [k for k in subtitles if k != "live_chat" and normalize_language(k) == want]
    if not keys:
        return None
    return min(keys, key=lambda k: (k.lower() != (language or "").lower(), len(k), k))


def existing_subtitle(media_path: str | Path, info: dict, language: str | None = None) -> tuple[Path, str] | None:
    """İndirilirken alınmış insan yapımı altyazı: (dosya, dil). Dil verilmişse ona uymalı."""
    from .importsub import normalize_language

    entry = info.get("subtitle") if isinstance(info, dict) else None
    if not isinstance(entry, dict) or not entry.get("file") or not entry.get("lang"):
        return None
    path = Path(media_path).with_name(str(entry["file"]))
    if not path.is_file():
        return None
    if language and normalize_language(language) != entry["lang"]:
        return None
    return path, str(entry["lang"])


def is_url(text: str) -> bool:
    return re.match(r"^\s*https?://\S+\s*$", text or "", re.IGNORECASE) is not None


class _Logger:
    """yt-dlp mesajlarını uygulama loguna yönlendirir (stdout'u kirletmez)."""

    def debug(self, msg: str) -> None:
        if not msg.startswith("[debug] "):
            log.debug(msg)

    def info(self, msg: str) -> None:
        log.info(msg)

    def warning(self, msg: str) -> None:
        log.warning(msg)

    def error(self, msg: str) -> None:
        log.error(msg)


def download(
    url: str,
    out_dir: str | Path,
    *,
    audio_only: bool = False,
    quality: str = "1080",
    ffmpeg_location: str | None = None,
    progress: ProgressFn | None = None,
    subtitle_lang: str | None = None,
) -> Path:
    """Videoyu (ya da yalnızca sesi) indirir ve indirilen dosyanın yolunu döndürür.

    subtitle_lang verilirse ("auto": videonun kendi dili) o dildeki insan yapımı altyazı da indirilir
    ve bilgi dosyasına yazılır; otomatik (konuşma tanımayla üretilmiş) altyazılar alınmaz.
    """
    import yt_dlp

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = progress or (lambda f, m: None)

    if audio_only:
        fmt, sort = "bestaudio/best", ["acodec:aac"]
    else:
        height = QUALITIES.get(quality, 1080)
        fmt = "bv*+ba/b"
        sort = ([f"res:{height}"] if height else []) + ["vcodec:h264", "acodec:aac"]

    def hook(d: dict) -> None:
        status = d.get("status")
        info = d.get("info_dict") or {}
        kind = "ses" if audio_only or info.get("vcodec") == "none" else "video"  # None: bilinmiyor
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            done = d.get("downloaded_bytes") or 0
            speed = d.get("speed") or 0
            note = f"{kind} indiriliyor"
            if speed:
                note += f" · {speed / 1_048_576:.1f} MB/sn"
            report(done / total if total else -1.0, note)
        elif status == "finished":
            report(1.0, f"{kind} indirildi, işleniyor…")

    opts = {
        "format": fmt,
        "format_sort": sort,
        "outtmpl": str(out_dir / "%(title).80B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "windowsfilenames": True,
        "progress_hooks": [hook],
        "logger": _Logger(),
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
    }
    if not audio_only:
        opts["merge_output_format"] = "mp4"
    if ffmpeg_location:
        opts["ffmpeg_location"] = ffmpeg_location

    report(-1.0, "Bağlantı çözümleniyor…")
    subtitle: dict = {}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=subtitle_lang is None)
            if info is None:
                raise DownloadError("Bu linkte indirilebilir bir video bulunamadı.")
            if info.get("_type") == "playlist":
                entries = [e for e in info.get("entries") or [] if e]
                if not entries:
                    raise DownloadError("Oynatma listesi boş.")
                info = entries[0]
            if subtitle_lang is not None:  # önce bilgi, sonra (dil belli olunca) altyazıyla birlikte indirme
                language = info.get("language") if subtitle_lang == "auto" else subtitle_lang
                key = pick_subtitle(info.get("subtitles") or {}, language)
                if key:
                    ydl.params.update({"writesubtitles": True, "subtitleslangs": [re.escape(key)],
                                       "subtitlesformat": "vtt/srt/ass/best"})
                elif language:
                    log.info("Videonun %s dilinde hazır altyazısı yok.", language)
                else:
                    log.info("Videonun dili bilinmiyor; hazır altyazı alınmadı.")
                info = ydl.process_ie_result(ydl.sanitize_info(info), download=True)
                if key:
                    sub = (info.get("requested_subtitles") or {}).get(key) or {}
                    if sub.get("filepath") and Path(sub["filepath"]).is_file():
                        from .importsub import normalize_language

                        subtitle = {"lang": normalize_language(key), "file": Path(sub["filepath"]).name,
                                    "key": key}
            downloads = info.get("requested_downloads") or []
            path = Path(downloads[-1]["filepath"]) if downloads else Path(ydl.prepare_filename(info))
    except yt_dlp.utils.DownloadError as exc:
        message = re.sub(r"\x1b\[[0-9;]*m", "", str(exc)).replace("ERROR: ", "")
        hint = ""
        if re.search(r"confirm you.re not a bot|Sign in to confirm", message, re.I):
            hint = ("\nİpucu: YouTube bu bağlantıdan gelen isteği bot sandı ve oturum açılmasını istiyor. Bu çoğu "
                    "zaman geçicidir; bir süre sonra yeniden deneyin. Olmazsa videoyu kendiniz indirip dosya "
                    "olarak açın (hazır altyazısını da indirdiyseniz Dosya → Altyazı dosyasını içe aktar).")
        elif re.search(r"HTTP Error 404", message):
            hint = "\nİpucu: Sayfa bulunamadı; linki ve videonun hâlâ yayında olduğunu kontrol edin."
        elif "youtube" in url.lower() and shutil.which("deno") is None:
            hint = "\nİpucu: YouTube için bir JavaScript çalışma zamanı gerekebilir (winget install DenoLand.Deno)."
        elif not re.search(r"private|unavailable|removed|copyright|members|terminated|429|network|"
                           r"timed out|getaddrinfo|connection", message, re.I):
            hint = ("\nİpucu: Site değişmiş olabilir; Araçlar → yt-dlp'yi güncelle ile indiriciyi güncelleyip "
                    "yeniden deneyin.")
        raise DownloadError(f"İndirme başarısız: {message}{hint}") from exc
    if not path.is_file():
        raise DownloadError(f"İndirilen dosya bulunamadı: {path}")
    summary = summarize_info(info, url)
    if subtitle:
        summary["subtitle"] = subtitle
    save_media_info(path, summary)
    report(1.0, f"İndirildi: {path.name}" + (f" (hazır altyazı: {subtitle['key']})" if subtitle else ""))
    return path
