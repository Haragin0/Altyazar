"""Ana ekran: yeni altyazı kutucukları, hazır şablonlar ve son projeler (Clipchamp tarzı).

"Yeni altyazı" ortada açılan pencerede kartlarla adım adım seçim yaptırır (video, dil, şablon, ekleme biçimi).
"""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QMimeData, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .. import config, profiles, recent
from ..download import is_url
from . import icons
from .controls import ChoiceCard, SwitchRow, _mix
from .templates import (
    OUTPUT_CHOICES,
    SHAPE_ICONS,
    NewTemplateCard,
    TemplateCard,
    TemplateEditor,
    confirm_delete,
    ordered_profiles,
    output_kind,
    outputs_for,
    settings_values,
)
from .thumbs import ThumbLoader

__all__ = ["HomePage", "output_kind", "outputs_for"]

DEFAULT_LANGS = ("tr", "en")  # ana ekranda her zaman kart olarak duran diller
LANG_COLUMNS = 4
TEMPLATE_COLUMNS = 4
SHEET_TEMPLATE_COLUMNS = 3


def _ago(timestamp: float) -> str:
    seconds = max(0, time.time() - float(timestamp or 0))
    if seconds < 3600:
        return "az önce" if seconds < 120 else f"{int(seconds // 60)} dk önce"
    if seconds < 86400:
        return f"{int(seconds // 3600)} saat önce"
    days = int(seconds // 86400)
    return "dün" if days == 1 else f"{days} gün önce" if days < 30 else time.strftime("%d.%m.%Y",
                                                                                    time.localtime(timestamp))


def _clock(seconds: float) -> str:
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def _rounded_thumb(pixmap: QPixmap, size: QSize = QSize(64, 36), radius: float = 6, badge: str = "") -> QPixmap:
    """Küçük resmi kutuya sığdırıp (kırparak) köşelerini yuvarlar; ``badge`` sağ alta süre etiketi yazar."""
    ratio = 2.0
    out = QPixmap(int(size.width() * ratio), int(size.height() * ratio))
    out.fill(Qt.GlobalColor.transparent)
    scaled = pixmap.scaled(out.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                           Qt.TransformationMode.SmoothTransformation)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(out.rect()), radius * ratio, radius * ratio)
    painter.setClipPath(path)
    painter.drawPixmap((out.width() - scaled.width()) // 2, (out.height() - scaled.height()) // 2, scaled)
    if badge:
        font = QFont(QApplication.font())
        font.setBold(True)
        font.setPixelSize(int(11 * ratio))
        fm = QFontMetrics(font)
        w, h = fm.horizontalAdvance(badge) + 12 * ratio, fm.height() + 4 * ratio
        box = QRectF(out.width() - w - 8 * ratio, out.height() - h - 8 * ratio, w, h)
        pill = QPainterPath()
        pill.addRoundedRect(box, 6 * ratio, 6 * ratio)
        painter.setClipping(False)
        painter.fillPath(pill, QColor(0, 0, 0, 170))
        painter.setFont(font)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, badge)
    painter.end()
    out.setDevicePixelRatio(ratio)
    return out


def _thumb_placeholder(t: dict, size: QSize = QSize(64, 36)) -> QIcon:
    ratio = 2.0
    out = QPixmap(int(size.width() * ratio), int(size.height() * ratio))
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(out.rect()), 6 * ratio, 6 * ratio)
    painter.fillPath(path, QColor(t["raised"]))
    side = 28 if size.width() > 100 else 16
    icon = icons.pixmap("film", t["muted"], side)
    painter.drawPixmap(QRectF((out.width() - side * ratio) / 2, (out.height() - side * ratio) / 2, side * ratio,
                              side * ratio), icon, QRectF(icon.rect()))
    painter.end()
    out.setDevicePixelRatio(ratio)
    return QIcon(out)


