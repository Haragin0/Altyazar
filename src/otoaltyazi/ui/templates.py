"""Altyazı şablonları: önizlemeli kartlar ve kullanıcının kendi şablonunu hazırladığı pencere."""

from __future__ import annotations

import textwrap

from PySide6.QtCore import QEasingCurve, QEvent, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import config, profiles
from . import icons
from .controls import ChoiceCard, SettingsGroup, SwitchRow, _mix
from .sheet import Sheet

# Altyazının videoya nasıl ekleneceği: kart anahtarı → (ad, açıklama, simge)
OUTPUT_CHOICES = {
    "file": ("Ayrı dosya", ".srt · oynatıcıda açılıp kapanır", "file"),
    "embed": ("Videoya göm", "Altyazı izi · yeniden kodlamaz", "layers"),
    "burn": ("Videoya yak", "Her zaman görünür · yeniden kodlar", "flame"),
}
SHAPE_ICONS = {"yatay": "monitor", "dikey": "phone", "sinema": "star"}
PROFILE_ORDER = ("dikey", "youtube", "yayin")  # hazır şablonların kart sırası
POSITIONS = {"bottom": "Alt", "raised": "Alt, yükseltilmiş (dikey video)", "top": "Üst"}
COLORS = {"white": "Beyaz", "yellow": "Sarı"}


def output_kind(outputs: list[str]) -> str:
    """Çıktı listesinden ana ekrandaki karta karşılık gelen anahtar."""
    if "hard" in outputs:
        return "burn"
    if "soft" in outputs:
        return "embed"
    return "file"


def outputs_for(kind: str, current: list[str]) -> list[str]:
    """Kart seçimine göre çıktı listesi; .vtt/.ass gibi ek dosya seçimleri korunur."""
    out = [o for o in current if o not in ("soft", "hard")]
    if not any(o in out for o in ("srt", "vtt", "ass")):
        out.insert(0, "srt")
    if kind == "embed":
        out.append("soft")
    elif kind == "burn":
        out.append("hard")
    return out


def ordered_profiles() -> list[profiles.Profile]:
    """Kartların sırası: hazır şablonlar, ardından kullanıcının şablonları."""
    return [profiles.BY_KEY[key] for key in PROFILE_ORDER] + profiles.load_custom()


# --- Önizleme ----------------------------------------------------------------------------------


def shape_frame(area: QRectF, shape: str) -> QRectF:
    """Alanın ortasına sığan video karesi: dikey 9:16, yatay 16:9, sinema 2,39:1."""
    if shape == "dikey":
        h = area.height() - 22
        w = h * 9 / 16
    elif shape == "sinema":
        w = min(area.width() - 40, (area.height() - 40) * 2.39)
        h = w / 2.39
    else:
        h = area.height() - 32
        w = min(area.width() - 40, h * 16 / 9)
        h = w * 9 / 16
    return QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)


def paint_scene(painter: QPainter, frame: QRectF, shape: str, accent: QColor) -> None:
    """Videoyu andıran küçük sahne: gökyüzü, güneş, tepeler ve sinema şeritleri."""
    path = QPainterPath()
    path.addRoundedRect(frame, 8, 8)
    sky = QLinearGradient(frame.topLeft(), frame.bottomLeft())
    sky.setColorAt(0.0, QColor("#34406A"))
    sky.setColorAt(0.6, QColor("#1E2438"))
    sky.setColorAt(1.0, QColor("#12151F"))
    painter.fillPath(path, sky)
    painter.save()
    painter.setClipPath(path)
    painter.setPen(Qt.PenStyle.NoPen)
    sun = QColor(accent)
    sun.setAlphaF(0.55)
    r = min(frame.width(), frame.height()) * 0.11
    painter.setBrush(sun)
    painter.drawEllipse(QRectF(frame.right() - frame.width() * 0.28 - r, frame.top() + frame.height() * 0.2, 2 * r,
                               2 * r))
    hills = QPainterPath()
    hills.moveTo(frame.left(), frame.bottom() - frame.height() * 0.3)
    hills.quadTo(frame.left() + frame.width() * 0.3, frame.bottom() - frame.height() * 0.55,
                 frame.left() + frame.width() * 0.6, frame.bottom() - frame.height() * 0.32)
    hills.quadTo(frame.left() + frame.width() * 0.82, frame.bottom() - frame.height() * 0.2,
                 frame.right(), frame.bottom() - frame.height() * 0.38)
    hills.lineTo(frame.bottomRight())
    hills.lineTo(frame.bottomLeft())
    painter.setBrush(QColor(255, 255, 255, 18))
    painter.drawPath(hills)
    painter.restore()
    if shape == "sinema":
        band = frame.height() * 0.13
        painter.fillRect(QRectF(frame.left(), frame.top(), frame.width(), band), QColor(0, 0, 0, 160))
        painter.fillRect(QRectF(frame.left(), frame.bottom() - band, frame.width(), band), QColor(0, 0, 0, 160))


