"""Seçili satırın ayrıntıları: okuma hızı, sorunlar, yeniden çevirme, alternatif çeviriler ve bölme."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .. import languages
from ..segment import CPS_SLACK
from .cue_table import format_time

OK_COLOR = QColor(76, 175, 80)
WARN_COLOR = QColor(230, 150, 30)
BAD_COLOR = QColor(220, 70, 60)


def speed_color(cps: float, limit: float) -> QColor:
    if cps > limit + CPS_SLACK:
        return BAD_COLOR
    if cps > limit * 0.85:
        return WARN_COLOR
    return OK_COLOR


class ReadingMeter(QWidget):
    """Okuma hızı çubuğu: sınır çizgisiyle birlikte; sınırın 1,5 katında dolar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cps = 0.0
        self.limit = 20.0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(160, 10)

    def set_value(self, cps: float, limit: float) -> None:
        self.cps, self.limit = cps, max(1.0, limit)
        self.update()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 1.5, -0.5, -1.5)
        track = QColor(self.palette().color(QPalette.ColorRole.Text))
        track.setAlpha(40)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(rect, 3, 3)
        full = self.limit * 1.5
        if self.cps > 0:
            fill = QRectF(rect)
            fill.setWidth(rect.width() * min(1.0, self.cps / full))
            painter.setBrush(speed_color(self.cps, self.limit))
            painter.drawRoundedRect(fill, 3, 3)
        x = rect.left() + rect.width() * (self.limit / full)
        painter.setPen(self.palette().color(QPalette.ColorRole.Text))
        painter.drawLine(int(x), 0, int(x), self.height())


