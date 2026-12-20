"""Sözlük önerisi penceresi: transkriptte bulunan adlar, çevirilerden önerilen karşılıklarıyla."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import languages
from ..models import Project
from ..terms import TermSuggestion, suggest_terms

COL_TERM, COL_COUNT, COL_TARGET, COL_SEEN, COL_EXAMPLE = range(5)
WARN = QColor(230, 120, 0)


def _seen_text(s: TermSuggestion) -> str:
    return ", ".join(f"{form} ×{n}" for form, n in s.variants) if s.variants else "—"


class TermSuggestDialog(QDialog):
    def __init__(self, project: Project, tgt: str, known: dict[str, str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Terim önerileri ({languages.name_of(tgt)})")
        self.resize(820, 520)
        self.suggestions = suggest_terms(project, tgt, known)
        track = project.translations.get(tgt)

        self.table = QTableWidget(len(self.suggestions), 5)
        self.table.setHorizontalHeaderLabels([
            f"Terim ({languages.name_of(project.language)})" if project.language else "Terim",
            "Satır", "Karşılığı (düzenlenebilir)", "Çeviride görülen", "Örnek"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.verticalHeader().setVisible(False)
        fixed = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        for row, s in enumerate(self.suggestions):
            term = QTableWidgetItem(s.source)
            term.setFlags(fixed | Qt.ItemFlag.ItemIsUserCheckable)
            term.setCheckState(Qt.CheckState.Checked if s.target else Qt.CheckState.Unchecked)
            count = QTableWidgetItem(str(s.count))
            count.setFlags(fixed)
            count.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            target = QTableWidgetItem(s.target)
            seen = QTableWidgetItem(_seen_text(s))
            seen.setFlags(fixed)
            if s.inconsistent:
                seen.setForeground(QBrush(WARN))
                seen.setToolTip("Bu ad çeviride farklı yazılmış. Sözlüğe eklemek tek bir yazıma bağlar; "
                                "bu terimi içeren satırlar yeniden çevrilmek üzere işaretlenir.")
            elif s.keep:
                seen.setToolTip("Ad çeviride aynen kalmış (çevrilmemiş).")
            source_line = project.cues[s.example].text if 0 <= s.example < len(project.cues) else ""
            line = source_line
            if track is not None and s.example < len(track.texts) and track.texts[s.example]:
                line = f"{source_line}  →  {track.texts[s.example]}"
            example = QTableWidgetItem(line)
            example.setFlags(fixed)
            example.setToolTip(line)
            for col, item in ((COL_TERM, term), (COL_COUNT, count), (COL_TARGET, target),
                              (COL_SEEN, seen), (COL_EXAMPLE, example)):
                self.table.setItem(row, col, item)
        self.table.resizeColumnsToContents()
        for col, most in ((COL_TERM, 220), (COL_TARGET, 200), (COL_SEEN, 240)):
            self.table.setColumnWidth(col, min(most, self.table.columnWidth(col) + 16))
        self.table.itemChanged.connect(self._on_item_changed)

        inconsistent = sum(1 for s in self.suggestions if s.inconsistent)
        if not self.suggestions:
            summary = "Önerilecek terim bulunamadı: en az iki satırda geçen ve sözlükte olmayan ad yok."
        else:
            summary = f"{len(self.suggestions)} terim bulundu."
            if inconsistent:
                summary += f" {inconsistent} tanesi çeviride farklı yazılmış (turuncu)."
        note = QLabel(
            summary + " Karşılık, terimin geçtiği satırların çevirisinde tutarlı biçimde görülen addan "
            "önerilir; çeviri yoksa ya da tutarlı bir karşılık yoksa boş kalır. İşaretli ve karşılığı "
            "dolu terimler sözlüğe eklenir.")
        note.setWordWrap(True)
        note.setProperty("muted", True)

        all_btn = QPushButton("Tümünü işaretle")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Hiçbirini işaretleme")
        none_btn.clicked.connect(lambda: self._check_all(False))
        row_buttons = QHBoxLayout()
        row_buttons.addWidget(all_btn)
        row_buttons.addWidget(none_btn)
        row_buttons.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Sözlüğe ekle")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(self.table, 1)
        layout.addLayout(row_buttons)
        layout.addWidget(buttons)

    def _on_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() != COL_TARGET:
            return
        term = self.table.item(item.row(), COL_TERM)
        if term is not None and item.text().strip() and term.checkState() == Qt.CheckState.Unchecked:
            term.setCheckState(Qt.CheckState.Checked)  # karşılık yazılan terim eklensin

    def _check_all(self, on: bool) -> None:
        state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        for row in range(self.table.rowCount()):
            self.table.item(row, COL_TERM).setCheckState(state)

    def selected(self) -> dict[str, str]:
        """İşaretli ve karşılığı dolu terimler: kaynak → karşılık."""
        out: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            term, target = self.table.item(row, COL_TERM), self.table.item(row, COL_TARGET)
            if term.checkState() == Qt.CheckState.Checked and target is not None and target.text().strip():
                out[term.text()] = target.text().strip()
        return out
