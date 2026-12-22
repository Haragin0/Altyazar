"""Karşılama ekranı (kurulum sihirbazı): ana pencerenin içinde, tamamını kaplayan adımlı akış.

Adımlar: tanıtım, sistem kontrolü, konuşma tanıma modeli, çeviri, altyazı şablonu ve özet. Seçimler ancak son
adımdaki düğmeyle uygulanır (``accepted``); "Şimdilik geç" hiçbir ayarı değiştirmez (``skipped``).
"""

from __future__ import annotations

import copy
import math

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QAction, QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import (
    QAbstractButton,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_DISPLAY_NAME, config, languages, profiles, whisper_models
from ..translate.nllb import model_ready as nllb_ready
from . import icons, motion, ui_state
from .controls import SettingsGroup, SwitchRow, _mix
from .settings_dialog import DoctorPanel, LlmPrepareDialog, NllbPrepareDialog
from .templates import TemplateCard, ordered_profiles

# Model → (kart adı, açıklama, indirme boyutu)
WHISPER_OPTIONS = {
    "large-v3": ("En doğru", "NVIDIA ekran kartı olan bilgisayarlar için.", "~3 GB"),
    "large-v3-turbo": ("Dengeli", "Ekran kartı yoksa ya da belleği azsa. Doğruluğu en iyiye yakın.", "~1,6 GB"),
    "medium": ("Orta", "Daha küçük indirme, daha çok hata.", "~1,5 GB"),
    "small": ("En hızlı", "Zayıf bilgisayarlar için. Belirgin şekilde daha çok hata yapar.", "~0,5 GB"),
}
# 1 saatlik videonun ekran kartı olmadan süresi (Ryzen 5 5500 ölçümünden; docs/olcumler.md "Ekran kartı olmadan")
CPU_MINUTES = {"large-v3": 75, "large-v3-turbo": 45, "medium": 40, "small": 15}

CONTENT_WIDTH = 760
RAIL_WIDTH = 264


def _label(text: str = "", *, muted: bool = False, small: bool = False, name: str = "") -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    if name:
        label.setObjectName(name)
    if muted:
        label.setProperty("muted", True)
    if small:
        label.setProperty("small", True)
    return label


def gpu_ok(checks: list[dict]) -> bool | None:
    """Kontrol sonuçlarına göre GPU kullanılabilir mi? Kontrol yoksa None."""
    for check in checks:
        if str(check.get("name", "")).startswith("GPU"):
            return check.get("status") == "ok"
    return None


class IconLabel(QLabel):
    """Yuvarlak köşeli zemin üzerinde tema renkli simge."""

    def __init__(self, icon: str, color: str = "accent", box: int = 40, size: int = 20):
        super().__init__()
        self._icon, self._color, self._size = icon, color, size
        self.setFixedSize(box, box)

    def set_icon(self, icon: str, color: str) -> None:
        self._icon, self._color = icon, color
        self.update()

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        chip = QColor(t[self._color])
        chip.setAlphaF(0.15)
        path = QPainterPath()
        radius = self.width() * 0.3
        path.addRoundedRect(QRectF(self.rect()), radius, radius)
        painter.fillPath(path, chip)
        pm = icons.pixmap(self._icon, t[self._color], self._size)
        center, half = QRectF(self.rect()).center(), self._size / 2
        painter.drawPixmap(QRectF(center.x() - half, center.y() - half, self._size, self._size), pm, QRectF(pm.rect()))


class OptionCard(QAbstractButton):
    """Tek seçimlik kart: ad, isteğe bağlı rozet, satıra sığmayınca alta geçen açıklama ve ayrıntı satırı."""

    def __init__(self, title: str, text: str = "", detail: str = "", parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(46, 13, 16, 13)
        layout.setSpacing(3)
        head = QHBoxLayout()
        head.setSpacing(8)
        self.title_label = QLabel(title)
        self.title_label.setObjectName("OptionTitle")
        self.badge = QLabel("")
        self.badge.setObjectName("OptionBadge")
        self.badge.hide()
        head.addWidget(self.title_label)
        head.addWidget(self.badge)
        head.addStretch(1)
        layout.addLayout(head)
        self.text_label = _label(text, muted=True)
        self.detail_label = _label(detail, muted=True, small=True)
        layout.addWidget(self.text_label)
        layout.addWidget(self.detail_label)
        layout.addStretch(1)
        self.detail_label.setVisible(bool(detail))
        for label in (self.title_label, self.badge, self.text_label, self.detail_label):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_badge(self, text: str) -> None:
        self.badge.setText(text)
        self.badge.setVisible(bool(text))

    def set_detail(self, text: str) -> None:
        self.detail_label.setText(text)
        self.detail_label.setVisible(bool(text))

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        accent = QColor(t["accent"])
        checked, enabled = self.isChecked(), self.isEnabled()
        hover = self.underMouse() and enabled
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        painter.fillPath(path, QColor(t["surface2"] if hover else t["surface"]))
        if checked:
            tint = QColor(accent)
            tint.setAlphaF(0.12)
            painter.fillPath(path, tint)
        border = accent if checked or self.hasFocus() else _mix(QColor(t["line2"]), accent, 0.6 if hover else 0.0)
        painter.setPen(QPen(border, 2 if checked else 1))
        painter.drawPath(path)
        # Seçim düğmesi: başlık satırının ortasında
        y = self.title_label.geometry().center().y() + 0.5
        dot = QRectF(rect.left() + 16, y - 9, 18, 18)
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(dot)
            pm = icons.pixmap("check", t["accent_text"], 12)
            painter.drawPixmap(QRectF(dot.center().x() - 6, dot.center().y() - 6, 12, 12), pm, QRectF(pm.rect()))
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(t["muted"] if enabled else t["line2"]), 1.5))
            painter.drawEllipse(dot.adjusted(1, 1, -1, -1))