class DropZone(QFrame):
    """Kesik çizgili bırakma alanı; tıklanınca dosya seçtirir."""

    dropped = Signal(QMimeData)
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(150)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hover = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(160)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_anim)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(6)
        icon = QLabel()
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon = icon
        title = QLabel(self.EMPTY_TITLE)
        font = title.font()
        font.setPointSize(font.pointSize() + 3)
        font.setBold(True)
        title.setFont(font)
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(self.EMPTY_HINT)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setProperty("muted", True)
        title.setTextFormat(Qt.TextFormat.PlainText)
        for w in (icon, title, hint):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(w)
        self.title_label, self.hint_label = title, hint
        self.clear_btn = QToolButton(self)
        self.clear_btn.setToolTip("Videoyu kaldır")
        self.clear_btn.setAccessibleName("Videoyu kaldır")
        self.clear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        icons.set_icon(self.clear_btn, "x", role="muted", size=16)
        self.clear_btn.setFixedSize(30, 30)
        self.clear_btn.hide()
        self._pending = False
        self._restyle()

    EMPTY_TITLE = "Videoyu buraya bırakın"
    EMPTY_HINT = "ya da tıklayıp seçin · birden çok dosya iş kuyruğuna eklenir"

    def set_pending(self, title: str, hint: str) -> None:
        """Seçilen videoyu gösterir; başlatılana kadar alan bu hâlde kalır."""
        self._pending = True
        metrics = QFontMetrics(self.title_label.font())
        self.title_label.setText(metrics.elidedText(title, Qt.TextElideMode.ElideMiddle, max(200, self.width() - 80)))
        self.title_label.setToolTip(title)
        self.hint_label.setText(hint)
        self.clear_btn.show()
        self._restyle()

    def clear_pending(self) -> None:
        self._pending = False
        self.title_label.setText(self.EMPTY_TITLE)
        self.title_label.setToolTip("")
        self.hint_label.setText(self.EMPTY_HINT)
        self.clear_btn.hide()
        self._restyle()

    def resizeEvent(self, event) -> None:
        self.clear_btn.move(self.width() - self.clear_btn.width() - 14, 12)
        super().resizeEvent(event)

    def _restyle(self) -> None:
        from .theme import tokens

        name = "film" if getattr(self, "_pending", False) else "upload"
        self.icon.setPixmap(icons.pixmap(name, tokens()["accent"], 32))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        accent = pal.color(QPalette.ColorRole.Highlight)
        tint = QColor(accent)
        tint.setAlpha(int(34 * self._hover))
        border = _mix(QColor(pal.color(QPalette.ColorRole.Mid)), accent, self._hover)
        pen = QPen(border, 1.6, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(pal.color(QPalette.ColorRole.Base))
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        painter.drawRoundedRect(rect, 20, 20)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(tint)
        painter.drawRoundedRect(rect, 20, 20)

    def _on_anim(self, value) -> None:
        self._hover = float(value)
        self.update()

    def _set_hover(self, value: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._hover)
        self._anim.setEndValue(1.0 if value else 0.0)
        self._anim.start()

    def enterEvent(self, event) -> None:
        self._set_hover(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hover(False)
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()
            self._set_hover(True)

    def dragLeaveEvent(self, event) -> None:
        self._set_hover(False)

    def dropEvent(self, event) -> None:
        self._set_hover(False)
        event.acceptProposedAction()
        self.dropped.emit(event.mimeData())


class LanguagePicker(QMenu):
    """Aranabilir, işaretlenebilir dil listesi açan açılır menü."""

    changed = Signal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Dil ara")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        self.list.setFixedSize(260, 300)
        self.list.itemChanged.connect(self._on_item)
        layout.addWidget(self.search)
        layout.addWidget(self.list)
        action = QWidgetAction(self)
        action.setDefaultWidget(holder)
        self.addAction(action)
        self.aboutToShow.connect(self._on_show)
        self._order: list[str] = []

    def set_languages(self, available: list[tuple[str, str]], checked: list[str]) -> None:
        self._order = list(checked)
        self.list.blockSignals(True)
        self.list.clear()
        wanted = set(checked)
        for code, name in sorted(available, key=lambda cn: (cn[0] not in wanted, cn[1])):
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, code)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if code in wanted else Qt.CheckState.Unchecked)
            self.list.addItem(item)
        self.list.blockSignals(False)

    def _on_show(self) -> None:
        self.search.clear()
        self.search.setFocus()

    def _filter(self, text: str) -> None:
        needle = text.strip().casefold()
        for i in range(self.list.count()):
            item = self.list.item(i)
            code = str(item.data(Qt.ItemDataRole.UserRole))
            item.setHidden(bool(needle) and needle not in item.text().casefold() and needle != code)

    def _on_item(self, item: QListWidgetItem) -> None:
        code = str(item.data(Qt.ItemDataRole.UserRole))
        if item.checkState() == Qt.CheckState.Checked:
            if code not in self._order:
                self._order.append(code)
        elif code in self._order:
            self._order.remove(code)
        self.changed.emit(list(self._order))


