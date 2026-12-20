"""Altyazı satırlarının modeli (#, Başlangıç, Bitiş, Orijinal, Çeviri) ve metin düzenleyici temsilcisi.

Görünüm: ``cue_list.CueListView``.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, QPointF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainterPath, QTextLayout, QTextOption, QUndoStack
from PySide6.QtWidgets import QPlainTextEdit, QStyledItemDelegate

from .. import languages, phrases
from ..checks import translation_issues
from ..glossary import missing_terms
from ..models import Cue, Project
from .undo import UNDO_LIMIT, EditCommand, ProjectState
from ..segment import SegmentRules, cue_issues, join_words

COL_NUM, COL_START, COL_END, COL_TEXT, COL_TRANS = range(5)
HEADERS = ["#", "Başlangıç", "Bitiş", "Orijinal", "Çeviri"]

ISSUE_BG = QColor(255, 224, 178)
ISSUE_FG = QColor(33, 33, 33)  # açık turuncu zeminde koyu temada da okunur
STALE_FG = QColor(150, 150, 150)
LOW_FG_LIGHT_BG = QColor("#b71c1c")
LOW_FG_DARK_BG = QColor("#ff8a80")
LOW_RANGES_ROLE = Qt.ItemDataRole.UserRole + 1  # emin olunmayan kelimelerin metindeki (başlangıç, uzunluk) aralıkları
FIND_RANGES_ROLE = Qt.ItemDataRole.UserRole + 2  # bul/değiştir eşleşmeleri: (başlangıç, uzunluk, şimdiki mi)


def issue_colors() -> tuple[QColor, QColor]:
    """Kontrol edilecek hücrenin zemini ve yazısı: açık temada krem zemin, koyuda yarı saydam turuncu."""
    from .theme import tokens

    t = tokens()
    if QColor(t["surface"]).lightness() < 128:
        bg = QColor(t["warn"])
        bg.setAlpha(46)
        return bg, QColor(t["text"])
    return ISSUE_BG, ISSUE_FG


FIND_BG = QColor(255, 213, 0, 90)  # yarı saydam: metnin üstüne çizilir, açık ve koyu temada okunur
FIND_CURRENT_BG = QColor(255, 140, 0, 150)

# Whisper'ın bu olasılığın altında verdiği kelimeler işaretlenir. Ölçüm setinde (large-v3) kelimelerin
# ~%4'ü işaretleniyor, işaretlenenlerin ~%26'sı gerçekten hatalı (ortalamanın ~8 katı) ve
# hataların ~%32'si yakalanıyor; daha düşük eşikler neredeyse hiç hata yakalamıyor.
LOW_CONFIDENCE = 0.8


def _word_groups(cue: Cue, no_space: bool, lang: str | None = None) -> list[tuple[str, str, bool]]:
    """(öndeki boşluk, yazımdaki kelime, emin olunmadı mı) listesi; metin elle değiştiyse boş.

    Whisper "Çin'in" gibi kelimeleri parçalar ([" Çin", "'in"]); boşluksuz başlayan parçalar önceki
    kelimeye eklenir ve parçalardan biri düşük güvenliyse kelimenin tamamı işaretlenir.
    Boşluksuz dillerde parçalar çoğu kez tek karakterdir ve her satırda birkaçı düşük olasılıklı
    çıkar (Japoncada satırların %50–70'i işaretleniyordu); parçalar ifadelere (BudouX) toplanır ve
    ifadenin ortalama olasılığı düşükse işaretlenir (işaretli satır oranı İngilizceye yakın: ~%10–30).
    """
    if not cue.words or join_words(cue.words) != cue.text:
        return []
    offsets = phrases.break_offsets(cue.text, lang) if no_space and lang else None
    if offsets is not None:
        spans: list[list] = []
        pos = 0
        for w in cue.words:
            if not w.text:
                continue
            if not spans or pos in offsets:
                spans.append(["", "", []])
            spans[-1][1] += w.text
            spans[-1][2].append(w.prob)
            pos += len(w.text)
        return [(lead, text, sum(probs) / len(probs) < LOW_CONFIDENCE) for lead, text, probs in spans]
    groups: list[list] = []
    for w in cue.words:
        content = w.text.strip()
        if not content:
            continue
        low = w.prob < LOW_CONFIDENCE
        lead = w.text[:1].isspace()
        if groups and not lead and not no_space:
            groups[-1][1] += content
            groups[-1][2] = groups[-1][2] or low
        else:
            groups.append([" " if lead else "", content, low])
    return [(lead, text, low) for lead, text, low in groups]


def low_confidence_words(cue: Cue, no_space: bool = False, lang: str | None = None) -> list[str]:
    """Whisper'ın emin olmadığı kelimeler (boşluksuz dillerde ifadeler)."""
    return [text for _lead, text, low in _word_groups(cue, no_space, lang) if low]


def low_confidence_ranges(cue: Cue, no_space: bool = False, lang: str | None = None
                          ) -> list[tuple[int, int]] | None:
    """Emin olunmayan kelimelerin cue.text içindeki (başlangıç, uzunluk) aralıkları; yoksa None."""
    groups = _word_groups(cue, no_space, lang)
    if not any(low for _lead, _text, low in groups):
        return None
    ranges: list[tuple[int, int]] = []
    pos = 0
    for lead, text, low in groups:
        if lead and pos:
            pos += len(lead)
        if low:
            ranges.append((pos, len(text)))
        pos += len(text)
    return ranges


def _text_layout(text: str, font: QFont) -> QTextLayout:
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WordWrap)
    layout.setTextOption(option)
    return layout