def paint_caption(painter: QPainter, frame: QRectF, shape: str, values: dict, lines: list[str], font: QFont) -> None:
    """Örnek altyazıyı şablonun konumu, rengi, kutusu ve kelime vurgusuyla çizer."""
    metrics = QFontMetricsF(font)
    line_h = metrics.height() + 1
    height = line_h * len(lines)
    position = values.get("burn_position", "bottom")
    if position == "top":
        top = frame.top() + frame.height() * (0.16 if shape == "sinema" else 0.08)
    else:
        margin = 0.2 if position == "raised" or shape == "sinema" else 0.12
        top = frame.bottom() - frame.height() * margin - height
    yellow = values.get("burn_color", "white") == "yellow"
    color, mark = QColor("#FFE628" if yellow else "#FFFFFF"), QColor("#FFFFFF" if yellow else "#FFD54A")
    painter.setFont(font)
    for n, line in enumerate(lines):
        text = metrics.elidedText(line, Qt.TextElideMode.ElideRight, frame.width() - 10)
        width = metrics.horizontalAdvance(text)
        box = QRectF(frame.center().x() - width / 2, top + n * line_h, width + 2, metrics.height())
        if values.get("burn_box"):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 165))
            painter.drawRect(box.adjusted(-4, 0, 3, 1))
        else:
            painter.setPen(QColor(0, 0, 0, 180))
            painter.drawText(box.translated(1, 1), Qt.AlignmentFlag.AlignLeft, text)
        first, _, rest = text.partition(" ")
        if values.get("burn_highlight") and n == 0:
            painter.setPen(mark)
            painter.drawText(box, Qt.AlignmentFlag.AlignLeft, first)
            painter.setPen(color)
            shift = metrics.horizontalAdvance(first + " ")
            painter.drawText(box.adjusted(shift, 0, shift, 0), Qt.AlignmentFlag.AlignLeft, rest)
        else:
            painter.setPen(color)
            painter.drawText(box, Qt.AlignmentFlag.AlignLeft, text)


class TemplatePreview(QWidget):
    """Hazırlanan şablonun büyük önizlemesi; yazı boyu gerçek yakma kurallarına yakın hesaplanır."""

    SAMPLE = "Merhaba, kanalıma hoş geldiniz! Bugün birlikte altyazının nasıl görüneceğine bakıyoruz."

    def __init__(self, parent=None):
        super().__init__(parent)
        self.shape_key = "yatay"
        self.values: dict = {}
        self.setFixedHeight(270)
        self.setMinimumWidth(280)
        self.setAccessibleName("Şablon önizlemesi")

    def set_template(self, shape: str, values: dict) -> None:
        self.shape_key, self.values = shape, dict(values)
        self.update()

    def sample_lines(self) -> list[str]:
        return textwrap.wrap(self.SAMPLE, int(self.values.get("max_line_chars", 42)))[
            :int(self.values.get("max_lines", 2))]

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        path = QPainterPath()
        path.addRoundedRect(area, 16, 16)
        painter.fillPath(path, QColor(t["surface2"]))
        painter.setPen(QPen(QColor(t["line"]), 1))
        painter.drawPath(path)
        frame = shape_frame(area, self.shape_key)
        paint_scene(painter, frame, self.shape_key, QColor(t["accent"]))
        # subtitles._font_size ile aynı oranlar: yükseklik ve satır genişliği sınırı
        chars = max(1, int(self.values.get("max_line_chars", 42)))
        size = min(frame.height() * 0.055, frame.width() * 0.9 / (chars * 0.55))
        font = QFont(self.font())
        font.setPixelSize(max(6, round(size * float(self.values.get("burn_font_scale", 1.0)))))
        painter.setClipRect(frame)
        paint_caption(painter, frame, self.shape_key, self.values, self.sample_lines(), font)


