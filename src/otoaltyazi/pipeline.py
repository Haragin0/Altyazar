"""Uçtan uca iş akışı adımları: indir → transkript → çevir → dışa aktar.

Hem komut satırı hem de masaüstü uygulamasının işçi süreci bu fonksiyonları kullanır.
"""

from __future__ import annotations

import dataclasses
import logging
import math
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config, languages, media
from .models import PROJECT_SUFFIX, Project
from .segment import SegmentRules, segment_words, snap_to_shots
from .subtitles import (BiEntry, BurnStyle, Entry, build_bilingual_entries, build_entries, build_marked_entries,
                        speaker_prefixes, write_bilingual_ass, write_bilingual_text, write_burn_ass, write_srt,
                        write_vtt)

log = logging.getLogger(__name__)

# (aşama, oran [0-1, belirsizse -1], mesaj)
StageProgress = Callable[[str, float, str], None]


def _noop(stage: str, value: float, message: str = "") -> None:
    pass


def output_dir_for(media_path: str | Path, settings: config.Settings) -> Path:
    return Path(settings.output_dir) if settings.output_dir else Path(media_path).resolve().parent


def default_project_path(media_path: str | Path, settings: config.Settings) -> Path:
    return output_dir_for(media_path, settings) / (Path(media_path).stem + PROJECT_SUFFIX)


def wants_video(settings: config.Settings) -> bool:
    return bool({"soft", "hard"} & set(settings.outputs))


# --- Kalıcı işçide model önbelleği ------------------------------------------------


class ModelCache:
    """Kalıcı işçide (cli serve) yüklenen modeli istekler arasında tutar.

    GPU belleği yetsin diye aynı anda tek model tutulur: başka bir model istenince eskisi bırakılır.
    Kapalıyken (tek seferlik komutlar) her istek modeli yükler, iş bitince bırakır.
    """

    def __init__(self) -> None:
        self.enabled = False
        self._key: tuple | None = None
        self._value = None

    def has(self, key: tuple) -> bool:
        return self.enabled and self._value is not None and self._key == key

    def holds(self, value) -> bool:
        return self.enabled and value is not None and value is self._value

    def get(self, key: tuple, factory: Callable[[], object]):
        if not self.enabled:
            return factory()
        if self.has(key):
            return self._value
        self.release()
        value = factory()
        self._key, self._value = key, value
        return value

    def release(self) -> None:
        """Tutulan modeli bırakır (yerel dil modeli sunucusu kapanır, GPU belleği boşalır)."""
        value, self._key, self._value = self._value, None, None
        if value is None:
            return
        _close(value)
        del value
        import gc

        gc.collect()

    def done_with(self, value) -> None:
        """İş bitti: model önbellekte değilse bırakılır."""
        if not self.holds(value):
            _close(value)


def _close(value) -> None:
    close = getattr(value, "close", None)
    if close is not None:
        try:
            close()
        except Exception as exc:  # kapatma hatası işi bozmasın
            log.warning("Model kapatılamadı: %s", exc)


models = ModelCache()


# --- Sahne geçişleri ----------------------------------------------------------------


class ShotSearch:
    """Sahne geçişlerini arka planda arar: ffmpeg işlemcide çözerken Whisper ekran kartında çalışır."""

    def __init__(self, media_path: str | Path, settings: config.Settings):
        import threading

        self.result = None
        self.error: Exception | None = None
        self.fraction = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=(Path(media_path), settings.ffmpeg_path),
                                        name="sahne", daemon=True)
        self._thread.start()

    def _run(self, media_path: Path, ffmpeg_path: str) -> None:
        from . import shots
        from .media import find_ffmpeg

        try:
            self.result = shots.find(media_path, find_ffmpeg(ffmpeg_path), should_stop=self._stop.is_set,
                                     progress=lambda f: setattr(self, "fraction", f))
        except Exception as exc:  # sahne geçişi olmadan da altyazı çıkar
            self.error = exc
            log.warning("Sahne geçişleri bulunamadı: %s", exc)

    def stop(self) -> None:
        self._stop.set()

    def wait(self, progress: StageProgress = _noop):
        """Sonucu bekler (ShotChanges ya da None)."""
        while self._thread.is_alive():
            progress("transcribe", -1.0, f"Sahne geçişleri aranıyor (%{int(self.fraction * 100)})…")
            self._thread.join(0.5)
        return self.result


def snap_project_to_shots(project: Project, settings: config.Settings) -> int:
    """Projenin satırlarını kayıtlı sahne geçişlerine hizalar (değişen satır sayısı)."""
    return snap_to_shots(project.cues, project.shot_changes, SegmentRules.from_settings(settings),
                         project.frame_rate)