class HeroArt(QWidget):
    """Tanıtım görseli: video karesi, ses dalgası ve dilden dile geçen altyazı."""

    CAPTIONS = ("Merhaba, kanalıma hoş geldiniz!", "Hello, welcome to my channel!",
                "Hallo, willkommen auf meinem Kanal!", "¡Hola, les doy la bienvenida a mi canal!")
    SECONDS = 2.6  # her altyazının ekranda kalma süresi

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(230)
        self.setAccessibleName("Altyazısı farklı dillere çevrilen örnek video")
        self._time = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(self.SECONDS * len(self.CAPTIONS))
        self._anim.setDuration(int(self.SECONDS * len(self.CAPTIONS) * 1000))
        self._anim.setLoopCount(-1)
        self._anim.valueChanged.connect(self._tick)

    def _tick(self, value) -> None:
        self._time = float(value)
        self.update()

    def showEvent(self, event) -> None:
        if motion.ENABLED:
            self._anim.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:
        self._anim.stop()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        from .theme import DARK

        accent = QColor(DARK["accent"])  # sahne iki temada da koyu
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, 20, 20)
        painter.setPen(Qt.PenStyle.NoPen)
        sky = QLinearGradient(rect.topLeft(), rect.bottomRight())
        sky.setColorAt(0.0, QColor("#39477A"))
        sky.setColorAt(0.55, QColor("#222A44"))
        sky.setColorAt(1.0, QColor("#12151F"))
        painter.fillPath(path, sky)
        sun = QColor(accent)
        sun.setAlphaF(0.5)
        painter.setBrush(sun)
        painter.drawEllipse(QRectF(rect.width() * 0.76, 34, 58, 58))
        for base, alpha in ((0.42, 16), (0.3, 24)):
            hill = QPainterPath()
            hill.moveTo(0, rect.height())
            hill.lineTo(0, rect.height() * (1 - base))
            hill.cubicTo(rect.width() * 0.3, rect.height() * (0.75 - base), rect.width() * 0.6,
                         rect.height() * (1.15 - base), rect.width(), rect.height() * (0.9 - base))
            hill.lineTo(rect.width(), rect.height())
            painter.setBrush(QColor(255, 255, 255, alpha))
            painter.drawPath(hill.intersected(path))
        # Ses dalgası: konuşma sürerken oynayan çubuklar
        bars, gap, width = 41, 5.0, 3.0
        left = rect.center().x() - (bars * (width + gap) - gap) / 2
        # Döngü boyunca tam sayıda tur atılır: başa sararken sıçramaz
        phase = 2 * math.pi * self._time / (self.SECONDS * len(self.CAPTIONS))
        for i in range(bars):
            envelope = math.exp(-((i - bars / 2) / (bars / 3.2)) ** 2)
            wave = abs(math.sin(8 * phase + i * 0.9) * 0.6 + math.sin(5 * phase + i * 0.37) * 0.4)
            h = 5 + 46 * envelope * wave
            bar = QColor("#FFFFFF") if i % 3 else _mix(accent, QColor("#FFFFFF"), 0.35)
            bar.setAlphaF(0.75)
            painter.setBrush(bar)
            painter.drawRoundedRect(QRectF(left + i * (width + gap), rect.height() * 0.46 - h / 2, width, h), 1.5, 1.5)
        # Altyazı: yeni dile geçerken kısa süre soluklaşır
        index = int(self._time / self.SECONDS) % len(self.CAPTIONS)
        inside = self._time % self.SECONDS
        running = self._anim.state() == QVariantAnimation.State.Running
        alpha = min(1.0, inside / 0.25, (self.SECONDS - inside) / 0.25) if running else 1.0
        font = QFont(self.font())
        font.setPointSizeF(self.font().pointSizeF() + 5)
        font.setBold(True)
        metrics = QFontMetrics(font)
        text = metrics.elidedText(self.CAPTIONS[index], Qt.TextElideMode.ElideRight, int(rect.width() - 60))
        box_w, box_h = metrics.horizontalAdvance(text) + 32, metrics.height() + 14
        box = QRectF(rect.center().x() - box_w / 2, rect.bottom() - box_h - 22, box_w, box_h)
        painter.setOpacity(max(0.0, alpha))
        painter.setBrush(QColor(0, 0, 0, 170))
        painter.drawRoundedRect(box, 10, 10)
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, text)


