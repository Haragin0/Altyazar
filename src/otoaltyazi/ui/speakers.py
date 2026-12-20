"""Konuşmacı renkleri ve konuşmacı adlarını düzenleme penceresi."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from ..models import Project

# Açık ve koyu temada ayırt edilebilen, renk körlüğüne görece dayanıklı sıra (Okabe–Ito'dan uyarlandı).
SPEAKER_COLORS = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9", "#D55E00", "#8C6BB1", "#7F7F7F"]

_icons: dict[int, QIcon] = {}


def speaker_color(speaker: int) -> QColor:
    return QColor(SPEAKER_COLORS[speaker % len(SPEAKER_COLORS)])


def speaker_icon(speaker: int) -> QIcon:
    """Konuşmacıyı gösteren küçük renkli daire."""
    icon = _icons.get(speaker)
    if icon is None:
        pix = QPixmap(12, 12)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(speaker_color(speaker))
        painter.drawEllipse(1, 1, 10, 10)
        painter.end()
        icon = _icons[speaker] = QIcon(pix)
    return icon


class SpeakerNamesDialog(QDialog):
    """Konuşmacılara ad verir; adlar dışa aktarımda "Ad: …" stilinde ve listede kullanılır."""

    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Konuşmacı adları")
        self.project = project
        layout = QVBoxLayout(self)
        count = project.speaker_count()
        info = QLabel("Konuşmacılara ad verin. Altyazıda adlar, Dışa aktarma bölümündeki konuşmacı gösterimi "
                      "\"adı\" seçiliyse görünür." if count else
                      "Bu projede konuşmacı ayrımı yapılmamış. Düzen → Konuşmacıları ayır ile yapabilirsiniz.")
        info.setWordWrap(True)
        layout.addWidget(info)
        form = QFormLayout()
        self.edits: list[QLineEdit] = []
        for spk in range(count):
            edit = QLineEdit(project.speaker_names[spk] if spk < len(project.speaker_names) else "")
            edit.setPlaceholderText(f"Konuşmacı {spk + 1}")
            lines = sum(1 for c in project.cues if c.speaker == spk)
            label = QWidget()
            row = QHBoxLayout(label)
            row.setContentsMargins(0, 0, 0, 0)
            dot = QLabel()
            dot.setPixmap(speaker_icon(spk).pixmap(12, 12))
            row.addWidget(dot)
            row.addWidget(QLabel(f"Konuşmacı {spk + 1} ({lines} satır)"))
            form.addRow(label, edit)
            self.edits.append(edit)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def names(self) -> list[str]:
        names = [e.text().strip() for e in self.edits]
        while names and not names[-1]:
            names.pop()
        return names