class LinePanel(QFrame):
    """Altyazı listesinde seçili satırın altında açılan ayrıntılar: okuma hızı, sorunlar, konuşmacı,
    yeniden çevirme, alternatif çeviriler ve bölme."""

    retranslate_requested = Signal(int)
    alternatives_requested = Signal(int)
    split_requested = Signal(int)
    option_chosen = Signal(dict)  # {"lang", "rows": {satır: metin}, "texts": {satır: kaynak}}
    speaker_changed = Signal(int, object)  # satır, konuşmacı (None: yok)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RowDetail")
        self.details: dict | None = None
        self.busy = False
        self._result: dict | None = None
        self._result_sources: dict[int, str] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        # Başlık ve süre listede zaten görünüyor; erişilebilirlik ve testler için tutulur.
        self.title = QLabel("Satır seçilmedi")
        self.times = QLabel("")

        speeds = QGridLayout()
        speeds.setContentsMargins(0, 0, 0, 0)
        speeds.setHorizontalSpacing(8)
        speeds.setVerticalSpacing(4)
        speeds.setColumnStretch(1, 1)
        self.text_speed = QLabel("")
        self.text_meter = ReadingMeter()
        self.trans_speed = QLabel("")
        self.trans_meter = ReadingMeter()
        self.duration_label = QLabel("")
        for label in (self.text_speed, self.trans_speed, self.duration_label):
            label.setProperty("muted", True)
            label.setProperty("small", True)
        speeds.addWidget(self.trans_speed, 0, 0)
        speeds.addWidget(self.trans_meter, 0, 1)
        speeds.addWidget(self.text_speed, 1, 0)
        speeds.addWidget(self.text_meter, 1, 1)
        speeds.addWidget(self.duration_label, 0, 2)
        self.speed_box = QWidget()
        self.speed_box.setLayout(speeds)
        self.speed_box.setToolTip("Saniyede okunması gereken karakter sayısı. Çizgi, ayarlardaki sınırı "
                                  "gösterir; kırmızı çubuk sınırın aşıldığını anlatır.")
        layout.addWidget(self.speed_box)

        self.issues = QLabel("")
        self.issues.setWordWrap(True)
        self.issues.setTextFormat(Qt.TextFormat.PlainText)
        self.issues.setProperty("warn", True)
        layout.addWidget(self.issues)

        speaker_row = QHBoxLayout()
        speaker_row.setContentsMargins(0, 0, 0, 0)
        self.speaker_heading = QLabel("Konuşmacı")
        self.speaker_heading.setProperty("muted", True)
        self.speaker_combo = QComboBox()
        self.speaker_combo.setToolTip("Bu satırı kimin söylediği. Adları ⋯ → Düzen → Konuşmacı adları ile verin.")
        self.speaker_combo.activated.connect(self._on_speaker_chosen)
        speaker_row.addWidget(self.speaker_heading)
        speaker_row.addWidget(self.speaker_combo, 1)
        layout.addLayout(speaker_row)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 2, 0, 0)
        buttons.setSpacing(6)
        self.alternatives_btn = QPushButton("Seçenekler")
        self.alternatives_btn.setToolTip("Bu satırın cümlesi için birkaç farklı çeviri önerir; "
                                         "birini seçip uygulayabilirsiniz.")
        self.alternatives_btn.clicked.connect(lambda: self._request(self.alternatives_requested))
        self.retranslate_btn = QPushButton("Yeniden çevir")
        self.retranslate_btn.setToolTip(
            "Bu satırın cümlesini önbelleğe bakmadan yeniden çevirir ve listeye yazar.\n"
            "Elle düzelttiğiniz çevirinin üzerine yazılır.")
        self.retranslate_btn.clicked.connect(lambda: self._request(self.retranslate_requested))
        self.split_btn = QPushButton("Böl")
        self.split_btn.setToolTip("Oynatma noktası satırın içindeyse oradan, değilse ortasından böler (Ctrl+B)")
        self.split_btn.clicked.connect(lambda: self._request(self.split_requested, while_busy=True))
        for btn in (self.alternatives_btn, self.retranslate_btn, self.split_btn):
            btn.setProperty("mini", True)
            buttons.addWidget(btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setProperty("muted", True)
        layout.addWidget(self.status)
        self.options = QListWidget()
        self.options.setWordWrap(True)
        self.options.setToolTip("Uygulamak için çift tıklayın")
        self.options.setFixedHeight(132)
        self.options.itemDoubleClicked.connect(lambda _item: self._apply_selected())
        self.options.currentRowChanged.connect(lambda _r: self._update_buttons())
        layout.addWidget(self.options)
        self.apply_btn = QPushButton("Seçileni uygula")
        self.apply_btn.setProperty("mini", True)
        self.apply_btn.clicked.connect(self._apply_selected)
        layout.addWidget(self.apply_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.engine_note = QLabel("")  # gösterilmez; düğme ipuçlarına eklenir
        self._clear_options()
        self.show_details(None)

    # --- Durum ---

    def set_engine_note(self, text: str) -> None:
        self.engine_note.setText(text)
        for btn in (self.alternatives_btn, self.retranslate_btn):
            base = btn.toolTip().split("\n\nMotor:")[0]
            btn.setToolTip(f"{base}\n\n{text}" if text else base)

    def _set_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def set_busy(self, busy: bool, message: str | None = None) -> None:
        self.busy = busy
        if message is not None:
            self._set_status(message)
        self._update_buttons()

    def _can_translate(self) -> bool:
        d = self.details
        return bool(d and d["lang"] and d["text"].strip()
                    and not languages.same_language(d["lang"], d["source_lang"] or ""))

    def _update_buttons(self) -> None:
        ok = self._can_translate() and not self.busy
        translatable = bool(self.details and self.details["lang"])
        for btn in (self.retranslate_btn, self.alternatives_btn):
            btn.setEnabled(ok)
            btn.setVisible(translatable)
        self.split_btn.setEnabled(self.details is not None)
        self.apply_btn.setEnabled(not self.busy and self._result is not None and self.options.currentRow() >= 0
                                  and not self.options.isHidden())

    def show_details(self, details: dict | None) -> None:
        """Seçili satırın ayrıntılarını gösterir (CueTableModel.row_details çıktısı)."""
        previous = self.details["row"] if self.details else None
        self.details = details
        if details is None:
            self.title.setText("Satır seçilmedi")
            self.times.setText("Listede ya da zaman çizelgesinde bir satır seçin.")
            self.speed_box.hide()
            self.issues.setText("")
            self.issues.hide()
            self.speaker_heading.hide()
            self.speaker_combo.hide()
            self._update_buttons()
            return
        row = details["row"]
        self._show_speaker(details.get("speaker"), details.get("speakers") or [])
        self.title.setText(f"Satır {row + 1}")
        duration = f"{details['duration']:.2f}".replace(".", ",")
        self.times.setText(f"{format_time(details['start'])} → {format_time(details['end'])}  ({duration} sn)")
        limit = details["max_cps"]
        self.speed_box.show()
        self.duration_label.setText(f"{duration} sn · sınır {limit:.0f}")
        has_trans = bool(details["translation"])
        name = languages.name_of(details["source_lang"]) if details["source_lang"] else "Orijinal"
        self.text_speed.setText(f"{name} {details['text_cps']:.0f} krk/sn")
        self.text_meter.set_value(details["text_cps"], limit)
        if has_trans:
            self.trans_speed.setText(f"{languages.name_of(details['lang'])} {details['trans_cps']:.0f} krk/sn")
            self.trans_meter.set_value(details["trans_cps"], limit)
        for widget in (self.trans_speed, self.trans_meter):
            widget.setVisible(has_trans)

        lines = [f"• {issue}" for issue in details["text_issues"]]
        lines += [f"• Çeviri: {issue}" for issue in details["trans_issues"]]
        if details["unsure"]:
            lines.append("• Emin olunmayan kelimeler: " + ", ".join(details["unsure"]))
        if details["stale"]:
            lines.append("• Çeviri eski: orijinal metin ya da sözlük değişti.")
        self.issues.setText("\n".join(lines))
        self.issues.setVisible(bool(lines))

        # Alternatifler, aynı cümle birimindeki satırlarda gösterilmeye devam eder.
        if self._result is not None and (row not in self._result_sources or
                                         details["lang"] != self._result.get("lang")):
            self._clear_options()
        elif previous != row and not self.busy and self._result is None:
            self._set_status("")
        self._update_buttons()

    def _show_speaker(self, speaker: int | None, names: list[str]) -> None:
        from .speakers import speaker_icon

        visible = bool(names)
        self.speaker_heading.setVisible(visible)
        self.speaker_combo.setVisible(visible)
        if not visible:
            return
        self.speaker_combo.blockSignals(True)
        self.speaker_combo.clear()
        self.speaker_combo.addItem("— (konuşmacı yok)", None)
        for spk, name in enumerate(names):
            self.speaker_combo.addItem(speaker_icon(spk), name, spk)
        self.speaker_combo.addItem(speaker_icon(len(names)), "Yeni konuşmacı", len(names))
        self.speaker_combo.setCurrentIndex(max(0, self.speaker_combo.findData(speaker)) if speaker is not None else 0)
        self.speaker_combo.blockSignals(False)

    def _on_speaker_chosen(self, index: int) -> None:
        if self.details is not None:
            self.speaker_changed.emit(self.details["row"], self.speaker_combo.itemData(index))

    # --- İstekler ve sonuçlar ---

    def _request(self, signal, while_busy: bool = False) -> None:
        if self.details is not None and (while_busy or not self.busy):
            signal.emit(self.details["row"])

    def _clear_options(self) -> None:
        self._result = None
        self._result_sources = {}
        self.options.clear()
        self.options.hide()
        self.apply_btn.hide()
        if not self.busy:
            self._set_status("")

    def show_alternatives(self, result: dict, sources: dict[int, str]) -> None:
        """Alternatif çevirileri listeler; sources: isteğin yapıldığı andaki birim satırları ve metinleri."""
        self._clear_options()
        self._result = result
        self._result_sources = dict(sources)
        options = result.get("options") or []
        for option in options:
            item = QListWidgetItem(option["text"])
            item.setToolTip(option["text"])
            self.options.addItem(item)
        if options:
            self.options.setCurrentRow(0)
            self.options.show()
            self.apply_btn.show()
            unit = sorted(sources)
            span = (f"satır {unit[0] + 1}–{unit[-1] + 1} (tek cümle)" if len(unit) > 1
                    else f"satır {unit[0] + 1}")
            self._set_status(f"{len(options)} seçenek · {span}. Uygulamak için çift tıklayın.")
        else:
            self._set_status("Çeviri motoru seçenek döndürmedi.")
        self._update_buttons()

    def _apply_selected(self) -> None:
        index = self.options.currentRow()
        if self._result is None or not (0 <= index < len(self._result["options"])) or self.busy:
            return
        option = self._result["options"][index]
        self.option_chosen.emit({
            "lang": self._result.get("lang", ""),
            "rows": {int(k): v for k, v in option["rows"].items()},
            "texts": dict(self._result_sources),
        })