def _cursor_x(line, position: int) -> float:
    x = line.cursorToX(position)
    return float(x[0] if isinstance(x, tuple) else x)


def _wave(x1: float, x2: float, y: float, amplitude: float = 1.4, step: float = 2.0) -> QPainterPath:
    path = QPainterPath(QPointF(x1, y))
    x, up = x1, True
    while x < x2:
        x = min(x + step, x2)
        path.lineTo(x, y - amplitude if up else y + amplitude)
        up = not up
    return path


def _layout_lines(layout: QTextLayout, width: float) -> float:
    height = 0.0
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1.0, width))
        line.setPosition(QPointF(0, height))
        height += line.height()
    layout.endLayout()
    return height


def format_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    ms = int(round(seconds * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    if h:
        return f"{h}:{m:02d}:{s:02d}.{ms:03d}"
    return f"{m:02d}:{s:02d}.{ms:03d}"


_TIME_RE = re.compile(r"^\s*(?:(\d+):)?(?:(\d+):)?(\d+(?:[.,]\d+)?)\s*$")


def parse_time(text: str) -> float | None:
    """'1:02:03.5', '02:03,500' ya da '123.4' biçimlerini saniyeye çevirir."""
    match = _TIME_RE.match(text)
    if not match:
        return None
    a, b, s = match.groups()
    seconds = float(s.replace(",", "."))
    if a is not None and b is not None:
        return int(a) * 3600 + int(b) * 60 + seconds
    if a is not None:
        return int(a) * 60 + seconds
    return seconds


class CueTableModel(QAbstractTableModel):
    """Tablo modeli. Projeyi değiştiren her işlem geri alınabilir bir adım olarak undo_stack'e girer."""

    edited = Signal()  # proje değişti (kaydedilmemiş)
    blocked = Signal()  # iş sürerken düzenleme denendi (locked)
    restored = Signal(int)  # geri alma / yineleme ya da toplu değişim uygulandı (seçilecek satır, -1: yok)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project: Project | None = None
        self.lang: str = ""  # çeviri sütununda gösterilen hedef dil
        self.rules = SegmentRules()
        # İşçi projeyi yeniden yazarken (transkript, çeviri, konuşmacı ayrımı) düzenleme kapalıdır:
        # iş bitince satırlar dosyadan alınır, bu arada yapılan değişiklik kaybolurdu.
        self.locked = False
        self._checked: dict[tuple, bool] = {}  # problem_rows: satır içeriği → kontrol gerekiyor mu
        self._checked_for: tuple = ()
        self.undo_stack = QUndoStack(self)
        self.undo_stack.setUndoLimit(UNDO_LIMIT)
        self.find_pattern: re.Pattern | None = None  # bul çubuğu açıkken vurgulanan kalıp
        self.find_columns: tuple[int, ...] = ()
        self.find_current: tuple[int, int, int] | None = None  # (satır, sütun, başlangıç)

    # --- Veri bağlama ---

    def set_project(self, project: Project | None) -> None:
        self.beginResetModel()
        self.project = project
        self.endResetModel()
        self.undo_stack.clear()  # başka projenin hâline dönülmesin

    # --- Geri al / yinele ---

    def _undoable(self, text: str, row: int, apply) -> bool:
        """apply() projeyi değiştirip True dönerse, öncesindeki hâl geri alınabilir bir adım olur."""
        if self.project is None:
            return False
        if self.locked:
            self.blocked.emit()
            return False
        before = ProjectState.capture(self.project)
        if not apply():
            return False
        self.undo_stack.push(EditCommand(self, text, before, row))
        return True

    def apply_state(self, state: ProjectState, row: int = -1) -> None:
        """Bir görüntüyü projeye uygular (geri alma, yineleme ve toplu değişim)."""
        if self.project is None:
            return
        same_rows = len(state.cues) == len(self.project.cues)
        if not same_rows:
            self.beginResetModel()
        state.apply_to(self.project)
        if self.lang in self.project.translations:
            self.project.ensure_track(self.lang)
        if same_rows:
            self._refresh_all()
        else:
            self.endResetModel()
        self.edited.emit()
        self.restored.emit(row)

    def _refresh_all(self) -> None:
        if self.rowCount():
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, len(HEADERS) - 1))
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, len(HEADERS) - 1)

    def edit_project(self, text: str, apply, row: int = -1) -> bool:
        """Tablo dışındaki bir proje değişikliğini (sözlük, konuşmacı adları) geri alınabilir yapar.

        apply(project) değişiklik yaptıysa True dönmelidir.
        """
        def run() -> bool:
            assert self.project is not None
            if not apply(self.project):
                return False
            self._refresh_all()
            self.edited.emit()
            return True

        return self._undoable(text, row, run)

    def replace_contents(self, source: Project, text: str) -> bool:
        """İşçinin yazdığı projenin satır ve çevirilerini (çeviri, konuşmacı ayrımı) geri alınabilir uygular."""
        new = ProjectState.capture(source)

        def run() -> bool:
            assert self.project is not None
            if ProjectState.capture(self.project) == new:
                return False
            self.apply_state(new)
            return True

        return self._undoable(text, -1, run)

    # --- Bul / değiştir ---

    def find_cells(self, columns: tuple[int, ...]) -> list[tuple[int, int, str]]:
        """Aranacak hücreler tablo sırasıyla: (satır, sütun, metin). Çeviri sütunu gösterilen dildir."""
        if self.project is None:
            return []
        cells = []
        for row, cue in enumerate(self.project.cues):
            for col in columns:
                text = cue.text if col == COL_TEXT else self._track_text(row) if col == COL_TRANS else None
                if text:
                    cells.append((row, col, text))
        return cells

    def set_find(self, pattern: re.Pattern | None, columns: tuple[int, ...] = (),
                 current: tuple[int, int, int] | None = None) -> None:
        """Eşleşme vurgusunu günceller (pattern None: vurgu yok)."""
        if (pattern, columns, current) == (self.find_pattern, self.find_columns, self.find_current):
            return
        self.find_pattern, self.find_columns, self.find_current = pattern, columns, current
        self._refresh_column(COL_TEXT)
        self._refresh_column(COL_TRANS)

    def replace_cells(self, changes: dict[tuple[int, int], str], label: str, row: int = -1) -> bool:
        """Bul/değiştir sonucunu tek geri alınabilir adımda yazar.

        Elle düzenlemedeki gibi: değişen çeviri güncel sayılır, değişen orijinalin kelime zamanları
        silinir ve çevirisi (çeviri de aynı anda değişmediyse) yeniden çevrilecek olarak işaretlenir.
        """
        if self.project is None or not changes:
            return False

        def apply() -> bool:
            assert self.project is not None
            changed = False
            track = self.project.translations.get(self.lang)
            for (r, col), text in sorted(changes.items()):
                if col != COL_TRANS or track is None or not 0 <= r < len(self.project.cues):
                    continue
                self.project.ensure_track(self.lang)
                if track.texts[r] != text:
                    track.texts[r] = text
                    track.sources[r] = self.project.cues[r].text
                    changed = True
            for (r, col), text in sorted(changes.items()):
                if col != COL_TEXT or not 0 <= r < len(self.project.cues):
                    continue
                cue = self.project.cues[r]
                if cue.text != text:
                    if track is not None and (r, COL_TRANS) in changes and r < len(track.sources):
                        track.sources[r] = text  # çeviri de birlikte düzeltildi: güncel
                    cue.text = text
                    cue.words = []
                    changed = True
            if not changed:
                return False
            self._refresh_all()
            self.edited.emit()
            return True

        return self._undoable(label, row, apply)

    def set_language(self, lang: str) -> None:
        self.lang = lang
        if self.project is not None and lang and lang in self.project.translations:
            self.project.ensure_track(lang)
        self._refresh_column(COL_TRANS)
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, COL_TRANS, COL_TRANS)

    def set_rules(self, rules: SegmentRules) -> None:
        self.rules = rules
        self._refresh_column(COL_TEXT)
        self._refresh_column(COL_TRANS)

    def refresh(self) -> None:
        self.beginResetModel()
        self.endResetModel()

    def _refresh_column(self, col: int) -> None:
        if self.rowCount():
            self.dataChanged.emit(self.index(0, col), self.index(self.rowCount() - 1, col))

    def _track_text(self, row: int) -> str | None:
        if self.project is None or not self.lang:
            return None
        track = self.project.translations.get(self.lang)
        if track is None or row >= len(track.texts):
            return None
        return track.texts[row]

    def _no_space(self) -> bool:
        return self.project is not None and languages.is_no_space(self.project.language)

    def _is_stale(self, row: int) -> bool:
        assert self.project is not None
        track = self.project.translations.get(self.lang)
        if track is None or row >= len(track.sources):
            return True
        return track.sources[row] != self.project.cues[row].text

    # --- Qt model arayüzü ---

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        if parent.isValid() or self.project is None:
            return 0
        return len(self.project.cues)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole or orientation != Qt.Orientation.Horizontal:
            return None
        if section == COL_TRANS and self.lang:
            return f"Çeviri ({languages.name_of(self.lang)})"
        if section == COL_TEXT and self.project is not None and self.project.language:
            return f"Orijinal ({languages.name_of(self.project.language)})"
        return HEADERS[section]

    def flags(self, index):
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == COL_NUM or self.locked:
            return base
        if index.column() == COL_TRANS and self._track_text(index.row()) is None:
            return base
        return base | Qt.ItemFlag.ItemIsEditable

    def _issues(self, row: int, col: int) -> list[str]:
        assert self.project is not None
        cue = self.project.cues[row]
        if col == COL_TEXT:
            return cue_issues(cue.text, cue.duration, self.rules, languages.is_no_space(self.project.language),
                              self.project.language)
        text = self._track_text(row)
        if not text:
            return []
        issues = cue_issues(text, cue.duration, self.rules, languages.is_no_space(self.lang), self.lang)
        entries = self.project.glossary.get(self.lang)
        if entries:
            for source, target in missing_terms(cue.text, text, entries, self.project.language, self.lang):
                issues.append(f"Sözlük: “{source}” için “{target}” kullanılmamış.")
        previous = self._track_text(row - 1) if row > 0 else None
        previous_source = self.project.cues[row - 1].text if row > 0 else None
        issues += translation_issues(cue.text, text, self.project.language, self.lang, previous, previous_source)
        return issues

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.project is None:
            return None
        row, col = index.row(), index.column()
        cue = self.project.cues[row]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if col == COL_NUM:
                return row + 1
            if col == COL_START:
                return format_time(cue.start)
            if col == COL_END:
                return format_time(cue.end)
            if col == COL_TEXT:
                return cue.text
            if col == COL_TRANS:
                return self._track_text(row) or ""
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_NUM, COL_START, COL_END):
            return int(Qt.AlignmentFlag.AlignCenter)
        if col == COL_NUM and cue.speaker is not None:
            if role == Qt.ItemDataRole.DecorationRole:
                from .speakers import speaker_icon

                return speaker_icon(cue.speaker)
            if role == Qt.ItemDataRole.ToolTipRole:
                return self.project.speaker_name(cue.speaker)
        if role == LOW_RANGES_ROLE and col == COL_TEXT:
            return low_confidence_ranges(cue, self._no_space(), self.project.language)
        if role == FIND_RANGES_ROLE:
            if self.find_pattern is None or col not in self.find_columns:
                return None
            text = cue.text if col == COL_TEXT else self._track_text(row) if col == COL_TRANS else None
            if not text:
                return None
            from ..findreplace import find_in

            current = self.find_current
            return [(a, b - a, current == (row, col, a)) for a, b in find_in(text, self.find_pattern)]
        if col in (COL_TEXT, COL_TRANS):
            if role == Qt.ItemDataRole.BackgroundRole and self._issues(row, col):
                return QBrush(issue_colors()[0])
            stale = col == COL_TRANS and self._track_text(row) is not None and self._is_stale(row)
            if role == Qt.ItemDataRole.ForegroundRole and not stale and self._issues(row, col):
                return QBrush(issue_colors()[1])
            if role == Qt.ItemDataRole.ToolTipRole:
                issues = self._issues(row, col)
                tips = list(issues)
                if col == COL_TEXT:
                    unsure = low_confidence_words(cue, self._no_space(), self.project.language)
                    if unsure:
                        tips.append("Emin olunmayan kelimeler (dinleyip kontrol edin): " + ", ".join(unsure))
                if col == COL_TRANS and self._track_text(row) is not None and self._is_stale(row):
                    tips.append("Yeniden çevrilecek (orijinal metin ya da sözlük değişti).")
                return "\n".join(tips) or None
            if col == COL_TRANS and self._track_text(row) is not None and self._is_stale(row):
                if role == Qt.ItemDataRole.ForegroundRole:
                    return QBrush(STALE_FG)
                if role == Qt.ItemDataRole.FontRole:
                    font = QFont()
                    font.setItalic(True)
                    return font
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or self.project is None or not index.isValid():
            return False
        row, col = index.row(), index.column()
        what = {COL_START: "zamanı", COL_END: "zamanı", COL_TEXT: "metni", COL_TRANS: "çevirisi"}.get(col, "")
        return self._undoable(f"{row + 1}. satırın {what}", row, lambda: self._set_data(row, col, value))

    def _set_data(self, row: int, col: int, value) -> bool:
        assert self.project is not None
        index = self.index(row, col)
        cue = self.project.cues[row]
        if col in (COL_START, COL_END):
            seconds = parse_time(str(value))
            if seconds is None or abs(seconds - (cue.start if col == COL_START else cue.end)) < 1e-4:
                return False
            if col == COL_START:
                if seconds >= cue.end:
                    return False
                cue.start = seconds
            else:
                if seconds <= cue.start:
                    return False
                cue.end = seconds
        elif col == COL_TEXT:
            text = " ".join(str(value).split())
            if text == cue.text:
                return False
            cue.text = text
            cue.words = []  # kelime zamanları artık metne uymuyor
            self.dataChanged.emit(self.index(row, COL_TRANS), self.index(row, COL_TRANS))
        elif col == COL_TRANS:
            track = self.project.translations.get(self.lang)
            if track is None:
                return False
            self.project.ensure_track(self.lang)
            text = " ".join(str(value).split())
            if text == track.texts[row] and track.sources[row] == cue.text:
                return False
            track.texts[row] = text
            track.sources[row] = cue.text  # elle düzeltilen çeviri güncel sayılır
        else:
            return False
        self.dataChanged.emit(index, index)
        self.edited.emit()
        return True

    def set_times(self, row: int, start: float, end: float) -> bool:
        """Zaman çizelgesinden gelen zamanlamayı uygular (çakışma denetimi çağıranda)."""
        if self.project is None or not (0 <= row < len(self.project.cues)) or end <= start:
            return False

        def apply() -> bool:
            assert self.project is not None
            cue = self.project.cues[row]
            if abs(cue.start - start) < 1e-4 and abs(cue.end - end) < 1e-4:
                return False
            cue.start, cue.end = start, end
            self.dataChanged.emit(self.index(row, COL_START), self.index(row, COL_TRANS))
            self.edited.emit()
            return True

        return self._undoable(f"{row + 1}. satırın zamanı", row, apply)

    def apply_translation(self, lang: str, rows: dict[int, str], label: str = "") -> bool:
        """Yeniden çeviri ya da seçilen alternatifi satırlara yazar; satırlar güncel sayılır."""
        if self.project is None or not rows:
            return False

        def apply() -> bool:
            assert self.project is not None
            track = self.project.ensure_track(lang)
            changed = False
            for row, text in rows.items():
                if 0 <= row < len(self.project.cues):
                    text = " ".join(str(text).split())
                    changed |= track.texts[row] != text or track.sources[row] != self.project.cues[row].text
                    track.texts[row] = text
                    track.sources[row] = self.project.cues[row].text
            if not changed:
                return False
            if lang == self.lang:
                first, last = min(rows), max(rows)
                self.dataChanged.emit(self.index(first, COL_TEXT), self.index(last, COL_TRANS))
            self.edited.emit()
            return True

        first, last = min(rows) + 1, max(rows) + 1
        text = label or (f"{first}. satırın çevirisi" if first == last else f"{first}–{last}. satırların çevirisi")
        return self._undoable(text, min(rows), apply)

    def row_details(self, row: int) -> dict | None:
        """Seçili satır paneli için: metinler, okuma hızları, sorunlar ve emin olunmayan kelimeler."""
        if self.project is None or not (0 <= row < len(self.project.cues)):
            return None
        cue = self.project.cues[row]
        translation = self._track_text(row)

        def cps(text: str | None) -> float:
            return len(text.strip()) / cue.duration if text and cue.duration > 0 else 0.0

        return {
            "row": row, "start": cue.start, "end": cue.end, "duration": cue.duration,
            "text": cue.text, "translation": translation, "lang": self.lang,
            "source_lang": self.project.language,
            "text_cps": cps(cue.text), "trans_cps": cps(translation), "max_cps": self.rules.max_cps,
            "text_issues": self._issues(row, COL_TEXT),
            "trans_issues": self._issues(row, COL_TRANS) if translation else [],
            "unsure": low_confidence_words(cue, self._no_space(), self.project.language),
            "stale": bool(cue.text.strip()) and translation is not None and self._is_stale(row),
            "speaker": cue.speaker,
            "speakers": [self.project.speaker_name(s) for s in range(self.project.speaker_count())],
        }

    def set_speaker(self, row: int, speaker: int | None) -> bool:
        """Satırın konuşmacısını değiştirir (None: konuşmacı yok)."""
        if self.project is None or not (0 <= row < len(self.project.cues)):
            return False

        def apply() -> bool:
            assert self.project is not None
            cue = self.project.cues[row]
            if cue.speaker == speaker:
                return False
            cue.speaker = speaker
            self.dataChanged.emit(self.index(row, COL_NUM), self.index(row, COL_NUM))
            self.edited.emit()
            return True

        return self._undoable(f"{row + 1}. satırın konuşmacısı", row, apply)

    # --- Satır işlemleri ---

    def delete_rows(self, rows: list[int]) -> bool:
        if self.project is None:
            return False
        valid = sorted({r for r in rows if 0 <= r < len(self.project.cues)}, reverse=True)
        if not valid:
            return False

        def apply() -> bool:
            assert self.project is not None
            for row in valid:
                self.beginRemoveRows(QModelIndex(), row, row)
                self.project.delete_cue(row)
                self.endRemoveRows()
            self.edited.emit()
            return True

        text = f"{valid[0] + 1}. satırı silme" if len(valid) == 1 else f"{len(valid)} satırı silme"
        return self._undoable(text, min(valid), apply)

    def insert_row(self, start: float, end: float) -> int:
        """Boş satır ekler; sırasını, eklenemezse -1 döndürür."""
        out = -1

        def apply() -> bool:
            nonlocal out
            assert self.project is not None
            self.beginResetModel()
            out = self.project.insert_cue(start, end)
            self.endResetModel()
            self.edited.emit()
            return True

        return out if self._undoable("satır ekleme", -1, apply) else -1

    def shift_times(self, delta: float, first: int = 0) -> float:
        """first ve sonrasındaki satırların zamanını kaydırır; uygulanan süreyi (0: değişmedi) döndürür."""
        done = 0.0

        def apply() -> bool:
            nonlocal done
            assert self.project is not None
            if abs(max(delta, self.project.min_shift(first))) < 1e-3:
                return False
            done = self.project.shift_cues(delta, first)
            self._refresh_all()
            self.edited.emit()
            return True

        return done if self._undoable("altyazıları kaydırma", -1, apply) else 0.0

    def split_row(self, row: int, at: float | None = None) -> bool:
        """Satırı ikiye böler: at satırın içindeyse oradan, değilse ortasından (bkz. Project.split_cue)."""
        if self.project is None or not (0 <= row < len(self.project.cues)):
            return False

        def apply() -> bool:
            assert self.project is not None
            self.beginResetModel()
            done = self.project.split_cue(row, at)
            self.endResetModel()
            if done:
                self.edited.emit()
            return done

        return self._undoable(f"{row + 1}. satırı bölme", row, apply)

    def merge_with_next(self, row: int) -> bool:
        if self.project is None or not (0 <= row < len(self.project.cues) - 1):
            return False

        def apply() -> bool:
            assert self.project is not None
            self.beginResetModel()
            self.project.merge_with_next(row)
            self.endResetModel()
            self.edited.emit()
            return True

        return self._undoable(f"{row + 1}. ve {row + 2}. satırı birleştirme", row, apply)

    def apply_retranscription(self, result: dict) -> tuple[int, int]:
        """Aralığı yeniden çözme sonucunu geri alınabilir uygular; (ilk satır, yeni satır sayısı) döner."""
        from ..pipeline import apply_retranscription

        assert self.project is not None
        out = (0, 0)

        def apply() -> bool:
            nonlocal out
            assert self.project is not None
            self.beginResetModel()
            out = apply_retranscription(self.project, result)
            self.endResetModel()
            self.edited.emit()
            return True

        start, end = float(result["start"]), float(result["end"])
        rows = self.project.rows_in_range(start, end)
        self._undoable(f"{start:.1f}–{end:.1f} sn aralığını yeniden çözme", rows[0] if rows else -1, apply)
        return out

    def row_at_time(self, seconds: float) -> int:
        if self.project is None:
            return -1
        for i, cue in enumerate(self.project.cues):
            if cue.start <= seconds < cue.end:
                return i
        return -1

    # --- Kontrol edilmesi gereken satırlar ---

    def row_problems(self, row: int) -> list[str]:
        """Satırda gözden geçirilmesi gerekenler: kural ihlali, emin olunmayan kelime, eski çeviri."""
        assert self.project is not None
        cue = self.project.cues[row]
        problems: list[str] = []
        if self._issues(row, COL_TEXT) or (self._track_text(row) and self._issues(row, COL_TRANS)):
            problems.append("kural")
        if low_confidence_words(cue, self._no_space(), self.project.language):
            problems.append("güven")
        if cue.text.strip() and self._track_text(row) is not None and self._is_stale(row):
            problems.append("çeviri")
        return problems

    def problem_rows(self) -> list[int]:
        """Kontrol bekleyen satırlar. Her düzenlemeden sonra çağrılır; bu yüzden satırın denetimi,
        baktığı metinler değişmedikçe önceki sonuçtan alınır (binlerce satırda düzenleme takılıyordu)."""
        if self.project is None:
            return []
        project, track = self.project, self.project.translations.get(self.lang)
        shared = (self.lang, project.language, tuple(vars(self.rules).values()),
                  tuple(project.glossary.get(self.lang, {}).items()))
        if shared != self._checked_for:
            self._checked_for, self._checked = shared, {}
        fresh: dict[tuple, bool] = {}
        rows = []
        previous: tuple = (None, None)
        for row, cue in enumerate(project.cues):
            text = self._track_text(row)
            source = track.sources[row] if track is not None and row < len(track.sources) else None
            key = (cue.text, cue.end - cue.start, text, source, previous,
                   tuple((w.text, w.prob) for w in cue.words))
            found = self._checked.get(key)
            if found is None:
                found = bool(self.row_problems(row))
            fresh[key] = found
            if found:
                rows.append(row)
            previous = (cue.text, text)
        self._checked = fresh
        return rows


class MultiLineDelegate(QStyledItemDelegate):
    """Metin hücrelerinde çok satırlı düzenleyici (Enter = kaydet, Shift+Enter = yeni satır yok)."""

    def createEditor(self, parent, option, index):
        editor = QPlainTextEdit(parent)
        editor.setTabChangesFocus(True)
        editor.installEventFilter(self)
        return editor

    def setEditorData(self, editor, index):
        editor.setPlainText(str(index.data(Qt.ItemDataRole.EditRole) or ""))
        editor.selectAll()

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText(), Qt.ItemDataRole.EditRole)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent

        if isinstance(obj, QPlainTextEdit) and event.type() == QEvent.Type.KeyPress:
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.commitData.emit(obj)
                self.closeEditor.emit(obj, QStyledItemDelegate.EndEditHint.NoHint)
                return True
        return super().eventFilter(obj, event)

    def updateEditorGeometry(self, editor, option, index):
        rect = option.rect
        rect.setHeight(max(rect.height(), 64))
        editor.setGeometry(rect)