class StepItem(QAbstractButton):
    """Soldaki adım listesinin satırı; yalnızca görülmüş adımlara tıklanabilir."""

    def __init__(self, number: int, title: str):
        super().__init__()
        self.number, self.title = number, title
        self.current = self.done = False
        self.setAccessibleName(title)
        self.setFixedHeight(46)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def set_state(self, *, current: bool, done: bool, reachable: bool) -> None:
        self.current, self.done = current, done
        self.setEnabled(reachable)
        self.setCursor(Qt.CursorShape.PointingHandCursor if reachable and not current else Qt.CursorShape.ArrowCursor)
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(200, 46)

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0, 2, 0, -2)
        if self.current or (self.underMouse() and self.isEnabled()):
            path = QPainterPath()
            path.addRoundedRect(rect, 12, 12)
            painter.fillPath(path, QColor(t["raised"] if self.current else t["surface2"]))
        circle = QRectF(rect.left() + 12, rect.center().y() - 12, 24, 24)
        font = QFont(self.font())
        font.setBold(True)
        painter.setFont(font)
        if self.current or self.done:
            fill = QColor(t["accent"])
            fill.setAlphaF(1.0 if self.current else 0.2)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawEllipse(circle)
        else:
            painter.setPen(QPen(QColor(t["line2"]), 1.4))
            painter.drawEllipse(circle.adjusted(1, 1, -1, -1))
        if self.done and not self.current:
            pm = icons.pixmap("check", t["accent"], 14)
            painter.drawPixmap(QRectF(circle.center().x() - 7, circle.center().y() - 7, 14, 14), pm, QRectF(pm.rect()))
        else:
            painter.setPen(QColor(t["accent_text"] if self.current else t["muted"]))
            painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, str(self.number))
        font.setBold(self.current)
        painter.setFont(font)
        painter.setPen(QColor(t["text"] if self.current else t["muted"]))
        painter.drawText(rect.adjusted(48, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                         self.title)


class Page(QWidget):
    """Bir adım: başlık, alt başlık ve içerik (``self.body``)."""

    step = ""

    def __init__(self, title: str, subtitle: str):
        super().__init__()
        self.setObjectName("PanelBody")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(14)
        head = QVBoxLayout()
        head.setSpacing(4)
        head.addWidget(_label(title, name="OnboardingTitle"))
        head.addWidget(_label(subtitle, muted=True, name="OnboardingSubtitle"))
        self.body.addLayout(head)
        self.body.addSpacing(8)

    def initializePage(self) -> None:
        """Adım her açıldığında çağrılır."""

    def validatePage(self) -> bool:
        """Yanlışsa sonraki adıma geçilmez."""
        return True


class IntroPage(Page):
    step = "Hoş geldiniz"

    def __init__(self):
        super().__init__("Videolarınıza altyazı ekleyin",
                         "Birkaç seçimle uygulamayı bilgisayarınıza göre ayarlayalım.")
        self.body.addWidget(HeroArt())
        for icon, title, text in (
            ("wave", "Konuşmayı yazıya döker", "Kelimelerin zamanını bulur ve okunması kolay satırlara böler."),
            ("translate", "Seçtiğiniz dile çevirir", "Bilgisayarınızda ya da isterseniz DeepL ile."),
            ("monitor", "Videolarınız bilgisayarınızda kalır",
             "İnternete video gönderilmez. DeepL'i seçerseniz yalnızca altyazı metni DeepL'e gider."),
        ):
            row = QHBoxLayout()
            row.setSpacing(14)
            row.addWidget(IconLabel(icon), 0, Qt.AlignmentFlag.AlignTop)
            texts = QVBoxLayout()
            texts.setSpacing(1)
            texts.addWidget(_label(title, name="OptionTitle"))
            texts.addWidget(_label(text, muted=True))
            row.addLayout(texts, 1)
            self.body.addLayout(row)
        self.body.addStretch(1)


class CheckRow(QWidget):
    """Sistem kontrolünün tek sonucu: durum simgesi, bileşen, açıklama ve varsa öneri."""

    ICONS = {"ok": ("check", "ok"), "warn": ("minus", "warn"), "fail": ("x", "danger")}
    WORDS = {"ok": "Hazır", "warn": "Bilgi", "fail": "Sorun"}

    def __init__(self, check: dict):
        super().__init__()
        status = str(check.get("status"))
        icon, color = self.ICONS.get(status, ("minus", "muted"))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(12)
        mark = IconLabel(icon, color, box=28, size=15)
        mark.setAccessibleName(self.WORDS.get(status, ""))
        mark.setToolTip(self.WORDS.get(status, ""))
        layout.addWidget(mark, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        texts.addWidget(_label(str(check.get("name", ""))))
        for text in (check.get("detail"), check.get("hint")):
            if text:
                line = _label(str(text), muted=True, small=True)
                line.setTextFormat(Qt.TextFormat.PlainText)
                line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                texts.addWidget(line)
        layout.addLayout(texts, 1)


class CheckPage(Page):
    step = "Bilgisayarınız"

    def __init__(self):
        super().__init__("Bilgisayarınıza bakalım",
                         "Önerilen ayarlar bu sonuçlara göre seçilir. Beklemeden devam edebilirsiniz.")
        self.verdict = QFrame()
        self.verdict.setObjectName("Card")
        row = QHBoxLayout(self.verdict)
        row.setContentsMargins(16, 14, 16, 14)
        row.setSpacing(14)
        self.verdict_icon = IconLabel("bolt", box=44, size=22)
        row.addWidget(self.verdict_icon, 0, Qt.AlignmentFlag.AlignTop)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        self.verdict_title = _label("", name="OptionTitle")
        self.verdict_text = _label("", muted=True)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        texts.addWidget(self.verdict_title)
        texts.addWidget(self.verdict_text)
        texts.addWidget(self.busy)
        row.addLayout(texts, 1)
        self.body.addWidget(self.verdict)
        self.list_holder = QVBoxLayout()
        self.body.addLayout(self.list_holder)
        self.group: SettingsGroup | None = None
        self.panel = DoctorPanel(self, autostart=False)
        self.panel.table.hide()  # sonuçlar tablo yerine satırlar hâlinde gösterilir
        self.panel.status.setText("")
        self.panel.started.connect(self._on_started)
        self.panel.checked.connect(self.show_checks)
        self.panel.worker.finished.connect(self._on_worker_finished)
        self.body.addWidget(self.panel)
        self.body.addStretch(1)
        self._set_verdict("bolt", "accent", "Sistem kontrolü yapılmadı", "Aşağıdaki düğmeyle başlatabilirsiniz.")

    def _set_verdict(self, icon: str, color: str, title: str, text: str, busy: bool = False) -> None:
        self.verdict_icon.set_icon(icon, color)
        self.verdict_title.setText(title)
        self.verdict_text.setText(text)
        self.verdict_text.setVisible(bool(text))
        self.busy.setVisible(busy)

    def _clear(self) -> None:
        if self.group is not None:
            self.list_holder.removeWidget(self.group)
            self.group.hide()
            self.group.deleteLater()
            self.group = None

    def _on_started(self) -> None:
        self._clear()
        self.panel.status.setText("")  # durum üstteki kartta yazıyor
        self._set_verdict("bolt", "accent", "Kontrol ediliyor…", "Yarım dakika kadar sürebilir.", True)

    def _on_worker_finished(self, ok: bool, _result: dict, _error: str) -> None:
        if not ok:
            self._set_verdict("x", "danger", "Kontrol tamamlanamadı",
                              "Kuruluma devam edebilir, kontrolü sonra Araçlar menüsünden yineleyebilirsiniz.")

    def show_checks(self, checks: list[dict]) -> None:
        self._clear()
        gpu = gpu_ok(checks)
        installable = any(c.get("action") == "gpu" for c in checks)
        if gpu:
            self._set_verdict("bolt", "ok", "Ekran kartınız kullanılacak",
                              "1 saatlik bir video birkaç dakikada yazıya dökülür.")
        elif installable:
            self._set_verdict("bolt", "warn", "Ekran kartınız var, desteği eksik",
                              "Aşağıdaki “GPU desteğini kur” ile hızlandırabilirsiniz. Kurmazsanız işlemci kullanılır.")
        elif gpu is False:
            self._set_verdict("gear", "accent", "İşlemciniz kullanılacak",
                              "Kullanılabilir NVIDIA ekran kartı bulunamadı. Uygulama çalışır ama daha yavaştır; "
                              "uygun modeli sonraki adımda öneriyoruz.")
        else:
            self._set_verdict("check", "ok", "Kontrol tamamlandı", "")
        self.group = SettingsGroup("Ayrıntılar", "log")
        for check in checks:
            self.group.add_widget(CheckRow(check))
        self.list_holder.addWidget(self.group)


class TranscribePage(Page):
    step = "Konuşma tanıma"

    def __init__(self, settings: config.Settings):
        super().__init__("Konuşma nasıl yazıya dökülsün?",
                         "Seçtiğiniz model ilk videoda bir kez indirilir, sonra internet gerekmez.")
        self.group = QButtonGroup(self)
        self.buttons: dict[str, OptionCard] = {}
        grid = QGridLayout()
        grid.setSpacing(12)
        for n, (value, (title, text, size)) in enumerate(WHISPER_OPTIONS.items()):
            card = OptionCard(title, text, f"{value} · {size} indirme")
            self.group.addButton(card)
            self.buttons[value] = card
            grid.addWidget(card, n // 2, n % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self.body.addLayout(grid)
        self.recommend = _label("", muted=True)
        self.recommend.hide()
        self.body.addWidget(self.recommend)

        box = SettingsGroup("Videolarınızın dili", "globe")
        self.source_combo = QComboBox()
        self.source_combo.addItem("Otomatik algıla (önerilen)", "auto")
        for lang in languages.source_languages():
            self.source_combo.addItem(lang.name, lang.whisper)
        self.source_combo.setCurrentIndex(max(0, self.source_combo.findData(settings.source_lang)))
        box.add_row("Çoğunlukla konuşulan dil", self.source_combo,
                    "Hep aynı dildeyse seçin; kısa ya da gürültülü videolarda yanlış algılamayı önler.")
        self.lang_checks: dict[str, SwitchRow] = {}
        chosen = settings.language_models or {}
        for info in whisper_models.LANGUAGE_MODELS:
            row = SwitchRow(info.title, info.subtitle)
            row.setToolTip(info.tooltip)
            row.setChecked(bool(chosen.get(info.language)))
            self.lang_checks[info.language] = row
            box.add_widget(row)
        self.body.addWidget(box)
        self.lang_hint = _label("", muted=True, small=True)
        self.lang_hint.hide()
        self.body.addWidget(self.lang_hint)
        self.body.addStretch(1)
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        self.buttons.get(settings.whisper_model, self.buttons["large-v3"]).setChecked(True)
        self._has_gpu: bool | None = None
        self._touched = False  # kullanıcı kart seçtiyse geç biten kontrol seçimini değiştirmez
        self.group.buttonClicked.connect(self._on_clicked)

    def _on_clicked(self, *_args) -> None:
        self._touched = True

    def _on_source_changed(self, *_args) -> None:
        """Videolar çoğunlukla dile özel modeli olan bir dildeyse o modeli öner (büyük modeller GPU varken)."""
        info = whisper_models.language_model(self.source_combo.currentData() or "")
        if info is not None and (self._has_gpu is not False or not info.needs_gpu):
            self.lang_checks[info.language].setChecked(True)
            self.lang_hint.setText(f"{languages.name_of(info.language)} videolar için {info.title.split()[-1]} "
                                   "seçildi; diğer dillerde yukarıdaki model çalışır.")
        else:
            self.lang_hint.setText("")
        self.lang_hint.setVisible(bool(self.lang_hint.text()))

    def apply_gpu(self, has_gpu: bool | None) -> None:
        """Kontrol sonucuna göre öneri: GPU varsa large-v3, yoksa large-v3-turbo.

        CPU ölçümü (Ryzen 5 5500, Türkçe FLEURS): turbo gerçek zamanın 1,35 katı hızda %6,7 WER;
        large-v3 0,8 kat / %6,4, medium 1,4 kat / %9,3, small 3,9 kat / %16,6.
        """
        self._has_gpu = has_gpu
        best = {True: "large-v3", False: "large-v3-turbo"}.get(has_gpu)
        for value, card in self.buttons.items():
            card.set_badge("Önerilen" if value == best else "")
            detail = f"{value} · {WHISPER_OPTIONS[value][2]} indirme"
            card.set_detail(detail + (f" · 1 saatlik video ~{CPU_MINUTES[value]} dk" if has_gpu is False else ""))
        if has_gpu is False:
            self.recommend.setText("Ekran kartı kullanılamadığı için işlemler işlemcide (CPU) yapılır. Süreler bir "
                                   "masaüstü bilgisayarda ölçüldü; dizüstünde daha uzun olabilir.")
            if self.buttons["large-v3"].isChecked() and not self._touched:
                self.buttons["large-v3-turbo"].setChecked(True)
            for info in whisper_models.LANGUAGE_MODELS:  # büyük dile özel modeller CPU'da çok yavaş
                if info.needs_gpu:
                    self.lang_checks[info.language].setChecked(False)
            self.lang_hint.setText("")
            self.lang_hint.hide()
        else:
            self.recommend.setText("")
        self.recommend.setVisible(bool(self.recommend.text()))

    def model(self) -> str:
        return next(v for v, b in self.buttons.items() if b.isChecked())


class TranslatePage(Page):
    step = "Çeviri"

    def __init__(self, settings: config.Settings):
        super().__init__("Altyazılar hangi dile çevrilsin?",
                         "Birden çok dili sonradan her video için ayrıca seçebilirsiniz.")
        self.settings = settings
        box = SettingsGroup("Hedef dil", "translate")
        self.target_combo = QComboBox()
        self.target_combo.addItem("Çeviri yapma (yalnızca transkript)", "")
        for lang in sorted(languages.target_languages("nllb"), key=lambda lang: lang.name):
            self.target_combo.addItem(lang.name, lang.code)
        first = settings.target_langs[0] if settings.target_langs else ""
        self.target_combo.setCurrentIndex(max(0, self.target_combo.findData(first)))
        box.add_row("Çeviri dili", self.target_combo)
        self.body.addWidget(box)

        self.engines = QWidget()
        engines = QVBoxLayout(self.engines)
        engines.setContentsMargins(0, 4, 0, 0)
        engines.setSpacing(10)
        engines.addWidget(_label("Çeviriyi ne yapsın?", name="SectionTitle"))
        self.group = QButtonGroup(self)
        self.llm_btn = OptionCard("Yerel dil modeli", "Çevrimdışı. Ölçümlerimizde en iyi Türkçe çeviri. "
                                                      "NVIDIA ekran kartı gerekir.")
        self.nllb_btn = OptionCard("NLLB-200", "Çevrimdışı ve ücretsiz, 200 dil. Ekran kartı olmadan da kullanılabilir. "
                                               "Lisansı ticari kullanıma izin vermez.")
        self.deepl_btn = OptionCard("DeepL", "İnternet üzerinden, akıcı çeviri. API anahtarı gerekir "
                                             "(ücretsiz planda ayda 500.000 karakter).")
        self.llm_prepare = QPushButton("Şimdi hazırla…")
        self.llm_prepare.setToolTip("llama.cpp (~377 MB) ve model (~5 GB) indirilir.")
        self.llm_prepare.clicked.connect(self._prepare_llm)
        self.nllb_prepare = QPushButton("Şimdi hazırla…")
        self.nllb_prepare.setToolTip("NLLB 1.3B için ~5,5 GB indirilir; sonuç ~1,4 GB yer kaplar.")
        self.nllb_prepare.clicked.connect(self._prepare_nllb)
        for card, prepare in ((self.llm_btn, self.llm_prepare), (self.nllb_btn, self.nllb_prepare),
                              (self.deepl_btn, None)):
            self.group.addButton(card)
            row = QHBoxLayout()
            row.setSpacing(10)
            row.addWidget(card, 1)
            if prepare is not None:
                row.addWidget(prepare)
            engines.addLayout(row)
        self.key_box = SettingsGroup("DeepL anahtarı", "globe")
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_edit.setPlaceholderText("Kayıtlı anahtar var" if config.get_deepl_key() else "API anahtarını yapıştırın")
        self.key_box.add_row("API anahtarı", self.key_edit,
                             "deepl.com/pro-api adresinden alınır. Windows Kimlik Bilgisi Yöneticisi'nde saklanır.")
        self.key_error = _label("DeepL için anahtar gerekli. Anahtarı girin ya da başka bir seçenek seçin.")
        self.key_error.setProperty("warn", True)
        self.key_error.setContentsMargins(10, 0, 10, 4)
        self.key_error.hide()
        self.key_box.rows.addWidget(self.key_error)
        self.key_edit.textChanged.connect(lambda _text: self.key_error.hide())
        engines.addWidget(self.key_box)
        self.body.addWidget(self.engines)
        self.body.addStretch(1)

        self.target_combo.currentIndexChanged.connect(self._update)
        self.group.buttonToggled.connect(self._update)
        {"llm": self.llm_btn, "deepl": self.deepl_btn}.get(settings.engine, self.nllb_btn).setChecked(True)
        self._refresh_readiness()
        self._update()

    def _refresh_readiness(self) -> None:
        from ..translate.llm import LLM_MODELS

        llm_ready = config.llm_ready(self.settings)
        info = LLM_MODELS.get(self.settings.llm_model)
        size = f" (~{info.size})" if info else ""
        name = self.settings.llm_model.removesuffix(".gguf")
        self.llm_btn.setEnabled(llm_ready)
        self.llm_btn.set_badge("Hazır" if llm_ready else "")
        self.llm_btn.set_detail(name if llm_ready else
                                f"Önce bir kez indirilmeli: {name}{size} ve llama.cpp (~377 MB).")
        self.llm_prepare.setVisible(not llm_ready)
        ready = self.nllb_is_ready()
        self.nllb_btn.set_badge("Hazır" if ready else "")
        self.nllb_btn.set_detail("" if ready else "Önce bir kez hazırlanmalı: ~5,5 GB indirme, ~1,4 GB yer.")
        self.nllb_prepare.setVisible(not ready)
        if not llm_ready and self.llm_btn.isChecked():
            self.nllb_btn.setChecked(True)

    def nllb_is_ready(self) -> bool:
        return bool(nllb_ready(self.settings.resolved_models_dir() / self.settings.nllb_model))

    def _prepare_llm(self) -> None:
        dialog = LlmPrepareDialog(self.settings, self)
        dialog.exec()
        self._refresh_readiness()
        if dialog.succeeded and self.llm_btn.isEnabled():
            self.llm_btn.setChecked(True)

    def _prepare_nllb(self) -> None:
        NllbPrepareDialog(self.settings, self).exec()
        fresh = config.load_settings()
        self.settings.nllb_model = fresh.nllb_model
        self._refresh_readiness()

    def _update(self, *_args) -> None:
        self.engines.setVisible(bool(self.target_combo.currentData()))
        self.key_box.setVisible(self.deepl_btn.isChecked())

    def engine(self) -> str:
        if self.llm_btn.isChecked():
            return "llm"
        return "deepl" if self.deepl_btn.isChecked() else "nllb"

    def validatePage(self) -> bool:
        if not self.target_combo.currentData():
            return True  # çeviri yok: motor sorulmaz
        if self.engine() == "deepl" and not (self.key_edit.text().strip() or config.get_deepl_key()):
            self.key_error.show()
            self.key_edit.setFocus()
            return False
        return True


class ProfilePage(Page):
    step = "Altyazı görünümü"

    def __init__(self, settings: config.Settings):
        super().__init__("En çok ne tür video hazırlıyorsunuz?",
                         "Satır uzunluğu, okuma hızı ve altyazının yeri buna göre ayarlanır.")
        self.group = QButtonGroup(self)
        self.buttons: dict[str, TemplateCard] = {}
        current = profiles.matching_profile(settings) or "youtube"
        grid = QGridLayout()
        grid.setSpacing(14)
        for n, profile in enumerate(ordered_profiles()):  # yeniden açılınca kullanıcının şablonları da görünür
            key = profile.key
            card = TemplateCard(profile)
            card.clicked.connect(lambda _checked=False, c=card: c.setChecked(True))
            self.group.addButton(card)
            self.buttons[key] = card
            card.setChecked(key == current)
            grid.addWidget(card, n // 3, n % 3)
        for n in range(3):
            grid.setColumnStretch(n, 1)
        self.body.addLayout(grid)
        self.description = _label("", muted=True)
        self.body.addWidget(self.description)
        self.group.buttonToggled.connect(self._describe)
        self._describe()

        box = SettingsGroup("Kayıt yeri", "folder")
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        self.out_edit = QLineEdit(str(settings.resolved_output_dir()))
        self.out_edit.setPlaceholderText(r"Belgeler\Altyazar")
        browse = QPushButton("Seç…")
        browse.clicked.connect(self._browse)
        line.addWidget(self.out_edit, 1)
        line.addWidget(browse)
        box.add_row("Çıktı klasörü", holder, "Çıktılar kaynak videodan bağımsız bu klasöre kaydedilir.", stretch_control=True)
        self.body.addWidget(box)
        self.body.addStretch(1)

    def _describe(self, *_args) -> None:
        self.description.setText(self.buttons[self.profile()].profile.description)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Çıktı klasörü",
                                                  self.out_edit.text() or ui_state.start_dir("video"))
        if folder:
            self.out_edit.setText(folder)

    def profile(self) -> str:
        return next((k for k, b in self.buttons.items() if b.isChecked()), "youtube")


class DonePage(Page):
    step = "Hazır"

    def __init__(self, wizard: SetupWizard):
        super().__init__("Son bir bakış", "Seçimleriniz bunlar. Hepsini sonradan Araçlar → Ayarlar'dan "
                                          "değiştirebilirsiniz.")
        self._wizard = wizard
        box = SettingsGroup("Seçimleriniz", "check")
        self.values: dict[str, QLabel] = {}
        for key, title in (("model", "Konuşma tanıma"), ("source", "Videoların dili"), ("target", "Çeviri"),
                           ("profile", "Altyazı görünümü"), ("output", "Kayıt yeri")):
            value = _label("", muted=True)
            value.setTextFormat(Qt.TextFormat.PlainText)
            self.values[key] = value
            box.add_row(title, value, stretch_control=True)
        self.body.addWidget(box)
        self.todo = _label("")
        self.todo.setProperty("warn", True)
        self.todo.hide()
        self.body.addWidget(self.todo)
        self.body.addWidget(_label("Başlamak için ana ekrana bir video bırakmanız yeterli. Bu ekranı Yardım → Kurulum "
                                   "sihirbazı ile yeniden açabilirsiniz.", muted=True))
        self.body.addStretch(1)

    def initializePage(self) -> None:
        s = self._wizard.result_settings()
        engine = {"llm": "yerel dil modeli", "nllb": "NLLB-200", "deepl": "DeepL"}[s.engine]
        model = f"{WHISPER_OPTIONS[s.whisper_model][0]} ({s.whisper_model})"
        for info in whisper_models.LANGUAGE_MODELS:
            if info.language in s.language_models:
                model += f" · {info.title}"
        profile = profiles.get(self._wizard.profile.profile())
        self.values["model"].setText(model)
        self.values["source"].setText("Otomatik algılanır" if s.source_lang == "auto"
                                      else languages.name_of(s.source_lang))
        self.values["target"].setText(f"{languages.name_of(s.target_langs[0])} · {engine}" if s.target_langs
                                      else "Çeviri yapılmaz")
        self.values["profile"].setText(profile.name if profile else "")
        self.values["output"].setText(str(s.resolved_output_dir()))
        missing = bool(s.target_langs) and s.engine == "nllb" and not self._wizard.translate.nllb_is_ready()
        notes = []
        if self._wizard.check.panel.worker.is_running():
            notes.append("Sistem kontrolü sürüyor. Ekran kartı bulunamazsa daha uygun bir model önerilecek; "
                         "birkaç saniye bekleyebilirsiniz.")
        if missing:
            notes.append("NLLB-200 henüz hazır değil. İlk çeviriden önce Çeviri adımındaki “Şimdi hazırla” ile ya da "
                         "Araçlar menüsünden hazırlayın.")
        self.todo.setText("\n".join(notes))
        self.todo.setVisible(bool(notes))

    def summary_text(self) -> str:
        return "\n".join(label.text() for label in self.values.values())


class SetupWizard(QWidget):
    """Adım listesi, sayfalar ve alt düğmeler. ``parent`` verilirse onun tamamını kaplar."""

    accepted = Signal()
    skipped = Signal()

    def __init__(self, settings: config.Settings, parent: QWidget | None = None, run_checks: bool = True):
        super().__init__(parent)
        self.setObjectName("Onboarding")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.base = copy.deepcopy(settings)
        self._run_checks = run_checks
        self._blocked: list = []
        self._host_state: list[tuple[QWidget, bool]] = []
        self._host_drops = False
        self.intro = IntroPage()
        self.check = CheckPage()
        self.transcribe = TranscribePage(self.base)
        self.translate = TranslatePage(self.base)
        self.profile = ProfilePage(self.base)
        self.done_page = DonePage(self)
        self.pages: list[Page] = [self.intro, self.check, self.transcribe, self.translate, self.profile,
                                  self.done_page]
        self.check.panel.checked.connect(lambda checks: self.transcribe.apply_gpu(gpu_ok(checks)))
        self.check.panel.worker.finished.connect(lambda *_args: self.done_page.initializePage())  # öneri değişmiş olabilir

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_rail())
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)
        outer.addLayout(right, 1)
        self.stack = QStackedWidget()
        self.scrolls: list[QScrollArea] = []
        for page in self.pages:
            page.setMaximumWidth(CONTENT_WIDTH)
            holder = QWidget()
            holder.setObjectName("PanelBody")
            row = QHBoxLayout(holder)
            row.setContentsMargins(40, 40, 40, 24)
            row.addStretch(1)
            row.addWidget(page, 100)
            row.addStretch(1)
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            scroll.setWidget(holder)
            scroll.viewport().setAutoFillBackground(False)
            self.scrolls.append(scroll)
            self.stack.addWidget(scroll)
        right.addWidget(self.stack, 1)
        right.addWidget(self._build_footer())
        self._index = 0
        self._furthest = 0
        self._refresh_nav()
        if parent is not None:
            self.hide()

    # --- kuruluş ---

    def _build_rail(self) -> QFrame:
        self.rail = QFrame()
        self.rail.setObjectName("OnboardingRail")
        self.rail.setFixedWidth(RAIL_WIDTH)
        layout = QVBoxLayout(self.rail)
        layout.setContentsMargins(20, 28, 20, 24)
        layout.setSpacing(2)
        head = QHBoxLayout()
        head.setSpacing(12)
        self.logo = QLabel()
        head.addWidget(self.logo)
        head.addWidget(_label(APP_DISPLAY_NAME, name="SectionTitle"), 1)
        layout.addLayout(head)
        layout.addSpacing(24)
        self.steps: list[StepItem] = []
        for n, page in enumerate(self.pages):
            item = StepItem(n + 1, page.step)
            item.clicked.connect(lambda _checked=False, i=n: self.go_to(i))
            self.steps.append(item)
            layout.addWidget(item)
        layout.addStretch(1)
        layout.addWidget(_label("Ayarlar son adımda kaydedilir.", muted=True, small=True))
        self._restyle()
        return self.rail

    def _build_footer(self) -> QFrame:
        footer = QFrame()
        footer.setObjectName("OnboardingFooter")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(40, 14, 40, 14)
        layout.setSpacing(10)
        self.skip_btn = QPushButton("Şimdilik geç")
        self.skip_btn.setObjectName("Link")
        self.skip_btn.setToolTip("Ayarları değiştirmeden ana ekrana geçer. Yardım menüsünden yeniden açılabilir.")
        self.skip_btn.clicked.connect(self.skip)
        self.position = QLabel("")
        self.position.setProperty("muted", True)
        self.back_btn = QPushButton("Geri")
        self.back_btn.setObjectName("Outline")
        self.back_btn.clicked.connect(self.back)
        self.next_btn = QPushButton("Devam")
        self.next_btn.setObjectName("Primary")
        self.next_btn.setProperty("big", True)
        self.next_btn.clicked.connect(self.next)
        layout.addWidget(self.skip_btn)
        layout.addStretch(1)
        layout.addWidget(self.position)
        layout.addSpacing(6)
        layout.addWidget(self.back_btn)
        layout.addWidget(self.next_btn)
        return footer

    def _restyle(self) -> None:
        self.logo.setPixmap(icons.logo(34))

    # --- gezinme ---

    def current_index(self) -> int:
        return self._index

    def go_to(self, index: int) -> None:
        """Görülmüş bir adıma ya da bir sonrakine geçer; ileri giderken aradaki adımlar doğrulanır."""
        index = max(0, min(index, len(self.pages) - 1))
        if index == self._index or index > self._furthest + 1:
            return
        for i in range(self._index, index):
            if not self.pages[i].validatePage():
                if i != self._index:
                    self._show(i)
                return
        self._show(index)

    def _show(self, index: int) -> None:
        self._index = index
        self._furthest = max(self._furthest, index)
        self.pages[index].initializePage()
        self.scrolls[index].verticalScrollBar().setValue(0)
        motion.fade_to(self.stack, self.scrolls[index])
        self._refresh_nav()

    def next(self) -> None:
        if self._index < len(self.pages) - 1:
            self.go_to(self._index + 1)
        else:
            self._close()
            self.accepted.emit()

    def back(self) -> None:
        self.go_to(self._index - 1)

    def skip(self) -> None:
        self._close()
        self.skipped.emit()

    def _refresh_nav(self) -> None:
        last = len(self.pages) - 1
        for i, item in enumerate(self.steps):
            item.set_state(current=i == self._index, done=i <= self._furthest and i != self._index,
                           reachable=i <= self._furthest)
        self.back_btn.setVisible(self._index > 0)
        self.skip_btn.setVisible(self._index < last)
        self.next_btn.setText("Başlayalım" if self._index == 0 else "Kaydet ve başla" if self._index == last
                              else "Devam")
        self.position.setText(f"{self._index + 1} / {last + 1}")

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.next()
            return
        super().keyPressEvent(event)

    # --- açılış ve kapanış ---

    def open(self) -> None:
        """Ana pencerenin üstünü kaplar; arkadaki denetimler ve kısayollar kapanana kadar çalışmaz."""
        host = self.parentWidget()
        if host is not None and not self._host_state:
            for child in host.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
                if child is not self and not child.isWindow():
                    self._host_state.append((child, child.isEnabledTo(host)))
                    child.setEnabled(False)
            self._blocked = [*host.findChildren(QAction), *host.findChildren(QShortcut)]
            for obj in self._blocked:
                obj.installEventFilter(self)
            self._host_drops = host.acceptDrops()
            host.setAcceptDrops(False)
            host.installEventFilter(self)
            self._fit()
        self.show()
        self.raise_()
        self.next_btn.setFocus()
        if self._run_checks:
            self._run_checks = False
            self.check.panel.run()  # ilk sayfa okunurken kontrol bitsin

    def _close(self) -> None:
        self.check.panel.stop()
        if self._host_state:
            host = self.parentWidget()
            host.removeEventFilter(self)
            host.setAcceptDrops(self._host_drops)
            for obj in self._blocked:
                obj.removeEventFilter(self)
            for child, enabled in self._host_state:
                child.setEnabled(enabled)
            self._blocked, self._host_state = [], []
            motion.fade_out(self)
        self.hide()

    def _fit(self) -> None:
        host = self.parentWidget()
        if host is not None:
            self.setGeometry(host.rect())

    def resizeEvent(self, event) -> None:
        self.rail.setVisible(self.width() >= 860)  # dar pencerede yer sayfaya kalsın
        super().resizeEvent(event)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Shortcut:
            return True
        if obj is self.parentWidget():
            if event.type() == QEvent.Type.Resize:
                self._fit()
            elif event.type() == QEvent.Type.Close:
                self.check.panel.stop()
        return super().eventFilter(obj, event)

    # --- sonuç ---

    def result_settings(self) -> config.Settings:
        s = copy.deepcopy(self.base)
        s.whisper_model = self.transcribe.model()
        s.source_lang = self.transcribe.source_combo.currentData()
        models = dict(s.language_models or {})
        for info in whisper_models.LANGUAGE_MODELS:
            if self.transcribe.lang_checks[info.language].isChecked():
                models[info.language] = info.model
            else:
                models.pop(info.language, None)
        s.language_models = models
        target = self.translate.target_combo.currentData()
        s.target_langs = [target] if target else []
        s.engine = self.translate.engine()
        s.nllb_model = self.translate.settings.nllb_model
        profiles.apply_profile(s, self.profile.profile())
        s.output_dir = self.profile.out_edit.text().strip()
        return s

    def deepl_key(self) -> str:
        return self.translate.key_edit.text().strip() if self.translate.engine() == "deepl" else ""