def find_shots(project: Project, settings: config.Settings, progress: StageProgress = _noop) -> int:
    """Projenin videosunda sahne geçişlerini arar ve projeye yazar (bulunan geçiş sayısı)."""
    from . import shots
    from .media import find_ffmpeg

    media_path = Path(project.media_path)
    if not media_path.is_file():
        raise FileNotFoundError(f"Video bulunamadı: {media_path}")
    progress("transcribe", 0.0, "Sahne geçişleri aranıyor…")
    result = shots.find(media_path, find_ffmpeg(settings.ffmpeg_path),
                        progress=lambda f: progress("transcribe", f, "Sahne geçişleri aranıyor…"))
    if result is None:
        raise ValueError("Dosyada görüntü yok; sahne geçişi aranamaz.")
    project.shot_changes, project.frame_rate = list(result.times), result.frame_rate
    progress("transcribe", 1.0, f"{len(result.times)} sahne geçişi bulundu")
    return len(result.times)


# --- Adımlar ----------------------------------------------------------------------


def download_media(
    url: str, settings: config.Settings, progress: StageProgress = _noop, audio_only: bool | None = None
) -> Path:
    from .download import download

    try:
        ffmpeg_dir = str(Path(media.find_ffmpeg(settings.ffmpeg_path).ffmpeg).parent)
    except media.FFmpegNotFoundError:
        ffmpeg_dir = None  # tek dosyalı biçimler yine de indirilebilir
    if audio_only is None:
        audio_only = not wants_video(settings)
    subtitle_lang = None
    if settings.use_existing_subs:
        subtitle_lang = settings.source_lang if settings.source_lang not in ("", "auto") else "auto"
    return download(
        url,
        settings.resolved_download_dir(),
        audio_only=audio_only,
        quality=settings.download_quality,
        ffmpeg_location=ffmpeg_dir,
        progress=lambda f, m: progress("download", f, m),
        subtitle_lang=subtitle_lang,
    )


def load_previous(path: str | Path | None, media_path: str | Path | None = None) -> Project | None:
    """Yeniden transkriptte sözlük ve video bilgisi korunsun diye eski proje (yoksa None).

    media_path verilirse aynı adlı başka bir videonun (ör. a.mp4 / a.mkv) projesi kullanılmaz; videosu
    artık yerinde olmayan proje, taşınmış bu video sayılır.
    """
    if not path or not Path(path).is_file():
        return None
    try:
        project = Project.load(path)
    except (OSError, ValueError, KeyError) as exc:
        log.warning("Önceki proje okunamadı (%s): %s", path, exc)
        return None
    if media_path and project.media_path:
        old = Path(project.media_path)
        if old.is_file() and old.resolve() != Path(media_path).resolve():
            log.warning("%s başka bir videonun projesi (%s); sözlüğü kullanılmadı.", path, old)
            return None
    return project


def backup_path(path: Path) -> Path:
    """Projenin saklanacak kopyası için boş ad: video.onceki.altyazi.json, video.onceki-2.altyazi.json…"""
    base = path.name.removesuffix(PROJECT_SUFFIX)
    n = 1
    while True:
        copy = path.with_name(f"{base}.onceki{'' if n == 1 else f'-{n}'}{PROJECT_SUFFIX}")
        if not copy.exists():
            return copy
        n += 1