class HeroTile(QAbstractButton):
    """Ana ekranın üstündeki büyük başlangıç kutucuğu (birincil olan vurgu renginde degrade)."""

    def __init__(self, title: str, subtitle: str, icon: str, primary: bool = False, parent=None):
        super().__init__(parent)
        self.title, self.subtitle, self.icon_name, self.primary = title, subtitle, icon, primary
        self.setText(title)
        self.setAccessibleName(title)
        self.setToolTip(subtitle)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(132)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._hover = 0.0
        self._anim = _hover_animation(self)

    def sizeHint(self) -> QSize:
        return QSize(240, 132)

    def _set_hover(self, value) -> None:
        self._hover = float(value)
        self.update()

    def enterEvent(self, event) -> None:
        _animate(self, 1.0)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        _animate(self, 0.0)
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lift = 2 * self._hover
        rect = QRectF(self.rect()).adjusted(1, 3 - lift, -1, -1 - lift)
        path = QPainterPath()
        path.addRoundedRect(rect, 18, 18)
        accent = QColor(t["accent"])
        if self.primary:
            grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
            grad.setColorAt(0.0, accent.lighter(108 + int(10 * self._hover)))
            end = QColor.fromHsvF((accent.hsvHueF() + 0.07) % 1.0, min(1.0, accent.hsvSaturationF() * 1.15),
                                  accent.valueF() * 0.8)
            grad.setColorAt(1.0, end)
            painter.fillPath(path, grad)
            fg = QColor(t["accent_text"])
            sub = QColor(fg)
            sub.setAlphaF(0.78)
            chip = QColor(255, 255, 255, 70)
        else:
            painter.fillPath(path, _mix(QColor(t["surface"]), QColor(t["surface2"]), self._hover))
            painter.setPen(QPen(_mix(QColor(t["line2"]), accent, self._hover * 0.7), 1))
            painter.drawPath(path)
            fg, sub = QColor(t["text"]), QColor(t["muted"])
            chip = QColor(accent)
            chip.setAlphaF(0.16)
        if self.hasFocus():
            painter.setPen(QPen(QColor(t["text"] if self.primary else t["accent"]), 2))
            painter.drawPath(path)
        box = QRectF(rect.left() + 22, rect.top() + 20, 44, 44)
        chip_path = QPainterPath()
        chip_path.addRoundedRect(box, 14, 14)
        painter.fillPath(chip_path, chip)
        pm = icons.pixmap(self.icon_name, t["accent_text"] if self.primary else t["accent"], 24)
        painter.drawPixmap(QRectF(box.center().x() - 12, box.center().y() - 12, 24, 24), pm, QRectF(pm.rect()))
        title_font = QFont(self.font())
        title_font.setBold(True)
        title_font.setPointSizeF(self.font().pointSizeF() + (5 if self.primary else 3))
        tfm, sfm = QFontMetrics(title_font), QFontMetrics(self.font())
        left, width = rect.left() + 22, rect.width() - 44
        painter.setFont(title_font)
        painter.setPen(fg)
        painter.drawText(QRectF(left, box.bottom() + 10, width, tfm.height()), Qt.AlignmentFlag.AlignLeft,
                         tfm.elidedText(self.title, Qt.TextElideMode.ElideRight, int(width)))
        painter.setFont(self.font())
        painter.setPen(sub)
        painter.drawText(QRectF(left, box.bottom() + 12 + tfm.height(), width, sfm.height()),
                         Qt.AlignmentFlag.AlignLeft,
                         sfm.elidedText(self.subtitle, Qt.TextElideMode.ElideRight, int(width)))


