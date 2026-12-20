"""Geri al / yinele: projenin düzenlenebilir hâlinin hafif anlık görüntüleri.

Her düzenleme, kendinden önceki hâli tutan bir komut olarak QUndoStack'e girer. Komut geri alınınca
o anki hâli saklar ve eskisini uygular; yinelenince tersini yapar. Böylece her komut tek bir görüntü
tutar.

Görüntü satırları ve kelime listelerini kopyalar ama Word nesnelerini paylaşır: arayüz kelimeleri
yerinde değiştirmez, yalnızca yeni liste atar (metin düzenleme, birleştirme, aralık yeniden çözme).
2000 satırlık bir projede bir görüntü birkaç milisaniye sürer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from PySide6.QtGui import QUndoCommand

from ..models import Cue, Project, TranslationTrack

UNDO_LIMIT = 100  # geri alınabilecek en çok adım (her adım projenin bir görüntüsünü tutar)


@dataclass(frozen=True)
class ProjectState:
    """Projenin düzenlemeyle değişebilen kısmı: satırlar, çeviriler, sözlük, konuşmacı adları, işaretler."""

    cues: tuple[tuple, ...]  # (başlangıç, bitiş, metin, kelimeler, konuşmacı)
    translations: tuple[tuple[str, str, tuple[str, ...], tuple[str, ...]], ...]  # dil, motor, metinler, kaynaklar
    glossary: tuple[tuple[str, tuple[tuple[str, str], ...]], ...]
    speaker_names: tuple[str, ...]
    suspects: tuple[tuple[float, float], ...]
    suspect_scores: tuple[float, ...] = ()

    @classmethod
    def capture(cls, project: Project) -> ProjectState:
        return cls(
            cues=tuple((c.start, c.end, c.text, tuple(c.words), c.speaker) for c in project.cues),
            translations=tuple((lang, t.engine, tuple(t.texts), tuple(t.sources))
                               for lang, t in project.translations.items()),
            glossary=tuple((lang, tuple(entries.items())) for lang, entries in project.glossary.items()),
            speaker_names=tuple(project.speaker_names),
            suspects=tuple((float(a), float(b)) for a, b in project.suspects),
            suspect_scores=tuple(project.suspect_scores),
        )

    def apply_to(self, project: Project) -> None:
        project.cues = [Cue(start, end, text, list(words), speaker) for start, end, text, words, speaker in self.cues]
        project.translations = {lang: TranslationTrack(engine, list(texts), list(sources))
                                for lang, engine, texts, sources in self.translations}
        project.glossary = {lang: dict(entries) for lang, entries in self.glossary}
        project.speaker_names = list(self.speaker_names)
        project.suspects = list(self.suspects)
        project.suspect_scores = list(self.suspect_scores)


class StateTarget(Protocol):
    """Görüntülerin uygulandığı model (CueTableModel)."""

    project: Project | None

    def apply_state(self, state: ProjectState, row: int = -1) -> None: ...


class EditCommand(QUndoCommand):
    """Zaten uygulanmış bir düzenleme; öncesindeki hâli tutar."""

    def __init__(self, target: StateTarget, text: str, before: ProjectState, row: int = -1):
        super().__init__(text)
        self._target = target
        self._state = before
        self._row = row  # geri alınınca / yinelenince seçilecek satır (-1: seçim değişmez)
        self._applied = True  # push() redo() çağırır; düzenleme ondan önce yapıldı

    def redo(self) -> None:
        if self._applied:
            self._applied = False
            return
        self._swap()

    def undo(self) -> None:
        self._swap()

    def _swap(self) -> None:
        project = self._target.project
        if project is None:
            return
        current = ProjectState.capture(project)
        self._target.apply_state(self._state, self._row)
        self._state = current
