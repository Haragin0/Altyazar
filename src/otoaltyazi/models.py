"""Veri modeli: kelimeler, altyazı satırları, çeviri izleri ve proje dosyası."""

from __future__ import annotations

import json
import os
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_SUFFIX = ".altyazi.json"
FORMAT_VERSION = 1
MIN_VISIBLE = 0.3  # kaydırırken videonun başında kırpılan satırın en az kalacağı süre (sn)
BROKEN_PROJECT = "Dosya bozuk ya da bir altyazı projesi değil."


@dataclass
class Word:
    start: float
    end: float
    text: str  # Whisper'ın verdiği haliyle (boşluklu dillerde baştaki boşluk dahil)
    prob: float = 1.0

    def to_list(self) -> list:
        return [round(self.start, 3), round(self.end, 3), self.text, round(self.prob, 3)]

    @classmethod
    def from_list(cls, data: list) -> Word:
        return cls(float(data[0]), float(data[1]), str(data[2]), float(data[3]) if len(data) > 3 else 1.0)


@dataclass
class Cue:
    start: float
    end: float
    text: str  # tek satır; satır kırma dışa aktarımda yapılır
    words: list[Word] = field(default_factory=list)
    speaker: int | None = None  # konuşmacı ayrımı yapıldıysa 0'dan başlayan konuşmacı numarası

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)

    def to_dict(self) -> dict:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
            "words": [w.to_list() for w in self.words],
            **({"speaker": self.speaker} if self.speaker is not None else {}),
        }

    @classmethod
    def from_dict(cls, data: dict) -> Cue:
        return cls(
            float(data["start"]),
            float(data["end"]),
            str(data.get("text", "")),
            [Word.from_list(w) for w in data.get("words", [])],
            int(data["speaker"]) if data.get("speaker") is not None else None,
        )


@dataclass
class TranslationTrack:
    engine: str = ""
    texts: list[str] = field(default_factory=list)  # satırlarla birebir hizalı
    sources: list[str] = field(default_factory=list)  # çeviri anındaki kaynak metin (güncellik kontrolü)

    def to_dict(self) -> dict:
        return {"engine": self.engine, "texts": self.texts, "sources": self.sources}

    @classmethod
    def from_dict(cls, data: dict) -> TranslationTrack:
        return cls(str(data.get("engine", "")), list(data.get("texts", [])), list(data.get("sources", [])))