class RecentGrid(QListWidget):
    """Son projeler: küçük resimli kart ızgarası; yüksekliği içeriğe göre ayarlanır (sayfa kayar)."""

    CELL = QSize(236, 184)
    ICON = QSize(220, 124)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("RecentGrid")
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setMovement(QListWidget.Movement.Static)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setWrapping(True)
        self.setUniformItemSizes(True)
        self.setIconSize(self.ICON)
        self.setGridSize(self.CELL)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)

    def fit_height(self) -> None:
        per_row = max(1, self.viewport().width() // self.CELL.width())
        rows = max(1, -(-self.count() // per_row))
        self.setFixedHeight(rows * self.CELL.height() + 6)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit_height()


def _hover_animation(widget) -> QVariantAnimation:
    anim = QVariantAnimation(widget)
    anim.setDuration(160)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.valueChanged.connect(widget._set_hover)
    return anim


def _animate(widget, target: float) -> None:
    widget._anim.stop()
    widget._anim.setStartValue(widget._hover)
    widget._anim.setEndValue(target)
    widget._anim.start()


class HomePage(QWidget):
    """Ana ekran: yeni altyazı kutucukları, hazır şablonlar ve son projeler.

    Dil, şablon, ekleme biçimi ve Başlat "Yeni altyazı" ile ortada açılan pencerededir.
    """

    open_file_requested = Signal()
    open_project_requested = Signal()
    mime_dropped = Signal(QMimeData)
    url_submitted = Signal(str)
    project_chosen = Signal(str)
    profile_chosen = Signal(str)
    langs_chosen = Signal(list)
    bilingual_chosen = Signal(bool)
    output_chosen = Signal(str)
    advanced_toggled = Signal(bool)
    start_requested = Signal()  # bekleyen videoyla tüm adımları başlat
    open_in_editor_requested = Signal()  # bekleyen videoyu yalnızca düzenleyicide aç
    editor_requested = Signal()
    queue_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._langs: list[str] = []
        self._profile_key = ""
        self.current_settings = config.Settings  # yeni şablonun başlangıç değerleri; ana pencere değiştirir
        self._available: list[tuple[str, str]] = []
        self.pending: tuple[str, str] | None = None  # ("file" | "url", yol ya da adres)
        self._thumb_loader: ThumbLoader | None = None
        self._last_open: tuple[str, float] = ("", 0.0)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll = scroll
        outer.addWidget(scroll)
        holder = QWidget()
        scroll.setWidget(holder)
        center = QHBoxLayout(holder)
        body = QWidget()
        body.setMaximumWidth(1180)
        center.addStretch(1)
        center.addWidget(body, 12)
        center.addStretch(1)
        layout = QVBoxLayout(body)
        layout.setContentsMargins(36, 34, 36, 30)
        layout.setSpacing(14)

        # 1 — Yeni altyazı
        layout.addLayout(self._section("Yeni altyazı", ""))
        hero = QHBoxLayout()
        hero.setSpacing(14)
        self.new_btn = HeroTile("Yeni altyazı oluştur", "Video ya da ses dosyası seçin veya sürükleyip bırakın",
                                "plus", primary=True)
        self.new_btn.clicked.connect(self.open_new)
        self.link_tile = HeroTile("Linkten başla", "YouTube vb. bir linki yapıştırın", "download")
        self.link_tile.clicked.connect(self._open_new_with_link)
        self.queue_tile = HeroTile("Toplu iş", "Videoları sırayla işleyin", "queue")
        self.queue_tile.clicked.connect(self.queue_requested)
        hero.addWidget(self.new_btn, 2)
        hero.addWidget(self.link_tile, 1)
        hero.addWidget(self.queue_tile, 1)
        layout.addLayout(hero)

        # 2 — Hazır şablonlar
        layout.addSpacing(16)
        layout.addLayout(self._section("Hazır şablonlar",
                                       "Satır kurallarını, çıktıları ve yakma stilini tek tıkla ayarlar"))
        self.template_grid = QGridLayout()
        self.template_grid.setHorizontalSpacing(16)
        self.template_grid.setVerticalSpacing(8)
        for n in range(TEMPLATE_COLUMNS):
            self.template_grid.setColumnStretch(n, 1)
        self.cards: dict[str, TemplateCard] = {}
        self.new_template_card = NewTemplateCard()
        self.new_template_card.clicked.connect(self.create_template)
        layout.addLayout(self.template_grid)

        # 3 — Son projeler
        layout.addSpacing(16)
        head = self._section("Son projeler", "")
        open_project = QPushButton("Proje aç…")
        open_project.setObjectName("Link")
        open_project.setCursor(Qt.CursorShape.PointingHandCursor)
        icons.set_icon(open_project, "folder", role="muted", size=16)
        open_project.clicked.connect(self.open_project_requested)
        self.queue_btn = QPushButton("İş kuyruğu")
        self.queue_btn.setObjectName("Link")
        self.queue_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        icons.set_icon(self.queue_btn, "queue", role="muted", size=16)
        self.queue_btn.setToolTip("Birden çok videoyu sırayla işleyin. Birden çok dosya ya da bir klasör "
                                  "bırakınca da kuyruğa eklenir.")
        self.queue_btn.clicked.connect(self.queue_requested)
        head.addWidget(open_project)
        head.addWidget(self.queue_btn)
        self.queue_btn.hide()  # "Toplu iş" kutucuğu aynı işi görür; sayaç metni burada tutulur
        layout.addLayout(head)
        self.recent_list = RecentGrid()
        self.recent_list.itemClicked.connect(self._open_recent)
        self.recent_list.itemActivated.connect(self._open_recent)  # klavyeyle Enter
        layout.addWidget(self.recent_list)
        self.recent_empty = QLabel("Henüz proje yok. Açtığınız videolar burada küçük resimleriyle listelenir.")
        self.recent_empty.setWordWrap(True)
        self.recent_empty.setProperty("muted", True)
        layout.addWidget(self.recent_empty)
        layout.addStretch(1)

        self._build_new_sheet()
        self.template_editor = TemplateEditor(self)
        self.template_editor.saved.connect(self._on_template_saved)
        self.refresh_templates()
        self._update_link()
        self._update_start()
        self.set_languages([], [])

    # --- Yeni altyazı penceresi ---

    def _build_new_sheet(self) -> None:
        from .sheet import Sheet

        sheet = Sheet(self, "Yeni altyazı", "Videoyu ekleyin, seçimleri yapın ve Başlat'a basın.", center=True,
                      width=940)
        self.new_sheet = sheet
        sheet.done_btn.hide()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sheet_scroll = scroll
        inner = QWidget()
        scroll.setWidget(inner)
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(0, 0, 10, 6)
        layout.setSpacing(10)

        # Video
        layout.addLayout(self._step(1, "Video"))
        self.drop_zone = DropZone()
        self.drop_zone.clicked.connect(self.open_file_requested)
        self.drop_zone.dropped.connect(self.mime_dropped)
        self.drop_zone.clear_btn.clicked.connect(self.clear_pending)
        layout.addWidget(self.drop_zone)
        link_row = QHBoxLayout()
        link_row.setSpacing(8)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("ya da video linkini yapıştırın (YouTube vb.)")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._submit_url)
        self.url_edit.textChanged.connect(self._update_link)
        self.url_btn = QPushButton("Ekle")
        self.url_btn.setToolTip("Link Başlat'a basınca indirilir")
        icons.set_icon(self.url_btn, "download")
        self.url_btn.clicked.connect(self._submit_url)
        link_row.addWidget(self.url_edit, 1)
        link_row.addWidget(self.url_btn)
        layout.addLayout(link_row)

        # Dil
        layout.addSpacing(6)
        layout.addLayout(self._step(2, "Altyazı hangi dilde olsun?"))
        self.lang_grid = QGridLayout()
        self.lang_grid.setSpacing(10)
        layout.addLayout(self.lang_grid)
        self.lang_cards: dict[str, ChoiceCard] = {}
        self.more_langs = ChoiceCard("Başka dil", "Listeden seçin", "plus")
        self.more_langs.setCheckable(False)
        self.lang_picker = LanguagePicker(self)
        self.lang_picker.changed.connect(self._emit_langs)
        self.more_langs.clicked.connect(self._open_picker)
        # Çift dilli bir dil değil, seçilen çevirilerin biçimi: dillerin altında anahtarlı satır
        self.bilingual_card = SwitchRow("Çift dilli altyazı", "Üstte orijinal, altta çeviri", "translate",
                                        framed=True, owner_controlled=True)
        layout.addWidget(self.bilingual_card)
        self.bilingual_card.setToolTip(
            "Çevirinin yanında orijinal metin de yazılır: .srt/.vtt'de orijinal italik, .ass'te ve yakılmış "
            "videoda daha küçük. Dil öğrenenler için kullanışlıdır; satır başına yazı iki katına çıkar.")
        self.bilingual_card.clicked.connect(lambda: self.bilingual_chosen.emit(not self.bilingual_card.isChecked()))

        # Şablon
        layout.addSpacing(6)
        layout.addLayout(self._step(3, "Şablon"))
        self.sheet_template_grid = QGridLayout()
        self.sheet_template_grid.setSpacing(10)
        for n in range(SHEET_TEMPLATE_COLUMNS):
            self.sheet_template_grid.setColumnStretch(n, 1)
        self.sheet_cards: dict[str, ChoiceCard] = {}
        self.sheet_new_template = ChoiceCard("Yeni şablon oluştur", "Kendi kurallarınızı kaydedin", "plus")
        self.sheet_new_template.setCheckable(False)
        self.sheet_new_template.clicked.connect(self.create_template)
        layout.addLayout(self.sheet_template_grid)
        self.profile_note = QLabel("Özel kurallar kullanılıyor; bir şablon seçince onun kurallarına dönülür. "
                                   "Bu kuralları saklamak için “Yeni şablon oluştur”a tıklayın.")
        self.profile_note.setWordWrap(True)
        self.profile_note.setProperty("muted", True)
        self.profile_note.setProperty("small", True)
        self.profile_note.hide()
        layout.addWidget(self.profile_note)

        # Ekleme biçimi
        layout.addSpacing(6)
        layout.addLayout(self._step(4, "Altyazı videoya nasıl eklensin?"))
        outs = QGridLayout()
        outs.setSpacing(10)
        self.output_cards: dict[str, ChoiceCard] = {}
        for n, (key, (name, sub, icon)) in enumerate(OUTPUT_CHOICES.items()):
            card = ChoiceCard(name, sub, icon)
            card.clicked.connect(lambda _checked=False, k=key: self.output_chosen.emit(k))
            self.output_cards[key] = card
            outs.addWidget(card, 0, n)
        layout.addLayout(outs)

        # Gelişmiş ayarlar
        layout.addSpacing(8)
        self.settings_btn = QPushButton("Gelişmiş ayarlar")
        self.settings_btn.setObjectName("Disclosure")
        self.settings_btn.setCheckable(True)
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.setToolTip("Model, çeviri motoru, tanıma, çıktı dosyaları ve yakma stili")
        icons.set_icon(self.settings_btn, "chevron", role="muted", size=16)
        self.settings_btn.toggled.connect(self._on_advanced)
        layout.addWidget(self.settings_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.advanced = QFrame()
        self.advanced.setObjectName("AdvancedBox")
        self.advanced.setMinimumHeight(560)
        self.advanced_layout = QVBoxLayout(self.advanced)
        self.advanced_layout.setContentsMargins(0, 0, 0, 0)
        self.advanced.hide()
        layout.addWidget(self.advanced)
        layout.addStretch(1)
        sheet.set_content(scroll)

        # Alt çubuk: Yalnızca aç · Başlat
        self.start_hint = sheet.footer_label
        self.open_btn = QPushButton("Yalnızca aç")
        self.open_btn.setToolTip("Videoyu düzenleyicide açar; adımları siz başlatırsınız")
        self.open_btn.clicked.connect(self.open_in_editor_requested)
        self.start_btn = QPushButton("Başlat")
        self.start_btn.setObjectName("Primary")
        self.start_btn.setProperty("big", True)
        self.start_btn.setMinimumWidth(150)
        self.start_btn.setToolTip("Transkript, çeviri ve dışa aktarma bu seçimlerle sırayla çalışır")
        icons.set_icon(self.start_btn, "play", role="primary", size=14)
        self.start_btn.clicked.connect(self.start_requested)
        sheet.foot.addWidget(self.open_btn)
        sheet.foot.addWidget(self.start_btn)

    def open_new(self) -> None:
        self.new_sheet.open_sheet()

    def close_new(self) -> None:
        self.new_sheet.close_sheet()

    def _open_new_with_link(self) -> None:
        self.open_new()
        self.url_edit.setFocus()

    def _choose_template(self, key: str) -> None:
        self.profile_chosen.emit(key)
        self.open_new()

    # --- Şablonlar ---

    @staticmethod
    def _clear_grid(grid: QGridLayout, keep: QWidget) -> None:
        while grid.count():
            widget = grid.takeAt(0).widget()
            if widget is not None and widget is not keep:
                widget.hide()
                widget.deleteLater()

    def refresh_templates(self) -> None:
        """Hazır ve kullanıcının hazırladığı şablonların kartlarını yeniden kurar."""
        self._clear_grid(self.template_grid, self.new_template_card)
        self._clear_grid(self.sheet_template_grid, self.sheet_new_template)
        self.cards, self.sheet_cards = {}, {}
        for profile in ordered_profiles():
            key = profile.key
            card = TemplateCard(profile, with_menu=True)
            card.clicked.connect(lambda _checked=False, k=key: self._choose_template(k))
            card.edit_requested.connect(lambda p=profile: self.template_editor.open_edit(p))
            card.copy_requested.connect(lambda p=profile: self._copy_template(p))
            card.delete_requested.connect(lambda p=profile: self._delete_template(p))
            self.cards[key] = card
            small = ChoiceCard(profile.title, profile.short, SHAPE_ICONS.get(profile.shape, "film"))
            small.setToolTip(profile.description)
            small.clicked.connect(lambda _checked=False, k=key: self.profile_chosen.emit(k))
            self.sheet_cards[key] = small
        for grid, cards, last, columns in (
                (self.template_grid, self.cards, self.new_template_card, TEMPLATE_COLUMNS),
                (self.sheet_template_grid, self.sheet_cards, self.sheet_new_template, SHEET_TEMPLATE_COLUMNS)):
            for n, widget in enumerate([*cards.values(), last]):
                grid.addWidget(widget, n // columns, n % columns)
        self.set_profile(self._profile_key)

    def create_template(self) -> None:
        """Yeni şablon penceresini o anki ayarlarla dolu açar."""
        current = profiles.get(self._profile_key)
        self.template_editor.open_new(settings_values(self.current_settings()), current.shape if current else "yatay")

    def _copy_template(self, profile: profiles.Profile) -> None:
        name = f"{profile.title[:profiles.MAX_NAME - 8]} kopyası"
        self.template_editor.open_new(profile.values, profile.shape, name)

    def _on_template_saved(self, key: str) -> None:
        edited = bool(self.template_editor.key)
        selected = self._profile_key
        self.refresh_templates()
        if not edited or key == selected:  # yeni şablon seçilir; seçili şablon değiştiyse kuralları yenilenir
            self.profile_chosen.emit(key)

    def _delete_template(self, profile: profiles.Profile) -> None:
        if not confirm_delete(self, profile):
            return
        try:
            profiles.delete_custom(profile.key)
        except OSError as exc:
            QMessageBox.warning(self, "Şablon silinemedi", str(exc))
            return
        if self._profile_key == profile.key:
            self._profile_key = profiles.matching_profile(self.current_settings(), ignore=("outputs",))
        self.refresh_templates()

    # --- Gelişmiş ayarlar ---

    def set_advanced_widget(self, widget: QWidget) -> None:
        """İş ayarları panelini açılır bölüme alır (düzenleyicideki sağ sayfadan buraya taşınır)."""
        if widget.parentWidget() is not self.advanced:
            self.advanced_layout.addWidget(widget)
        widget.show()

    def _on_advanced(self, opened: bool) -> None:
        self.advanced.setVisible(opened)
        self.settings_btn.setText("Gelişmiş ayarları gizle" if opened else "Gelişmiş ayarlar")
        if opened:
            QTimer.singleShot(0, lambda: self.sheet_scroll.ensureWidgetVisible(self.advanced, 0, 40))
        self.advanced_toggled.emit(opened)

    # --- Yardımcılar ---

    @staticmethod
    def _section(text: str, subtitle: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        label = QLabel(text)
        font = label.font()
        font.setPointSize(font.pointSize() + 6)
        font.setBold(True)
        label.setFont(font)
        titles.addWidget(label)
        if subtitle:
            sub = QLabel(subtitle)
            sub.setProperty("muted", True)
            titles.addWidget(sub)
        row.addLayout(titles)
        row.addStretch(1)
        return row

    def _step(self, number: int, text: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(10)
        num = QLabel(str(number))
        num.setObjectName("StepNum")
        num.setFixedSize(24, 24)
        num.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(num)
        row.addWidget(self._heading(text))
        row.addStretch(1)
        return row

    @staticmethod
    def _heading(text: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setPointSize(font.pointSize() + 2)
        font.setBold(True)
        label.setFont(font)
        return label

    # --- Durum ---

    def set_profile(self, key: str) -> None:
        self._profile_key = key
        for group in (self.cards, self.sheet_cards):
            for k, card in group.items():
                card.setChecked(k == key)
        self.profile_note.setVisible(not key)

    def set_bilingual(self, on: bool) -> None:
        self.bilingual_card.setChecked(on and bool(self._langs))
        self.bilingual_card.setEnabled(bool(self._langs))
        self.bilingual_card.subtitle = ("Üstte orijinal, altta çeviri" if self._langs
                                        else "Önce bir çeviri dili seçin")
        self.bilingual_card.update()

    def set_output(self, outputs: list[str]) -> None:
        kind = output_kind(outputs)
        for k, card in self.output_cards.items():
            card.setChecked(k == kind)

    def set_languages(self, available: list[tuple[str, str]], checked: list[str]) -> None:
        """Dil kartlarını kurar: 'Videonun dilinde', varsayılan diller ve seçili diller."""
        self._available = list(available)
        names = dict(available)
        self._langs = [c for c in checked if c in names] if available else list(checked)
        shown = [c for c in DEFAULT_LANGS if c in names] + [c for c in self._langs if c not in DEFAULT_LANGS]
        while self.lang_grid.count():
            widget = self.lang_grid.takeAt(0).widget()
            if widget is not None and widget is not self.more_langs:
                widget.hide()  # silinene kadar ekranda kalmasın
                widget.deleteLater()
        self.lang_cards = {}
        original = ChoiceCard("Videonun dilinde", "Çeviri yapılmaz", "chat")
        original.clicked.connect(lambda: self._emit_langs([]))
        self.lang_cards[""] = original
        for code in shown:
            card = ChoiceCard(names.get(code, code), "Çevirisi eklenir", "globe")
            card.clicked.connect(lambda _checked=False, c=code: self._toggle_lang(c))
            self.lang_cards[code] = card
        widgets = list(self.lang_cards.values()) + [self.more_langs]
        for n, widget in enumerate(widgets):
            self.lang_grid.addWidget(widget, n // LANG_COLUMNS, n % LANG_COLUMNS)
        for n in range(LANG_COLUMNS):
            self.lang_grid.setColumnStretch(n, 1)
        for code, card in self.lang_cards.items():
            card.setChecked(code in self._langs if code else not self._langs)
        self.more_langs.subtitle = "Listeden seçin" if not available else f"{len(available)} dil"
        self.more_langs.setEnabled(bool(available))
        self.more_langs.update()
        if not self.lang_picker.isVisible():  # açıkken listeyi yeniden kurma: işaretlenen öğe silinmesin
            self.lang_picker.set_languages(available, self._langs)

    def refresh_recent(self) -> None:
        from .theme import tokens

        if self._thumb_loader is not None:
            self._thumb_loader.requestInterruption()
            self._thumb_loader = None
        self.recent_list.clear()
        items = recent.load_recent()[:24]
        placeholder = _thumb_placeholder(tokens(), RecentGrid.ICON)
        for item in items:
            path = Path(item["path"])
            name = path.name.removesuffix(".altyazi.json")
            ago = _ago(item.get("opened", 0))
            entry = QListWidgetItem(placeholder, f"{name}\n{ago}")
            entry.setData(Qt.ItemDataRole.UserRole, str(path))
            entry.setData(Qt.ItemDataRole.UserRole + 1, ago)
            entry.setToolTip(str(path))
            self.recent_list.addItem(entry)
        empty = self.recent_list.count() == 0
        self.recent_list.setVisible(not empty)
        self.recent_empty.setVisible(empty)
        self.recent_list.fit_height()
        if items:
            loader = ThumbLoader(items, self)
            loader.ready.connect(self._on_thumb)
            loader.finished.connect(lambda done=loader: self._on_thumbs_done(done))
            self._thumb_loader = loader
            loader.start()

    def _on_thumbs_done(self, loader: ThumbLoader) -> None:
        if self._thumb_loader is loader:
            self._thumb_loader = None
        loader.deleteLater()

    def _on_thumb(self, project: str, thumb: str, duration: float) -> None:
        for i in range(self.recent_list.count()):
            entry = self.recent_list.item(i)
            if entry.data(Qt.ItemDataRole.UserRole) != project:
                continue
            label = _clock(duration) if duration > 0 else ""
            if thumb:
                pixmap = QPixmap(thumb)
                if not pixmap.isNull():
                    entry.setIcon(QIcon(_rounded_thumb(pixmap, RecentGrid.ICON, 12, label)))
            if duration > 0:
                name = Path(project).name.removesuffix(".altyazi.json")
                ago = entry.data(Qt.ItemDataRole.UserRole + 1)
                entry.setText(f"{name}\n{label} · {ago}")

    # --- Bekleyen video ---

    def set_pending(self, kind: str, value: str) -> None:
        self.pending = (kind, value)
        if kind == "url":
            self.drop_zone.set_pending(value, "Link · Başlat'a basınca indirilir")
        else:
            path = Path(value)
            self.drop_zone.set_pending(path.name, f"{path.parent} · değiştirmek için başka video bırakın")
        self._update_start()
        self.open_new()

    def clear_pending(self) -> None:
        self.pending = None
        self.drop_zone.clear_pending()
        self._update_start()

    def _update_start(self) -> None:
        ready = self.pending is not None
        self.start_btn.setEnabled(ready)
        self.open_btn.setEnabled(ready)
        self.start_hint.setText("Hazır: transkript, çeviri ve dışa aktarma bu seçimlerle sırayla çalışır."
                                if ready else "Başlatmak için önce videoyu ekleyin.")

    # --- Olaylar ---

    def _toggle_lang(self, code: str) -> None:
        langs = list(self._langs)
        if code in langs:
            langs.remove(code)
        else:
            langs.append(code)
        self._emit_langs(langs)

    def _emit_langs(self, langs: list) -> None:
        self.langs_chosen.emit(list(langs))

    def _open_picker(self) -> None:
        self.lang_picker.popup(self.more_langs.mapToGlobal(self.more_langs.rect().bottomLeft()))

    def _update_link(self) -> None:
        self.url_btn.setEnabled(is_url(self.url_edit.text().strip()))

    def _submit_url(self) -> None:
        url = self.url_edit.text().strip()
        if is_url(url):
            self.url_edit.clear()
            self.url_submitted.emit(url)

    def _open_recent(self, item: QListWidgetItem) -> None:
        path = str(item.data(Qt.ItemDataRole.UserRole))
        now = time.monotonic()
        if self._last_open[0] == path and now - self._last_open[1] < 0.8:  # çift tıklamada ikinci kez açma
            return
        self._last_open = (path, now)
        self.project_chosen.emit(path)
