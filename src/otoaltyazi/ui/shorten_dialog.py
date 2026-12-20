"""Kısaltma önizlemesi: okuma hızını aşan çevirilerin eski ve kısaltılmış biçimleri, seçilerek uygulanır."""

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

COL_ROWS, COL_OLD, COL_NEW, COL_LEN = range(4)
WARN = QColor(230, 120, 0)
OVER_TIP = "Kısaldı ama hâlâ okuma hızını ya da satır sınırını aşıyor."


def _span(unit: list[int]) -> str:
    return f"{unit[0] + 1}" if len(unit) == 1 else f"{unit[0] + 1}–{unit[-1] + 1}"


class ShortenDialog(QDialog):
    def __init__(self, result: dict, parent=None):
        super().__init__(parent)
        self.lang = result.get("lang", "")
        self.setWindowTitle(f"Çevirileri kısalt ({languages.name_of(self.lang)})")
        self.resize(980, 560)
        self.items = list(result.get("items") or [])

        self.table = QTableWidget(len(self.items), 4)
        self.table.setHorizontalHeaderLabels(["Satır", "Şimdiki çeviri", "Kısaltılmış (düzenlenebilir)", "Uzunluk"])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_ROWS, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_OLD, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_NEW, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_LEN, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        self.table.setWordWrap(True)
        fixed = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        for row, item in enumerate(self.items):
            span = QTableWidgetItem(_span(item["unit"]))
            span.setFlags(fixed | Qt.ItemFlag.ItemIsUserCheckable)
            span.setCheckState(Qt.CheckState.Checked)
            span.setToolTip(item.get("source", ""))
            old = QTableWidgetItem(item["old"])
            old.setFlags(fixed)
            old.setToolTip(f"Orijinal: {item.get('source', '')}")
            new = QTableWidgetItem(item["new"])
            if item.get("redistributed"):
                new.setToolTip("Metin aynı; yalnızca satırlara okuma süresine göre yeniden dağıtıldı.")
            length = QTableWidgetItem(self._length_text(item, item["new"]))
            length.setFlags(fixed)
            length.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if not item.get("fits", True):
                length.setForeground(QBrush(WARN))
                length.setToolTip(OVER_TIP)
            for col, cell in ((COL_ROWS, span), (COL_OLD, old), (COL_NEW, new), (COL_LEN, length)):
                self.table.setItem(row, col, cell)
        self.table.resizeRowsToContents()
        self.table.itemChanged.connect(self._on_item_changed)

        checked = result.get("checked", 0)
        short = sum(1 for i in self.items if not i.get("fits", True))
        if self.items:
            summary = (f"{checked} cümlenin çevirisi okuma hızını ya da satır sınırını aşıyordu; "
                       f"{len(self.items)} tanesi için kısaltma önerildi")
            summary += f" ({short} tanesi hâlâ sınırın üstünde, turuncu)." if short else "."
        else:
            summary = (f"{checked} cümle sınırı aşıyordu ama yerel dil modeli anlamı koruyan daha kısa bir çeviri "
                       "bulamadı." if checked else "Okuma hızını ya da satır sınırını aşan çeviri yok.")
        note = QLabel(summary + " Kısaltma anlamı değiştirebilir: uygulamadan önce okuyun, gerekirse düzeltin. "
                      "İşaretli satırlar tek adımda uygulanır (Ctrl+Z ile geri alınır).")
        note.setWordWrap(True)

        all_btn = QPushButton("Tümünü işaretle")
        all_btn.clicked.connect(lambda: self._check_all(True))
        none_btn = QPushButton("Hiçbirini işaretleme")
        none_btn.clicked.connect(lambda: self._check_all(False))
        row_buttons = QHBoxLayout()
        row_buttons.addWidget(all_btn)
        row_buttons.addWidget(none_btn)
        row_buttons.addStretch(1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Uygula")
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(self.items))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(note)
        layout.addWidget(self.table, 1)
        layout.addLayout(row_buttons)
        layout.addWidget(buttons)

    @staticmethod
    def _length_text(item: dict, text: str) -> str:
        length = len(" ".join(text.split()))
        if item.get("redistributed") and text.strip() == item["new"]:
            return f"{length} / {item['limit']} · yeniden dağıtım"
        return f"{len(item['old'])} → {length} / {item['limit']}"

    def _on_item_changed(self, cell: QTableWidgetItem) -> None:
        if cell.column() != COL_NEW:
            return
        item = self.items[cell.row()]
        length = self.table.item(cell.row(), COL_LEN)
        over = len(" ".join(cell.text().split())) > item["limit"]
        self.table.blockSignals(True)
        length.setText(self._length_text(item, cell.text()))
        length.setData(Qt.ItemDataRole.ForegroundRole, QBrush(WARN) if over else None)
        length.setToolTip(OVER_TIP if over else "")
        self.table.blockSignals(False)

    def _check_all(self, on: bool) -> None:
        state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        for row in range(self.table.rowCount()):
            self.table.item(row, COL_ROWS).setCheckState(state)

    def chosen(self) -> list[tuple[dict, str]]:
        """İşaretli öneriler ve (düzenlenmiş olabilecek) metinleri."""
        out: list[tuple[dict, str]] = []
        for row, item in enumerate(self.items):
            if self.table.item(row, COL_ROWS).checkState() != Qt.CheckState.Checked:
                continue
            text = " ".join(self.table.item(row, COL_NEW).text().split())
            if text:
                out.append((item, text))
        return out