@dataclass
class Project:
    media_path: str = ""
    source_url: str = ""
    language: str = ""  # kaynak dil (Whisper kodu)
    duration: float = 0.0
    whisper_model: str = ""
    cues: list[Cue] = field(default_factory=list)
    translations: dict[str, TranslationTrack] = field(default_factory=dict)
    # Linkten indirilen videonun başlık, açıklama, etiket vb. bilgileri (yoksa boş).
    media_info: dict = field(default_factory=dict)
    # Proje sözlüğü: hedef dil → {kaynak terim: karşılığı}. Karşılık terimin kendisiyse "çevirme" demektir.
    glossary: dict[str, dict[str, str]] = field(default_factory=dict)
    # Konuşmacı adları (numara sırasıyla); boşsa "Konuşmacı 1", "Konuşmacı 2"… kullanılır.
    speaker_names: list[str] = field(default_factory=list)
    # Olası atlanmış konuşma: transkriptte kelimesiz kalan konuşma ya da yüksek sesli bölgeler (sn).
    suspects: list[tuple[float, float]] = field(default_factory=list)
    # Bölgelerin ses sınıflandırıcıdan konuşma puanı (suspects ile hizalı); boşsa puanlanmamış.
    suspect_scores: list[float] = field(default_factory=list)
    # Sahne geçişleri (yeni çekimin ilk karesi, sn) ve videonun kare hızı; aranmadıysa boş / 0.
    shot_changes: list[float] = field(default_factory=list)
    frame_rate: float = 0.0

    # --- Kaydetme / açma ---------------------------------------------------

    def to_dict(self) -> dict:
        data = {
            "format_version": FORMAT_VERSION,
            "media_path": self.media_path,
            "source_url": self.source_url,
            "language": self.language,
            "duration": round(self.duration, 3),
            "whisper_model": self.whisper_model,
            "cues": [c.to_dict() for c in self.cues],
            "translations": {lang: t.to_dict() for lang, t in self.translations.items()},
        }
        if self.media_info:
            data["media_info"] = self.media_info
        if any(self.glossary.values()):
            data["glossary"] = {lang: entries for lang, entries in self.glossary.items() if entries}
        if self.speaker_names:
            data["speaker_names"] = list(self.speaker_names)
        if self.suspects:
            data["suspects"] = [[round(a, 2), round(b, 2)] for a, b in self.suspects]
        if self.suspect_scores and len(self.suspect_scores) == len(self.suspects):
            data["suspect_scores"] = [round(s, 3) for s in self.suspect_scores]
        if self.shot_changes:
            data["shot_changes"] = [round(t, 3) for t in self.shot_changes]
        if self.frame_rate:
            data["frame_rate"] = round(self.frame_rate, 3)
        return data

    @classmethod
    def from_dict(cls, data: dict) -> Project:
        """Bozuk ya da başka bir JSON verilirse ValueError (Türkçe açıklamayla)."""
        if not isinstance(data, dict) or "cues" not in data:
            raise ValueError(BROKEN_PROJECT)
        try:
            version = int(data.get("format_version", 1))
            if version <= FORMAT_VERSION:
                return cls._from_dict(data)
        except (TypeError, ValueError, AttributeError, KeyError, IndexError) as exc:
            raise ValueError(f"{BROKEN_PROJECT} ({exc})") from exc
        raise ValueError(f"Proje dosyası daha yeni bir sürümle kaydedilmiş (biçim {version}).")

    @classmethod
    def _from_dict(cls, data: dict) -> Project:
        project = cls(
            media_path=str(data.get("media_path", "")),
            source_url=str(data.get("source_url", "")),
            language=str(data.get("language", "")),
            duration=float(data.get("duration", 0.0)),
            whisper_model=str(data.get("whisper_model", "")),
            cues=[Cue.from_dict(c) for c in data.get("cues", [])],
            translations={
                lang: TranslationTrack.from_dict(t) for lang, t in data.get("translations", {}).items()
            },
            media_info=dict(data.get("media_info") or {}),
            glossary={
                str(lang): {str(k): str(v) for k, v in (entries or {}).items()}
                for lang, entries in (data.get("glossary") or {}).items()
            },
            speaker_names=[str(n) for n in data.get("speaker_names") or []],
            suspects=[(float(a), float(b)) for a, b in data.get("suspects") or []],
            suspect_scores=[float(s) for s in data.get("suspect_scores") or []],
            shot_changes=[float(t) for t in data.get("shot_changes") or []],
            frame_rate=float(data.get("frame_rate") or 0.0),
        )
        for lang in project.translations:
            project.ensure_track(lang)
        return project

    def save(self, path: str | Path) -> None:
        """Projeyi atomik kaydeder; oluşturulan dosya salt okunur bırakılmaz."""
        path = Path(path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=1).encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            # Windows'ta mevcut hedef salt okunursa os.replace başarısız olabilir.
            if path.exists() and not (path.stat().st_mode & stat.S_IWRITE):
                path.chmod(path.stat().st_mode | stat.S_IWRITE)
            tmp.chmod(tmp.stat().st_mode | stat.S_IWRITE)
            os.replace(tmp, path)
            path.chmod(path.stat().st_mode | stat.S_IWRITE)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise OSError(f"Proje kaydedilemedi: '{path}'. Klasör iznini ve dosyanın başka bir programda açık olup olmadığını kontrol edin. ({exc})") from exc

    @classmethod
    def load(cls, path: str | Path) -> Project:
        raw = Path(path).read_bytes()
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:  # yarım kalmış ya da başka türde dosya
            raise ValueError(f"{BROKEN_PROJECT} ({exc})") from exc
        return cls.from_dict(data)

    @staticmethod
    def default_path_for(media_path: str | Path) -> Path:
        media = Path(media_path)
        return media.with_name(media.stem + PROJECT_SUFFIX)

    # --- Konuşmacılar ------------------------------------------------------

    def speaker_count(self) -> int:
        used = [c.speaker for c in self.cues if c.speaker is not None]
        return max(used) + 1 if used else 0

    def speaker_name(self, speaker: int | None) -> str:
        if speaker is None:
            return ""
        if 0 <= speaker < len(self.speaker_names) and self.speaker_names[speaker].strip():
            return self.speaker_names[speaker].strip()
        return f"Konuşmacı {speaker + 1}"

    # --- Çeviri izleri -----------------------------------------------------

    def ensure_track(self, lang: str) -> TranslationTrack:
        """Dil için çeviri izini döndürür; satır sayısına göre uzatır/kısaltır."""
        track = self.translations.setdefault(lang, TranslationTrack())
        n = len(self.cues)
        for attr in ("texts", "sources"):
            values = getattr(track, attr)
            if len(values) < n:
                values.extend([""] * (n - len(values)))
            elif len(values) > n:
                del values[n:]
        return track

    def stale_indices(self, lang: str) -> list[int]:
        """Kaynağı çeviriden sonra değişmiş ya da hiç çevrilmemiş satırlar."""
        track = self.ensure_track(lang)
        return [
            i
            for i, cue in enumerate(self.cues)
            if cue.text.strip() and (track.sources[i] != cue.text or not track.texts[i].strip())
        ]

    def mark_terms_for_retranslation(self, lang: str, terms: list[str]) -> int:
        """Bu terimleri içeren satırların çevirisini güncel değil sayar; sonraki çeviri yalnızca onları yeniler."""
        from .glossary import contains_term

        track = self.translations.get(lang)
        if track is None or not terms:
            return 0
        self.ensure_track(lang)
        marked = 0
        for i, cue in enumerate(self.cues):
            if track.sources[i] and any(contains_term(cue.text, term, self.language) for term in terms):
                track.sources[i] = ""
                marked += 1
        return marked

    # --- Olası atlanmış konuşma ------------------------------------------

    def open_suspects(self, likely_only: bool = False) -> list[tuple[float, float]]:
        """Henüz hiçbir satırın örtmediği işaretli bölgeler (satır eklenen/çözülen bölge kaybolur).

        likely_only: ses sınıflandırıcının büyük olasılıkla müzik, efekt ya da kahkaha saydıkları atlanır.
        """
        out = []
        for k, (a, b) in enumerate(self.suspects):
            if likely_only and not self.suspect_likely(k):
                continue
            covered = sum(max(0.0, min(b, c.end) - max(a, c.start)) for c in self.cues)
            if covered < 0.5 * (b - a):
                out.append((a, b))
        return out

    def suspect_likely(self, k: int) -> bool:
        """k. bölge konuşma olabilir mi? Puanlanmamışsa evet."""
        from .audiotag import likely

        scored = len(self.suspect_scores) == len(self.suspects)
        return likely(self.suspect_scores[k] if scored else None)

    # --- Düzenleme (çeviri izlerini hizalı tutar) --------------------------

    def rows_in_range(self, start: float, end: float) -> list[int]:
        """Ortası [start, end] içinde kalan satırlar."""
        return [i for i, c in enumerate(self.cues) if start <= (c.start + c.end) / 2 <= end]

    def replace_range(self, start: float, end: float, new_cues: list[Cue]) -> tuple[int, int]:
        """Aralıktaki satırları yenileriyle değiştirir; yeni satırların çevirisi boş (güncel değil) kalır.

        (ilk satır, yeni satır sayısı) döner.
        """
        rows = self.rows_in_range(start, end)
        for lang in self.translations:
            self.ensure_track(lang)
        if rows:
            first = rows[0]
        else:
            first = next((i for i, c in enumerate(self.cues) if c.start > start), len(self.cues))
        for i in reversed(rows):
            self.delete_cue(i)
        new = sorted(new_cues, key=lambda c: c.start)
        self.cues[first:first] = new
        for track in self.translations.values():
            for values in (track.texts, track.sources):
                values[first:first] = [""] * len(new)
        return first, len(new)

    def free_span(self, at: float, end: float | None = None, length: float = 2.0,
                  shortest: float = 0.3) -> tuple[float, float] | None:
        """Yeni satırın sığacağı boşluk: at anından (bir satırın içindeyse onun bitişinden) sonrakine kadar.

        end verilirse satır orada biter; boşluk shortest'tan kısaysa None.
        """
        low = max((c.end for c in self.cues if c.start <= at), default=0.0)
        high = min((c.start for c in self.cues if c.start > at), default=self.duration or float("inf"))
        start = max(min(at, high), low)
        stop = min(high, end if end is not None and end >= start + shortest else start + length)
        if stop - start < shortest:
            start = max(low, stop - length)  # boşluğun sonuna denk geldi: öne doğru yer aç
        return (round(start, 3), round(stop, 3)) if stop - start >= shortest else None

    def insert_cue(self, start: float, end: float, text: str = "") -> int:
        """Zamanına göre yerine satır ekler (çevirisi boş); satırın sırasını döndürür."""
        for lang in self.translations:
            self.ensure_track(lang)
        index = next((i for i, c in enumerate(self.cues) if c.start > start), len(self.cues))
        self.cues.insert(index, Cue(start, end, text))
        for track in self.translations.values():
            for values in (track.texts, track.sources):
                values.insert(index, "")
        return index

    def min_shift(self, first: int = 0) -> float:
        """first ve sonrasındaki satırlar en çok kaç saniye öne alınabilir (0 ya da eksi değer).

        Önceki satıra binmez; hepsi kaydırılıyorsa en baştaki satırın başı kırpılabilir (en az MIN_VISIBLE kalır).
        """
        rows = self.cues[first:]
        if not rows:
            return 0.0
        if first > 0:
            return min(0.0, max(c.end for c in self.cues[:first]) - min(c.start for c in rows))
        return min(0.0, -min(c.start for c in rows), MIN_VISIBLE - min(c.end for c in rows))

    def shift_cues(self, delta: float, first: int = 0) -> float:
        """first ve sonrasındaki satırları (kelime zamanlarıyla) kaydırır; uygulanan süreyi döndürür."""
        delta = max(delta, self.min_shift(first))
        for cue in self.cues[first:]:
            cue.start, cue.end = max(0.0, cue.start + delta), cue.end + delta
            # Kelimeler yerinde değiştirilmez: geri alma geçmişi aynı nesneleri tutar.
            cue.words = [Word(max(0.0, w.start + delta), max(0.0, w.end + delta), w.text, w.prob) for w in cue.words]
        return delta

    def delete_cue(self, index: int) -> None:
        del self.cues[index]
        for track in self.translations.values():
            for values in (track.texts, track.sources):
                if index < len(values):
                    del values[index]

    def split_cue(self, index: int, at: float | None = None) -> bool:
        """Satırı ikiye böler (bkz. segment.split_cue); bölünemiyorsa False.

        Çeviriler kaynak parçaların uzunluk oranıyla bölünür ve güncel değil sayılır: sonraki çeviri
        yalnızca bu iki satırı yeniden çevirir.
        """
        from .languages import is_no_space
        from .segment import split_cue
        from .translate.base import distribute

        if not 0 <= index < len(self.cues):
            raise IndexError("Bölünecek satır yok.")
        halves = split_cue(self.cues[index], self.language or None, at)
        if halves is None:
            return False
        first, second = halves
        for lang in self.translations:
            track = self.ensure_track(lang)
            parts = distribute(track.texts[index], [len(first.text), len(second.text)], is_no_space(lang), lang)
            track.texts[index:index + 1] = parts
            track.sources[index:index + 1] = ["", ""]
        self.cues[index:index + 1] = [first, second]
        return True

    def merge_with_next(self, index: int) -> None:
        """Satırı bir sonrakiyle birleştirir; çeviriler de birleştirilir."""
        if index < 0 or index + 1 >= len(self.cues):
            raise IndexError("Birleştirilecek sonraki satır yok.")
        from .languages import is_no_space

        def join(first: str, second: str, lang: str) -> str:
            return ("" if is_no_space(lang) else " ").join((first.rstrip(), second.lstrip())).strip()

        a, b = self.cues[index], self.cues[index + 1]
        old_texts = (a.text, b.text)
        a.end = max(a.end, b.end)
        a.text = join(a.text, b.text, self.language)
        a.words = a.words + b.words
        for lang, track in self.translations.items():
            self.ensure_track(lang)
            # Birleşik çeviri ancak iki yarısı da güncelse günceldir; değilse sonraki çeviri yeniler.
            current = all(not old.strip() or (track.sources[i] == old and track.texts[i].strip())
                          for i, old in zip((index, index + 1), old_texts))
            track.texts[index] = join(track.texts[index], track.texts[index + 1], lang)
            track.sources[index] = a.text if current else ""
        self.delete_cue(index + 1)