# --- Kartlar -----------------------------------------------------------------------------------


class _Card(QAbstractButton):
    """Önizleme alanı, ad ve tek satır açıklamadan oluşan kartların ortak tabanı."""

    PREVIEW_H = 150

    def __init__(self, title: str, subtitle: str, parent=None):
        super().__init__(parent)
        self.title, self.subtitle = title, subtitle
        self.setText(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(self.PREVIEW_H + 62)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._hover = 0.0
        self._title_room = 0  # sağ alttaki düğmeye ayrılan yer
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_hover)

    def sizeHint(self) -> QSize:
        return QSize(220, self.PREVIEW_H + 62)

    def minimumSizeHint(self) -> QSize:
        return QSize(150, self.PREVIEW_H + 62)

    def _set_hover(self, value) -> None:
        self._hover = float(value)
        self.update()

    def _animate(self, target: float) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(target)
        self._anim.start()

    def enterEvent(self, event) -> None:
        self._animate(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._animate(0.0)
        super().leaveEvent(event)

    def _area(self) -> QRectF:
        return QRectF(1, 1, self.width() - 2, self.PREVIEW_H)

    def _paint_text(self, painter: QPainter, t: dict) -> None:
        title_font = QFont(self.font())
        title_font.setBold(True)
        title_font.setPointSizeF(self.font().pointSizeF() + 1)
        tfm, sfm = QFontMetrics(title_font), QFontMetrics(self.font())
        y, width = self._area().bottom() + 10, self.width() - 10 - self._title_room
        painter.setFont(title_font)
        painter.setPen(QColor(t["text"]))
        painter.drawText(QRectF(5, y, width, tfm.height()), Qt.AlignmentFlag.AlignLeft,
                         tfm.elidedText(self.title, Qt.TextElideMode.ElideRight, width))
        painter.setFont(self.font())
        painter.setPen(QColor(t["muted"]))
        painter.drawText(QRectF(5, y + tfm.height() + 3, width, sfm.height()), Qt.AlignmentFlag.AlignLeft,
                         sfm.elidedText(self.subtitle, Qt.TextElideMode.ElideRight, width))

    def _paint_focus(self, painter: QPainter, t: dict) -> None:
        if self.hasFocus():
            painter.setPen(QPen(QColor(t["accent"]), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self._area(), 16, 16)


class TemplateCard(_Card):
    """Şablon kartı: videonun biçimini ve altyazının görünüşünü gösteren küçük önizleme, ad ve açıklama.

    ``with_menu`` ise kullanıcının şablonlarında sağ altta ⋯ düğmesi, hepsinde sağ tık menüsü vardır.
    """

    edit_requested = Signal()
    copy_requested = Signal()
    delete_requested = Signal()

    def __init__(self, profile: profiles.Profile, parent=None, *, with_menu: bool = False):
        super().__init__(profile.title, profile.short, parent)
        self.profile = profile
        self.setCheckable(True)
        self.setAccessibleName(f"Şablon: {self.title}")
        self.setToolTip(profile.description)
        self._with_menu = with_menu
        self.menu_btn: QToolButton | None = None
        if with_menu and profile.custom:
            self._title_room = 36
            self.menu_btn = QToolButton(self)
            self.menu_btn.setFixedSize(30, 30)
            self.menu_btn.setToolTip("Düzenle, kopyala ya da sil")
            self.menu_btn.setAccessibleName(f"{self.title} şablonunun seçenekleri")
            icons.set_icon(self.menu_btn, "more", role="muted", size=18)
            self.menu_btn.clicked.connect(
                lambda: self.build_menu().popup(self.menu_btn.mapToGlobal(self.menu_btn.rect().bottomLeft())))

    def nextCheckState(self) -> None:  # seçimi sahibi yapar
        pass

    def resizeEvent(self, event) -> None:
        if self.menu_btn is not None:
            self.menu_btn.move(self.width() - self.menu_btn.width() - 2, self.PREVIEW_H + 8)
        super().resizeEvent(event)

    def build_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        if self.profile.custom:
            menu.addAction("Düzenle…", self.edit_requested.emit)
        menu.addAction("Kopyasından yeni şablon…", self.copy_requested.emit)
        if self.profile.custom:
            menu.addSeparator()
            menu.addAction("Sil…", self.delete_requested.emit)
        return menu

    def contextMenuEvent(self, event) -> None:
        if self._with_menu:
            self.build_menu().popup(event.globalPos())

    def _sample_lines(self) -> list[str]:
        if self.profile.shape == "dikey":
            return ["Hemen", "deneyin!"][:self.profile.values["max_lines"]]
        return ["Merhaba, kanalıma hoş geldiniz!"]

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        accent = QColor(t["accent"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        checked = self.isChecked()

        area = self._area()
        area_path = QPainterPath()
        area_path.addRoundedRect(area, 16, 16)
        base = QColor(t["surface2"])
        grad = QLinearGradient(area.topLeft(), area.bottomRight())
        grad.setColorAt(0.0, _mix(base, accent, 0.14 + 0.08 * self._hover))
        grad.setColorAt(1.0, base)
        painter.fillPath(area_path, grad)
        border = accent if checked else _mix(QColor(t["line"]), accent, self._hover * 0.8)
        painter.setPen(QPen(border, 2 if checked else 1))
        painter.drawPath(area_path)

        frame = shape_frame(area, self.profile.shape).translated(0, -2 * self._hover)
        paint_scene(painter, frame, self.profile.shape, accent)
        small = QFont(self.font())
        small.setBold(True)
        scale = 1 + (float(self.profile.values.get("burn_font_scale", 1.0)) - 1) * 0.5  # küçük karede yarı etkili
        small.setPointSizeF(max(6.0, (self.font().pointSizeF() - 1.5) * scale))
        painter.save()
        painter.setClipRect(frame, Qt.ClipOperation.IntersectClip)
        paint_caption(painter, frame, self.profile.shape, self.profile.values, self._sample_lines(), small)
        painter.restore()

        if checked:  # "Seçili" rozeti
            badge_font = QFont(self.font())
            badge_font.setBold(True)
            bfm = QFontMetrics(badge_font)
            label = "Seçili"
            width = bfm.horizontalAdvance(label) + 32
            badge = QRectF(area.right() - width - 10, area.top() + 10, width, bfm.height() + 8)
            badge_path = QPainterPath()
            badge_path.addRoundedRect(badge, badge.height() / 2, badge.height() / 2)
            painter.fillPath(badge_path, accent)
            pm = icons.pixmap("check", t["accent_text"], 12)
            painter.drawPixmap(QRectF(badge.left() + 9, badge.center().y() - 6, 12, 12), pm, QRectF(pm.rect()))
            painter.setFont(badge_font)
            painter.setPen(QColor(t["accent_text"]))
            painter.drawText(badge.adjusted(24, 0, -6, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                             label)
        self._paint_text(painter, t)
        self._paint_focus(painter, t)


class NewTemplateCard(_Card):
    """Kesik çizgili "Yeni şablon oluştur" kartı."""

    def __init__(self, parent=None):
        super().__init__("Yeni şablon oluştur", "Kendi kurallarınızı kaydedin", parent)
        self.setAccessibleName(self.title)
        self.setToolTip("Satır kuralları, çıktı ve altyazı görünüşünden kendi şablonunuzu hazırlayın.")

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        accent = QColor(t["accent"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        area = self._area()
        path = QPainterPath()
        path.addRoundedRect(area, 16, 16)
        painter.fillPath(path, _mix(QColor(t["bg"]), QColor(t["surface2"]), self._hover))
        painter.setPen(QPen(_mix(QColor(t["line2"]), accent, self._hover), 1.6, Qt.PenStyle.DashLine))
        painter.drawPath(path)
        chip = QRectF(area.center().x() - 24, area.center().y() - 24, 48, 48)
        fill = QColor(accent)
        fill.setAlphaF(0.15 + 0.1 * self._hover)
        chip_path = QPainterPath()
        chip_path.addRoundedRect(chip, 15, 15)
        painter.fillPath(chip_path, fill)
        pm = icons.pixmap("plus", t["accent"], 24)
        painter.drawPixmap(QRectF(chip.center().x() - 12, chip.center().y() - 12, 24, 24), pm, QRectF(pm.rect()))
        self._paint_text(painter, t)
        self._paint_focus(painter, t)


# --- Şablon hazırlama penceresi ----------------------------------------------------------------


class TemplateEditor(Sheet):
    """Yeni şablon oluşturma ve düzenleme penceresi; solda seçimler, sağda canlı önizleme."""

    saved = Signal(str)  # kaydedilen şablonun anahtarı

    def __init__(self, parent: QWidget):
        super().__init__(parent, "Yeni şablon", "Seçimleri yapın, adını yazıp kaydedin. Dil ve çeviri motoru "
                                                "şablona girmez.", center=True, width=960)
        self.dismiss_outside = False  # yanlışlıkla dışına tıklayınca yapılan seçimler gitmesin
        self.key = ""  # düzenlenen şablon; boşsa yeni
        self._base_outputs: list[str] = ["srt"]
        self._shape = "yatay"
        self._loading = False

        content = QWidget()
        columns = QHBoxLayout(content)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(20)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll = scroll
        form_holder = QWidget()
        scroll.setWidget(form_holder)
        form = QVBoxLayout(form_holder)
        form.setContentsMargins(0, 0, 10, 6)
        form.setSpacing(12)
        columns.addWidget(scroll, 3)

        # Ad
        self.name_edit = QLineEdit()
        self.name_edit.setMaxLength(profiles.MAX_NAME)
        self.name_edit.setPlaceholderText("ör. Podcast kliplerim")
        self.name_edit.setAccessibleName("Şablonun adı")
        self.name_edit.textChanged.connect(self._on_name)
        self.name_edit.returnPressed.connect(self.save)
        self.name_error = QLabel("")
        self.name_error.setProperty("warn", True)
        self.name_error.setWordWrap(True)
        self.name_error.hide()
        form.addWidget(self._heading("Adı"))
        form.addWidget(self.name_edit)
        form.addWidget(self.name_error)

        # Video biçimi: yeni şablonda o biçimin önerilen kurallarını da getirir
        self.shape_title = self._heading("Nereden başlayalım?")
        self.shape_hint = QLabel("")
        self.shape_hint.setProperty("muted", True)
        self.shape_hint.setWordWrap(True)
        form.addWidget(self.shape_title)
        form.addWidget(self.shape_hint)
        shapes = QGridLayout()
        shapes.setSpacing(10)
        self.shape_cards: dict[str, ChoiceCard] = {}
        for n, (shape, (title, sub)) in enumerate(profiles.SHAPES.items()):
            card = ChoiceCard(title, sub, SHAPE_ICONS[shape])
            card.clicked.connect(lambda _checked=False, s=shape: self._choose_shape(s))
            self.shape_cards[shape] = card
            shapes.addWidget(card, 0, n)
        form.addLayout(shapes)

        rules = SettingsGroup("Satır kuralları", "sliders")
        self.chars = self._spin(QSpinBox(), "max_line_chars", " karakter")
        self.lines = self._spin(QSpinBox(), "max_lines", " satır")
        self.cps = self._spin(QDoubleSpinBox(), "max_cps", " krk/sn", step=1.0, decimals=1)
        self.max_dur = self._spin(QDoubleSpinBox(), "max_cue_duration", " sn", step=0.5, decimals=1)
        self.min_dur = self._spin(QDoubleSpinBox(), "min_cue_duration", " sn", step=0.1, decimals=2)
        rules.add_row("Satır uzunluğu", self.chars, "Bir satırdaki en fazla karakter")
        rules.add_row("Satır sayısı", self.lines, "Aynı anda ekranda en fazla")
        rules.add_row("Okuma hızı", self.cps, "Aşan satırlar düzenleyicide işaretlenir")
        rules.add_row("En uzun görünme", self.max_dur)
        rules.add_row("En kısa görünme", self.min_dur)
        form.addWidget(rules)

        form.addWidget(self._heading("Altyazı videoya nasıl eklensin?"))
        outs = QVBoxLayout()
        outs.setSpacing(8)
        self.output_cards: dict[str, ChoiceCard] = {}
        for kind, (title, sub, icon) in OUTPUT_CHOICES.items():
            card = ChoiceCard(title, sub, icon)
            card.clicked.connect(lambda _checked=False, k=kind: self._choose_output(k))
            self.output_cards[kind] = card
            outs.addWidget(card)
        form.addLayout(outs)

        look = SettingsGroup("Altyazının görünüşü", "palette")
        self.position = QComboBox()
        for value, label in POSITIONS.items():
            self.position.addItem(label, value)
        self.color = QComboBox()
        for value, label in COLORS.items():
            self.color.addItem(label, value)
        self.scale = self._spin(QDoubleSpinBox(), "burn_font_scale", " ×", step=0.1, decimals=1)
        self.box = SwitchRow("Koyu kutu", "Yazının arkasına yarı saydam zemin")
        self.highlight = SwitchRow("Konuşulan kelimeyi vurgula", "Shorts ve Reels'teki gibi")
        look.add_row("Konum", self.position)
        look.add_row("Renk", self.color)
        look.add_row("Boyut", self.scale)
        look.add_widget(self.box)
        look.add_widget(self.highlight)
        form.addWidget(look)
        form.addStretch(1)
        for combo in (self.position, self.color):
            self._ignore_wheel(combo)
            combo.currentIndexChanged.connect(self._changed)
        for row in (self.box, self.highlight):
            row.toggled.connect(self._changed)

        side = QVBoxLayout()
        side.setSpacing(10)
        self.preview = TemplatePreview()
        side.addWidget(self.preview)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        side.addWidget(self.summary)
        self.look_note = QLabel("Altyazının yerini ve rengini ayrı dosyada ve gömülü izde oynatıcı belirler. Buradaki "
                                "görünüş yalnızca videoya yakınca ve .ass dosyasında kullanılır.")
        self.look_note.setWordWrap(True)
        self.look_note.setProperty("muted", True)
        side.addWidget(self.look_note)
        side.addStretch(1)
        columns.addLayout(side, 2)
        self.set_content(content)

        self.done_btn.hide()
        self.cancel_btn = QPushButton("Vazgeç")
        self.cancel_btn.clicked.connect(self.close_sheet)
        self.save_btn = QPushButton("Şablonu kaydet")
        self.save_btn.setObjectName("Primary")
        self.save_btn.setProperty("big", True)
        self.save_btn.clicked.connect(self.save)
        self.foot.addWidget(self.cancel_btn)
        self.foot.addWidget(self.save_btn)

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SectionTitle")
        return label

    def _spin(self, spin, name: str, suffix: str, step: float = 1, decimals: int | None = None):
        low, high = profiles.LIMITS[name]
        if decimals is not None:
            spin.setDecimals(decimals)
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setSuffix(suffix)
        self._ignore_wheel(spin)
        spin.valueChanged.connect(self._changed)
        return spin

    def _ignore_wheel(self, widget: QWidget) -> None:
        """Sayfayı kaydırırken fare altındaki kutunun değeri değişmesin."""
        widget.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Wheel and obj is not self.parentWidget() and not obj.hasFocus():
            event.ignore()
            return True
        return super().eventFilter(obj, event)

    # --- açılış ---

    def open_new(self, values: dict, shape: str = "yatay", name: str = "") -> None:
        """Yeni şablon; alanlar verilen değerlerle (o anki ayarlar ya da kopyalanan şablon) dolu gelir."""
        self._open("", name, shape, values)

    def open_edit(self, profile: profiles.Profile) -> None:
        self._open(profile.key, profile.name, profile.shape, profile.values)

    def _open(self, key: str, name: str, shape: str, values: dict) -> None:
        self.key = key
        self.title.setText("Şablonu düzenle" if key else "Yeni şablon")
        self.shape_title.setText("Video biçimi" if key else "Nereden başlayalım?")
        self.shape_hint.setText("Yalnızca önizlemeyi ve karttaki resmi değiştirir." if key else
                                "Alanlar şu anki ayarlarınızla dolu. Bir biçim seçerseniz onun önerilen kuralları gelir.")
        self.name_edit.setText(name)
        self._shape = shape
        self._load(values)
        self.name_error.hide()
        self.scroll.verticalScrollBar().setValue(0)
        self.open_sheet()
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def _load(self, values: dict) -> None:
        values = profiles.clean_values(values)
        self._loading = True
        self.chars.setValue(values["max_line_chars"])
        self.lines.setValue(values["max_lines"])
        self.cps.setValue(values["max_cps"])
        self.max_dur.setValue(values["max_cue_duration"])
        self.min_dur.setValue(values["min_cue_duration"])
        self._base_outputs = list(values["outputs"])
        self._choose_output(output_kind(values["outputs"]))
        self.position.setCurrentIndex(self.position.findData(values["burn_position"]))
        self.color.setCurrentIndex(self.color.findData(values["burn_color"]))
        self.scale.setValue(values["burn_font_scale"])
        self.box.setChecked(values["burn_box"])
        self.highlight.setChecked(values["burn_highlight"])
        self._loading = False
        self._changed()

    # --- seçimler ---

    def _choose_shape(self, shape: str) -> None:
        self._shape = shape
        if self.key:
            self._changed()
        else:
            self._load({**profiles.recommended(shape), "burn_color": self.color.currentData()})

    def _choose_output(self, kind: str) -> None:
        for k, card in self.output_cards.items():
            card.setChecked(k == kind)
        self._changed()

    def _on_name(self, _text: str) -> None:
        self.name_error.hide()

    def values(self) -> dict:
        kind = next(k for k, card in self.output_cards.items() if card.isChecked())
        return profiles.clean_values({
            "max_line_chars": self.chars.value(), "max_lines": self.lines.value(), "max_cps": self.cps.value(),
            "max_cue_duration": self.max_dur.value(), "min_cue_duration": self.min_dur.value(),
            "outputs": outputs_for(kind, self._base_outputs), "burn_position": self.position.currentData(),
            "burn_color": self.color.currentData(), "burn_font_scale": self.scale.value(),
            "burn_box": self.box.isChecked(), "burn_highlight": self.highlight.isChecked()})

    def _changed(self, *_args) -> None:
        if self._loading:
            return
        for shape, card in self.shape_cards.items():
            card.setChecked(shape == self._shape)
        values = self.values()
        self.preview.set_template(self._shape, values)
        self.summary.setText(profiles.describe(values))
        self.look_note.setVisible(not ({"hard", "ass"} & set(values["outputs"])))

    # --- kayıt ---

    def save(self) -> None:
        name = " ".join(self.name_edit.text().split())
        error = ""
        if not name:
            error = "Şablona bir ad verin."
        elif profiles.name_taken(name, except_key=self.key):
            error = "Bu adda bir şablon var; başka bir ad yazın."
        if error:
            self._show_error(error)
            return
        try:
            profile = profiles.save_custom(name, self._shape, self.values(), self.key)
        except OSError as exc:
            self._show_error(f"Şablon kaydedilemedi: {exc}")
            return
        self.close_sheet()
        self.saved.emit(profile.key)

    def _show_error(self, text: str) -> None:
        self.name_error.setText(text)
        self.name_error.show()
        self.scroll.verticalScrollBar().setValue(0)
        self.name_edit.setFocus()


def confirm_delete(parent: QWidget, profile: profiles.Profile) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle("Şablonu sil")
    box.setText(f"“{profile.name}” şablonu silinsin mi?")
    box.setInformativeText("Geri alınamaz. Videolarınız, projeleriniz ve kuyruktaki işler etkilenmez.")
    delete = box.addButton("Sil", QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton("Vazgeç", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is delete


def settings_values(settings: config.Settings) -> dict:
    """Şablona girebilecek ayarların o anki değerleri."""
    return profiles.clean_values({name: getattr(settings, name) for name in profiles.CUSTOM_DEFAULTS})
