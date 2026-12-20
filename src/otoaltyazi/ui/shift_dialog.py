"""Altyazıların zamanını topluca kaydırma penceresi."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

from ..models import Project
from .cue_table import format_time

MAX_SHIFT = 36000.0  # sn


class ShiftDialog(QDialog):
    """row: seçili satır (-1: yok); position: oynatma noktası (sn)."""

    def __init__(self, project: Project, row: int, position: float, parent=None):
        super().__init__(parent)
        self.project, self.row, self.position = project, row, position
        self.setWindowTitle("Altyazıları kaydır")
        self.setMinimumWidth(460)

        intro = QLabel("Artı değer altyazıları geciktirir, eksi değer öne alır.")
        intro.setWordWrap(True)
        self.spin = QDoubleSpinBox()
        self.spin.setDecimals(2)
        self.spin.setSingleStep(0.1)
        self.spin.setSuffix(" sn")
        self.spin.setAccessibleName("Kaydırma süresi")
        self.sync_btn = QPushButton("Seçili satırı oynatma noktasına getir")
        self.sync_btn.setToolTip("Videoyu konuşmanın başladığı ana getirin ve o konuşmanın satırını seçin; "
                                 "gereken süre kendiliğinden hesaplanır.")
        self.sync_btn.setEnabled(row >= 0)
        self.all_radio = QRadioButton("Bütün satırlar")
        self.after_radio = QRadioButton(f"{row + 1}. satır ve sonrası" if row >= 0 else "Seçili satır ve sonrası")
        self.after_radio.setEnabled(row > 0)
        self.all_radio.setChecked(True)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setProperty("muted", True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText("Kaydır")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        line = QHBoxLayout()
        line.addWidget(self.spin)
        line.addWidget(self.sync_btn, 1)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.addWidget(intro)
        layout.addLayout(line)
        for widget in (self.all_radio, self.after_radio, self.note, buttons):
            layout.addWidget(widget)

        self.all_radio.toggled.connect(self._refresh)
        self.spin.valueChanged.connect(self._refresh)
        self.sync_btn.clicked.connect(self._sync)
        self._refresh()
        self.spin.setFocus()
        self.spin.selectAll()

    def first_row(self) -> int:
        return self.row if self.after_radio.isChecked() else 0

    def delta(self) -> float:
        return round(self.spin.value(), 2)

    def _sync(self) -> None:
        self.spin.setValue(self.position - self.project.cues[self.row].start)

    def _refresh(self, *_args) -> None:
        first = self.first_row()
        low = self.project.min_shift(first)
        self.spin.setRange(low, MAX_SHIFT)
        delta = self.delta()
        self.ok_btn.setEnabled(abs(delta) >= 0.01)
        shown = max(self.row, first)
        start = self.project.cues[shown].start
        lines = [f"{shown + 1}. satırın başlangıcı: {format_time(start)} → "
                 f"{format_time(max(0.0, start + delta))}"]
        if delta <= low + 0.005:
            lines.append("Daha fazla öne alınamaz: ilk satır videonun başından taşardı. Gerekirse o satırı silin."
                         if first == 0
                         else "Daha fazla öne alınamaz: önceki satıra dayanıyor.")
        elif first == 0 and min(c.start for c in self.project.cues) + delta < -0.005:
            lines.append("İlk satırın başı videodan önceye denk geliyor; o kısmı kırpılacak.")
        end = max(c.end for c in self.project.cues[first:]) + delta
        if delta > 0 and self.project.duration and end > self.project.duration + 0.05:
            lines.append("Son satırlar videonun bitişinden sonraya kalacak.")
        self.note.setText("\n".join(lines))