class ProjectBackup:
    """Yeniden işlenen videonun eski projesi (elle yapılmış düzenlemelerle) kaybolmasın: yanına kopyalanır.

    Kopya, yeni proje yazılmadan hemen önce alınır (video.onceki.altyazi.json). İş sonunda proje
    eskisiyle aynı çıktıysa gereksizdir ve silinir.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.copy: Path | None = None

    def take(self) -> Path | None:
        import shutil

        if self.copy is not None or not self.path.is_file() or self.path.stat().st_size == 0:
            return self.copy
        copy = backup_path(self.path)
        shutil.copy2(self.path, copy)  # kopyalanamıyorsa eskisinin üzerine de yazılmaz
        self.copy = copy
        return copy

    def finish(self, project: Project) -> str:
        """Kopya gereksizse siler; kalan kopyanın yolu (yoksa boş)."""
        if self.copy is None:
            return ""
        try:
            same = Project.load(self.copy).to_dict() == project.to_dict()
        except (OSError, ValueError):
            same = False
        if same:
            self.copy.unlink(missing_ok=True)
            self.copy = None
            return ""
        log.info("Önceki proje saklandı: %s", self.copy)
        return str(self.copy)


def transcribe_media(
    media_path: str | Path,
    settings: config.Settings,
    progress: StageProgress = _noop,
    source_url: str = "",
    previous: Project | None = None,
) -> Project:
    from .download import existing_subtitle, load_media_info
    from .glossary import build_hotwords, merged, source_terms
    from .transcribe import transcribe

    info = load_media_info(media_path) or (previous.media_info if previous else {})
    source = settings.source_lang
    found_subs = existing_subtitle(media_path, info, None if source in ("", "auto") else source)
    if found_subs is not None and settings.use_existing_subs:
        from .importsub import SubtitleImportError, project_from_subtitles

        sub_path, sub_lang = found_subs
        try:
            project = project_from_subtitles(media_path, sub_path, sub_lang, previous, info)
        except SubtitleImportError as exc:
            log.warning("Hazır altyazı kullanılamadı, transkript çıkarılıyor: %s", exc)
        else:
            if source_url:
                project.source_url = source_url
            progress("transcribe", 1.0, f"Videonun hazır {languages.name_of(sub_lang)} altyazısı kullanıldı: "
                                        f"{len(project.cues)} satır (konuşma tanıma yapılmadı)")
            return project
    glossary = dict(previous.glossary) if previous else {}
    hotwords = build_hotwords(settings.hotwords, source_terms(merged(glossary)),
                              info if settings.use_media_info else None)
    if hotwords != settings.hotwords.strip():
        log.info("Konuşma tanıma ipuçları: %s", hotwords)
    language = None if source in ("", "auto") else source
    model_name, language = _pick_model(media_path, settings, language, progress)
    search = ShotSearch(media_path, settings) if settings.snap_to_shots else None
    try:
        result = _transcribe(media_path, settings, model_name, language, hotwords, progress)
        speakers = None
        if settings.diarize and result.words:
            speakers = _speakers_for_words(media_path, result.words, settings, progress)
        found = search.wait(progress) if search is not None else None
    finally:
        if search is not None:
            search.stop()
    rules = SegmentRules.from_settings(settings)
    cues = segment_words(result.words, result.language, rules, speakers)
    snapped = snap_to_shots(cues, found.times, rules, found.frame_rate) if found is not None else 0
    count = len({c.speaker for c in cues if c.speaker is not None})
    notes = [languages.name_of(result.language)]
    if speakers:
        notes.append(f"{count} konuşmacı")
    if snapped:
        notes.append(f"{snapped} satır sahne geçişine hizalandı")
    project = Project(
        media_path=str(Path(media_path).resolve()),
        source_url=source_url or str(info.get("url") or "") or (previous.source_url if previous else ""),
        language=result.language,
        duration=result.duration,
        whisper_model=result.model,
        cues=cues,
        media_info=info,
        glossary=glossary,
        suspects=list(result.suspects),
        shot_changes=list(found.times) if found is not None else [],
        frame_rate=found.frame_rate if found is not None else 0.0,
    )
    if project.suspects and settings.classify_suspects:
        unlikely = score_suspects(project, settings, progress)
        if unlikely:
            notes.append(f"{unlikely} olası atlanmış konuşma müzik ya da efekt sayıldı")
    progress("transcribe", 1.0, f"{len(cues)} altyazı satırı oluşturuldu ({', '.join(notes)})")
    return project


def score_suspects(project: Project, settings: config.Settings, progress: StageProgress = _noop) -> int:
    """Olası atlanmış konuşma bölgelerini ses sınıflandırıcıyla puanlar; konuşma sayılmayanların sayısı.

    Başarısız olursa (indirilemedi, sınıflandırılamadı) bölgeler puansız kalır: hepsi gösterilir.
    """
    from . import audiotag

    if not project.suspects:
        project.suspect_scores = []
        return 0
    models_dir = settings.resolved_models_dir()
    if not audiotag.model_ready(models_dir):
        progress("transcribe", -1.0, f"Ses sınıflandırma modeli indiriliyor ({audiotag.DOWNLOAD_SIZE}, bir kerelik)…")
    else:
        progress("transcribe", -1.0, "Olası atlanmış konuşmalar sınıflandırılıyor…")
    try:
        scores = audiotag.score_spans(project.media_path, project.suspects, models_dir)
    except Exception as exc:  # isteğe bağlı bir ayıklama; transkripti bozmasın
        log.warning("Olası atlanmış konuşmalar sınıflandırılamadı: %s", exc)
        project.suspect_scores = []
        return 0
    project.suspect_scores = scores
    unlikely = sum(1 for s in scores if not audiotag.likely(s))
    log.info("Olası atlanmış konuşma: %d bölgeden %d tanesi müzik, efekt ya da kahkaha sayıldı.",
             len(scores), unlikely)
    return unlikely


def _transcribe(media_path, settings: config.Settings, model_name: str, language: str | None, hotwords: str,
                progress: StageProgress):
    from .transcribe import transcribe

    return transcribe(
        media_path,
        model_name=model_name,
        language=language,
        device=settings.device,
        hotwords=hotwords,
        models_dir=settings.resolved_models_dir(),
        progress=lambda f, m: progress("transcribe", f, m),
        batched=settings.whisper_batched,
        batch_size=settings.whisper_batch_size,
        snap=settings.snap_to_speech,
        level=settings.level_quiet_speech,
        chunk_length=settings.whisper_chunk_length,
        repair=settings.repair_gaps,
        loud=settings.repair_loud,
    )


def _pick_model(media_path, settings: config.Settings, language: str | None,
                progress: StageProgress) -> tuple[str, str | None]:
    """Dile özel model seçildiyse (ör. Türkçe → Bitig) videonun diline göre modeli seçer.

    Dil otomatikse önce ana modelle dil bulunur (birkaç saniye); yalnızca dile özel model ayarlıysa.
    """
    from . import whisper_models
    from .transcribe import detect_language

    chosen = {k: v for k, v in (settings.language_models or {}).items() if v and v != settings.whisper_model}
    if not chosen:
        return settings.whisper_model, language
    if language is None:
        progress("transcribe", -1.0, "Videonun dili bulunuyor…")
        try:
            language, prob = detect_language(Path(media_path), settings.whisper_model, settings.device,
                                             settings.resolved_models_dir())
        except Exception as exc:  # dil bulunamazsa ana modelle devam
            log.warning("Dil bulunamadı (%s); ana model kullanılıyor.", exc)
            return settings.whisper_model, None
        log.info("Videonun dili: %s (%%%.0f)", language, prob * 100)
        if prob < 0.5:
            return settings.whisper_model, None
    model = whisper_models.model_for_language(settings, language)
    if model != settings.whisper_model:
        progress("transcribe", -1.0, f"{languages.name_of(language)} video: {model} modeli kullanılıyor")
    return model, language


def retranscribe_range(project: Project, start: float, end: float, settings: config.Settings,
                       model_name: str = "", progress: StageProgress = _noop) -> dict:
    """Projede bir zaman aralığını VAD'sız yeniden çözer; projeyi değiştirmez, yeni satırları döndürür.

    VAD'ın konuşma saymadığı bağırma, kısık ya da kısa sözler için: seçilen aralığın tamamı çözülür.
    Sonuç apply_retranscription ile uygulanır (arayüz önce satırların değişmediğini denetler).
    """
    from . import whisper_models
    from .glossary import build_hotwords, merged, source_terms
    from .transcribe import Transcriber

    if end - start < 0.2:
        raise ValueError("Aralık çok kısa.")
    media_path = Path(project.media_path)
    if not media_path.is_file():
        raise FileNotFoundError(f"Video bulunamadı: {media_path}")
    model_name = model_name or whisper_models.model_for_language(settings, project.language or None)
    models_dir = settings.resolved_models_dir()
    key = ("whisper", model_name, settings.device, str(models_dir), settings.whisper_batch_size,
           settings.whisper_chunk_length)
    if not models.has(key):
        progress("transcribe", -1.0, f"{model_name} modeli yükleniyor…")
    transcriber = models.get(key, lambda: Transcriber(
        model_name, settings.device, models_dir, batch_size=settings.whisper_batch_size,
        chunk_length=settings.whisper_chunk_length, snap=False, level=False, repair=False, loud=False))
    progress("transcribe", -1.0, "Aralık çözülüyor…")
    a, b = max(0.0, start - 0.2), end + 0.2
    clip = _range_audio(media_path, a, b)
    hotwords = build_hotwords(settings.hotwords, source_terms(merged(project.glossary)), None)
    try:
        words = transcriber.transcribe_clip(clip, project.language or None, hotwords)
    except Exception:
        if models.holds(transcriber):
            models.release()  # bozulmuş olabilir; sonraki istek yeniden yükler
        raise
    for w in words:
        w.start, w.end = round(w.start + a, 3), round(w.end + a, 3)
    words = [w for w in words if start - 0.3 <= (w.start + w.end) / 2 <= end + 0.3]
    rules = SegmentRules.from_settings(settings)
    cues = segment_words(words, project.language or None, rules) if words else []
    rows = project.rows_in_range(start, end)
    if cues and settings.snap_to_shots and project.shot_changes:
        others = [c for i, c in enumerate(project.cues) if i not in set(rows)]
        floor = max((c.end for c in others if c.start < cues[0].start), default=0.0) + rules.min_gap
        ceiling = min((c.start for c in others if c.start > cues[-1].start), default=math.inf) - rules.min_gap
        snap_to_shots(cues, project.shot_changes, rules, project.frame_rate, floor, ceiling)
    progress("transcribe", 1.0, f"Aralıkta {len(cues)} satır bulundu")
    return {
        "start": round(start, 3),
        "end": round(end, 3),
        "model": model_name,
        "rows": rows,
        "old_texts": [project.cues[i].text for i in rows],
        "cues": [c.to_dict() for c in cues],
    }


def _range_audio(media_path: Path, start: float, end: float):
    """Aralığın sesi; yalnızca o bölüm çözülür, olmazsa dosyanın tamamından kesilir."""
    from .transcribe import SAMPLE_RATE, decode_audio, decode_range

    try:
        return decode_range(media_path, start, end)
    except Exception as exc:
        log.warning("Aralık doğrudan çözülemedi (%s); dosyanın tamamı çözülüyor.", exc)
        audio = decode_audio(media_path)
        return audio[int(start * SAMPLE_RATE): int(end * SAMPLE_RATE)]


def apply_retranscription(project: Project, result: dict) -> tuple[int, int]:
    """retranscribe_range sonucunu uygular: (ilk satır, yeni satır sayısı)."""
    from .models import Cue

    cues = [Cue.from_dict(c) for c in result.get("cues", [])]
    return project.replace_range(float(result["start"]), float(result["end"]), cues)


def diarize_media(media_path: str | Path, settings: config.Settings, progress: StageProgress = _noop):
    """Konuşma dönemleri (başlangıç, bitiş, konuşmacı)."""
    from .diarize import SAMPLE_RATE, diarize_audio, ensure_models, models_ready
    from .transcribe import decode_audio

    models_dir = settings.resolved_models_dir()
    if not models_ready(models_dir):
        progress("transcribe", -1, "Konuşmacı ayrımı modeli indiriliyor (~36 MB)…")
        ensure_models(models_dir)
    progress("transcribe", -1, "Konuşmacılar ayrılıyor…")
    audio = decode_audio(str(media_path), sampling_rate=SAMPLE_RATE)
    return diarize_audio(audio, models_dir, num_speakers=settings.num_speakers,
                         progress=lambda f, m: progress("transcribe", f, m))


def _speakers_for_words(media_path, words, settings: config.Settings, progress: StageProgress):
    from .diarize import assign_speakers

    try:
        turns = diarize_media(media_path, settings, progress)
    except Exception as exc:  # ayrım olmadan da transkript kullanılabilir
        log.warning("Konuşmacı ayrımı yapılamadı: %s", exc)
        progress("transcribe", -1, f"Konuşmacı ayrımı yapılamadı, konuşmacısız devam ediliyor: {exc}")
        return None
    return assign_speakers(words, turns) if turns else None


def label_speakers(project: Project, settings: config.Settings, progress: StageProgress = _noop) -> int:
    """Var olan projenin satırlarını bölmeden konuşmacılarla etiketler (sonradan ayrım)."""
    from .diarize import label_cues

    turns = diarize_media(project.media_path, settings, progress)
    count = label_cues(project.cues, turns)
    found = project.speaker_count()
    progress("transcribe", 1.0, f"{count} satır etiketlendi, {found} konuşmacı")
    return found


def real_targets(project: Project, settings: config.Settings) -> list[str]:
    """Kaynak dille aynı olmayan, tekrarsız hedef diller."""
    seen: list[str] = []
    for code in settings.target_langs:
        lang = languages.get(code)
        norm = lang.code if lang else code
        if not languages.same_language(norm, project.language) and norm not in seen:
            seen.append(norm)
    return seen


def translate_targets(
    project: Project, settings: config.Settings, progress: StageProgress = _noop, *, force: bool = False
) -> dict[str, int]:
    from .translate import make_translator, translate_project

    targets = real_targets(project, settings)
    if not targets:
        progress("translate", 1.0, "Hedef dil kaynakla aynı; çeviri gerekmiyor")
        return {}
    if not project.cues:
        progress("translate", 1.0, "Çevrilecek satır yok")
        return {}
    progress("translate", -1.0, "Çeviri motoru hazırlanıyor…")
    import gc

    gc.collect()  # transkriptten kalan Whisper modeli GPU belleğini yerel dil modeline bıraksın
    translator = _configured(make_translator(settings), project, settings)
    counts: dict[str, int] = {}
    try:
        for n, tgt in enumerate(targets):
            name = languages.name_of(tgt)

            def report(fraction: float, n=n, name=name) -> None:
                progress("translate", (n + max(0.0, fraction)) / len(targets), f"{name} çeviriliyor…")

            report(0.0)
            counts[tgt] = translate_project(project, tgt, translator, progress=report, force=force,
                                            phrase_aware=settings.phrase_breaks)
    finally:
        close = getattr(translator, "close", None)
        if close is not None:
            close()
    progress("translate", 1.0, "Çeviri tamamlandı")
    return counts


def _configured(translator, project: Project, settings: config.Settings):
    configure = getattr(translator, "configure", None)
    if configure is not None:  # DeepL ve yerel dil modeli bağlam ve sözlük kullanabilir
        from .glossary import media_context, merged

        configure(context=media_context(project.media_info) if settings.use_media_info else "",
                  glossary=merged(project.glossary))
    return translator


def line_alternatives(
    project: Project, row: int, tgt: str, settings: config.Settings, count: int = 3,
    progress: StageProgress = _noop,
) -> dict:
    """Bir satırın birimi için taze ve alternatif çeviriler (önbelleğe bakılmaz, proje değişmez)."""
    from .translate import make_translator
    from .translate.base import translation_alternatives

    lang = languages.get(tgt)
    tgt = lang.code if lang else tgt
    # Çevrimdışı motorlar kalıcı işçide yüklü kalır; DeepL'i her seferinde kurmak zaten ucuz.
    model = {"nllb": settings.nllb_model, "llm": settings.llm_model}.get(settings.engine)
    key = ("translator", settings.engine, model, settings.device, str(settings.resolved_models_dir()))
    if not models.has(key):
        progress("translate", -1.0, "Çeviri motoru hazırlanıyor…")
    if model:
        translator = models.get(key, lambda: make_translator(settings))
    else:
        translator = make_translator(settings)
    try:
        _configured(translator, project, settings)
        progress("translate", -1.0, "Alternatif çeviriler hazırlanıyor…")
        result = translation_alternatives(project, row, tgt, translator, count)
    except Exception:
        if models.holds(translator):
            models.release()  # sunucu çökmüş olabilir; sonraki istek yeniden başlatır
        raise
    finally:
        models.done_with(translator)
    result["lang"] = tgt
    result["engine"] = translator.name
    progress("translate", 1.0, "Hazır")
    return result


def shorten_translations(
    project: Project, tgt: str, settings: config.Settings, rows: set[int] | None = None,
    progress: StageProgress = _noop,
) -> dict:
    """Okuma hızını ya da satır sınırını aşan çevirilerin kısaltılmış önerileri (proje değişmez).

    Çeviri motoru ne olursa olsun yerel dil modeli kullanılır (DeepL ve NLLB yeniden yazamaz).
    Her öneri: {"unit", "source", "old", "new", "rows": {satır: metin}, "limit", "fits", "redistributed"}.
    """
    from concurrent.futures import ThreadPoolExecutor

    from . import shorten
    from .glossary import merged
    from .translate import make_translator
    from .translate.llm import PREPARE_HINT, model_ready, server_exe

    lang = languages.get(tgt)
    tgt = lang.code if lang else tgt
    rules = SegmentRules.from_settings(settings)
    jobs = shorten.jobs_for(project, tgt, rules, rows)
    result = {"lang": tgt, "checked": len(jobs), "items": []}
    if not jobs:
        progress("translate", 1.0, "Kısaltılacak çeviri yok")
        return result

    items: list[dict | None] = [None] * len(jobs)
    llm_jobs: list[int] = []
    for k, job in enumerate(jobs):
        # Birim toplamda sığıyor ama satırlara kötü dağılmışsa yeniden dağıtmak yeter.
        if len(job.old) <= sum(job.budgets):
            spread = shorten.spread(job, job.old, tgt)
            if shorten.fits(project, spread, rules, tgt):
                items[k] = {"new": job.old, "rows": spread, "fits": True, "redistributed": True,
                            "limit": sum(job.budgets)}
                continue
        llm_jobs.append(k)

    if llm_jobs:
        models_dir = settings.resolved_models_dir()
        if server_exe(models_dir) is None or not model_ready(models_dir, settings.llm_model):
            raise ValueError("Çeviri kısaltma yerel dil modeliyle yapılır. " + PREPARE_HINT)
        llm_settings = dataclasses.replace(settings, engine="llm")
        key = ("translator", "llm", settings.llm_model, settings.device, str(models_dir))
        if not models.has(key):
            progress("translate", -1.0, "Yerel dil modeli hazırlanıyor…")
        translator = models.get(key, lambda: make_translator(llm_settings))
        inner = getattr(translator, "inner", translator)
        glossary = merged(project.glossary).get(tgt, {})
        done = 0

        def work(k: int) -> None:
            nonlocal done
            job = jobs[k]
            terms = shorten.required_terms(job, glossary, project.language, tgt)
            best = None
            current = job.old
            for _round in range(2):  # sığmazsa en kısa sonuç bir kez daha kısaltılır
                candidates = inner.shorten(job.source, current, project.language, tgt, job.limit,
                                           before=job.before, after=job.after)
                choice = shorten.pick(job, candidates + ([best] if best else []), terms, tgt)
                if choice is None or choice == best:
                    break
                best = choice
                if len(best) <= job.limit:
                    break
                current = best
            if best is not None:
                spread = shorten.spread(job, best, tgt)
                items[k] = {"new": best, "rows": spread, "fits": shorten.fits(project, spread, rules, tgt),
                            "redistributed": False}
            done += 1
            progress("translate", done / len(llm_jobs), f"Çeviriler kısaltılıyor ({done}/{len(llm_jobs)})…")

        try:
            _configured(translator, project, settings)
            progress("translate", 0.0, f"Çeviriler kısaltılıyor (0/{len(llm_jobs)})…")
            # Her istek kendi içinde birkaç örnek ister; iki birim aynı anda sunucu yuvalarını doldurur.
            with ThreadPoolExecutor(max_workers=2) as pool:
                list(pool.map(work, llm_jobs))
        except Exception:
            if models.holds(translator):
                models.release()
            raise
        finally:
            models.done_with(translator)
        result["engine"] = inner.name

    for job, item in zip(jobs, items):
        if item is not None:
            result["items"].append({"unit": job.unit, "source": job.source, "old": job.old,
                                    "limit": job.limit, **item})
    progress("translate", 1.0, f"{len(result['items'])} çeviri için kısaltma önerildi")
    return result


def _safe_output(path: Path, media_path: Path) -> Path:
    if path.resolve() == media_path.resolve():
        return path.with_name(f"{path.stem}-yeni{path.suffix}")
    return path


def subtitle_tracks(project: Project, settings: config.Settings) -> list[tuple[str, list[Entry]]]:
    """Dışa aktarılacak altyazılar: önce hedef diller, sonra (istenirse) kaynak dil."""
    tracks: list[tuple[str, list[Entry]]] = []
    marks = speaker_prefixes(project.cues, settings.speaker_style, project.speaker_name)
    for tgt in real_targets(project, settings):
        track = project.translations.get(tgt)
        if track is None or not any(t.strip() for t in track.texts):
            raise ValueError(f"{languages.name_of(tgt)} çevirisi yok; önce çeviri adımını çalıştırın.")
        stale = len(project.stale_indices(tgt))
        if stale:
            log.warning("%s: %d satırın çevirisi güncel değil.", tgt, stale)
        tracks.append((tgt, build_entries(project.cues, track.texts, marks)))
    if settings.include_source_subs or not tracks:
        tracks.append((project.language, build_entries(project.cues, prefixes=marks)))
    return tracks


def burn_entries(project: Project, settings: config.Settings, lang: str):
    """Yakılacak dilin kayıtları ve kelime vurguları; kaynak dilde gerçek kelime zamanları kullanılır."""
    prefixes = speaker_prefixes(project.cues, settings.speaker_style, project.speaker_name)
    track = project.translations.get(lang)
    if languages.same_language(lang, project.language) or track is None:
        return build_marked_entries(project.cues, prefixes=prefixes, lang=project.language)
    return build_marked_entries(project.cues, track.texts, prefixes, lang)


@dataclass
class ExportTrack:
    """Dışa aktarılacak bir altyazı: tek dilli (entries) ya da çift dilli (bilingual: çeviri + orijinal)."""

    lang: str
    entries: list[Entry]
    bilingual: list[BiEntry] | None = None
    source: str = ""

    @property
    def tag(self) -> str:  # dosya adındaki dil: video.tr.srt, çift dilli video.tr+ja.srt
        return f"{self.lang}+{self.source}" if self.bilingual is not None else self.lang

    @property
    def title(self) -> str:
        name = languages.name_of(self.lang)
        return f"{name} + {languages.name_of(self.source)}" if self.bilingual is not None else name


def export_tracks(project: Project, settings: config.Settings) -> list[ExportTrack]:
    """subtitle_tracks; çift dilli seçiliyse hedef diller orijinalle birlikte."""
    tracks = [ExportTrack(lang, entries) for lang, entries in subtitle_tracks(project, settings)]
    if settings.bilingual:
        prefixes = speaker_prefixes(project.cues, settings.speaker_style, project.speaker_name)
        for track in tracks:
            if not languages.same_language(track.lang, project.language):
                track.bilingual = build_bilingual_entries(project.cues, project.translations[track.lang].texts,
                                                          prefixes)
                track.source = project.language
    return tracks


def _video_size(media_path: Path, settings: config.Settings) -> tuple[int, int]:
    """ASS dosyası için video boyutu; okunamazsa 1920×1080."""
    try:
        info = media.probe(media_path)
        return info.width or 1920, info.height or 1080
    except Exception as exc:
        log.warning("Video boyutu okunamadı (%s); ASS 1920×1080 için yazılıyor.", exc)
        return 1920, 1080


def _write_ass(path: Path, track: ExportTrack, project: Project, settings: config.Settings, rules: SegmentRules,
               width: int, height: int) -> Path:
    style = BurnStyle.from_settings(settings)
    if track.bilingual is not None:
        return write_bilingual_ass(path, track.bilingual, track.lang, track.source, rules, width, height, style)
    entries, marks = burn_entries(project, settings, track.lang) if style.highlight else (track.entries, None)
    return write_burn_ass(path, entries, track.lang, rules, width, height, style, marks)


def export_project(project: Project, settings: config.Settings, progress: StageProgress = _noop) -> list[Path]:
    outputs = [o for o in settings.outputs if o in config.OUTPUT_KINDS]
    if not outputs:
        raise ValueError("Hiçbir çıktı türü seçilmedi.")
    if not project.cues:
        raise ValueError("Altyazı satırı yok: videoda konuşma bulunamamış olabilir.")
    media_path = Path(project.media_path)
    out_dir = output_dir_for(media_path, settings)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = media_path.stem
    rules = SegmentRules.from_settings(settings)
    tracks = export_tracks(project, settings)
    written: list[Path] = []
    info = None
    if {"soft", "hard"} & set(outputs):
        if not media_path.is_file():
            raise FileNotFoundError(f"Video dosyası bulunamadı: {media_path}")
        info = media.probe(media_path)
        if "hard" in outputs and not info.has_video:
            if outputs == ["hard"]:
                raise ValueError("Altyazıyı yakmak için görüntü gerekli; bu dosyada yalnızca ses var.")
            log.warning("Dosyada görüntü yok; yakılmış video atlandı, öteki çıktılar yazılıyor.")
            outputs = [o for o in outputs if o != "hard"]

    progress("export", 0.0, "Altyazı dosyaları yazılıyor…")
    for track in tracks:
        for kind in ("srt", "vtt"):
            if kind not in outputs:
                continue
            path = out_dir / f"{stem}.{track.tag}.{kind}"
            if track.bilingual is not None:
                written.append(write_bilingual_text(path, track.bilingual, track.lang, track.source, rules, kind))
            else:
                written.append((write_srt if kind == "srt" else write_vtt)(path, track.entries, track.lang, rules))
    if "ass" in outputs:
        width, height = _video_size(media_path, settings) if media_path.is_file() else (1920, 1080)
        for track in tracks:
            written.append(_write_ass(out_dir / f"{stem}.{track.tag}.ass", track, project, settings, rules,
                                      width, height))

    if info is not None:
        paths = media.find_ffmpeg(settings.ffmpeg_path)
        with tempfile.TemporaryDirectory(prefix="otoaltyazi-") as tmp_name:
            tmp = Path(tmp_name)
            if "soft" in outputs:
                sub_tracks = []
                for n, track in enumerate(tracks):
                    srt = tmp / f"iz{n}.srt"
                    if track.bilingual is not None:
                        write_bilingual_text(srt, track.bilingual, track.lang, track.source, rules, "srt")
                    else:
                        write_srt(srt, track.entries, track.lang, rules)
                    sub_tracks.append(media.SubtitleTrack(srt, track.lang, track.title))
                container = media.soft_container_for(info, settings.soft_container)
                out = _safe_output(out_dir / f"{stem}.altyazili.{container}", media_path)
                written.append(media.mux_soft_subtitles(
                    info, sub_tracks, out, container, paths=paths,
                    progress=lambda f: progress("export", f, "Altyazılar videoya gömülüyor…"),
                ))
            if "hard" in outputs:
                by_lang = {t.lang: t for t in tracks}
                burn_langs = [languages.get(c).code if languages.get(c) else c for c in settings.hard_langs]
                burn_langs = [c for c in burn_langs if c in by_lang] or [tracks[0].lang]
                for n, lang in enumerate(burn_langs):
                    track = by_lang[lang]
                    ass = _write_ass(tmp / f"yakma{n}.ass", track, project, settings, rules, info.width, info.height)
                    out = _safe_output(out_dir / f"{stem}.{track.tag}.yakilmis.mp4", media_path)
                    written.append(media.burn_subtitles(
                        info, ass, out, paths=paths,
                        progress=lambda f, name=track.title: progress("export", f, f"{name} altyazı videoya yakılıyor…"),
                    ))
    progress("export", 1.0, f"{len(written)} dosya yazıldı")
    return written


def burn_preview(
    project: Project, settings: config.Settings, lang: str, seconds: float, output: Path, *,
    info: media.MediaInfo | None = None, paths: media.FFmpegPaths | None = None,
) -> Path:
    """Yakılmış videonun o anki karesini, dışa aktarmayla aynı ASS ve ffmpeg filtresiyle PNG olarak üretir.

    Projenin bellekteki (kaydedilmemiş) hâli kullanılır; lang kaynak dilse orijinal metin yakılır.
    """
    paths = paths or media.find_ffmpeg(settings.ffmpeg_path)
    info = info or media.probe(project.media_path)
    track = project.translations.get(lang)
    if languages.same_language(lang, project.language) or track is None:
        lang = project.language
        preview = ExportTrack(lang, [])
    elif settings.bilingual:
        prefixes = speaker_prefixes(project.cues, settings.speaker_style, project.speaker_name)
        preview = ExportTrack(lang, [], build_bilingual_entries(project.cues, track.texts, prefixes), project.language)
    else:
        preview = ExportTrack(lang, [])
    if preview.bilingual is None:
        preview.entries = burn_entries(project, settings, lang)[0]
    rules = SegmentRules.from_settings(settings)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    ass = _write_ass(output.with_suffix(".ass"), preview, project, settings, rules, info.width, info.height)
    return media.render_preview_frame(info, ass, seconds, output, paths=paths)


def run_all(
    source: str,
    settings: config.Settings,
    progress: StageProgress = _noop,
    *,
    project_path: str | Path | None = None,
    audio_only: bool | None = None,
    on_backup: Callable[[str], None] | None = None,
) -> tuple[Project, list[Path], Path]:
    """Tam akış. (proje, yazılan dosyalar, proje dosyası yolu) döndürür.

    Aynı videonun eski projesi varsa kopyası saklanır; yolu on_backup ile bildirilir.
    """
    from .download import is_url

    source_url = ""
    if is_url(source):
        source_url = source.strip()
        media_path = download_media(source_url, settings, progress, audio_only)
    else:
        media_path = Path(source)
        if not media_path.is_file():
            raise FileNotFoundError(f"Dosya bulunamadı: {media_path}")
    path = Path(project_path) if project_path else default_project_path(media_path, settings)
    project = transcribe_media(media_path, settings, progress, source_url, previous=load_previous(path, media_path))
    backup = ProjectBackup(path)
    backup.take()
    project.save(path)
    translate_targets(project, settings, progress)
    project.save(path)
    kept = backup.finish(project)
    if kept and on_backup is not None:
        on_backup(kept)
    written = export_project(project, settings, progress)
    return project, written, path
