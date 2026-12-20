"""Uygulamanın kart diline uyan ortak denetimler: anahtarlı satır, seçim kartı ve ayar grubu."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QRectF, QSize, Qt, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from . import icons


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor.fromRgbF(a.redF() + (b.redF() - a.redF()) * t, a.greenF() + (b.greenF() - a.greenF()) * t,
                           a.blueF() + (b.blueF() - a.blueF()) * t, a.alphaF() + (b.alphaF() - a.alphaF()) * t)


class SwitchRow(QAbstractButton):
    """Ad, isteğe bağlı açıklama ve sağda aç/kapa anahtarı.

    ``framed`` ise kendi kartını çizer (kart ızgaralarında); değilse ayar grubunun içinde düz satırdır.
    ``owner_controlled`` ise tıklamak durumu değiştirmez, yalnızca ``clicked`` yayar (durumu sahibi koyar).
    """

    TRACK = QSize(38, 22)

    def __init__(self, title: str, subtitle: str = "", icon: str = "", *, framed: bool = False,
                 owner_controlled: bool = False, parent=None):
        super().__init__(parent)
        self.title, self.subtitle, self.icon_name = title, subtitle, icon
        self.framed = framed
        self.owner_controlled = owner_controlled
        self.setCheckable(True)
        self.setText(title)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._hover = 0.0
        self._knob = 0.0
        self._hover_anim = self._animation(self._set_hover, 150)
        self._knob_anim = self._animation(self._set_knob, 170)
        self.toggled.connect(self._on_toggled)

    def _animation(self, slot, ms: int) -> QVariantAnimation:
        anim = QVariantAnimation(self)
        anim.setDuration(ms)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        anim.valueChanged.connect(slot)
        return anim

    def nextCheckState(self) -> None:
        if not self.owner_controlled:
            super().nextCheckState()

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        lines = 2 if self.subtitle else 1
        height = max(self.TRACK.height(), fm.height() * lines + 4) + (26 if self.framed else 16)
        return QSize(260, max(44 if not self.framed else 58, height))

    def minimumSizeHint(self) -> QSize:
        return QSize(160, self.sizeHint().height())

    def _set_hover(self, value) -> None:
        self._hover = float(value)
        self.update()

    def _set_knob(self, value) -> None:
        self._knob = float(value)
        self.update()

    def _on_toggled(self, checked: bool) -> None:
        self._knob_anim.stop()
        if not self.isVisible():
            self._knob = 1.0 if checked else 0.0
            return
        self._knob_anim.setStartValue(self._knob)
        self._knob_anim.setEndValue(1.0 if checked else 0.0)
        self._knob_anim.start()

    def showEvent(self, event) -> None:
        self._knob = 1.0 if self.isChecked() else 0.0
        super().showEvent(event)

    def enterEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(0.0)
        self._hover_anim.start()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        accent = QColor(t["accent"])
        enabled = self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        if self.framed:
            path = QPainterPath()
            path.addRoundedRect(rect, 14, 14)
            painter.fillPath(path, _mix(QColor(t["surface"]), QColor(t["surface2"]), self._hover))
            border = _mix(QColor(t["line2"]), accent, self._hover * 0.75) if enabled else QColor(t["line"])
            if self.hasFocus():
                border = accent
            painter.setPen(QPen(border, 1))
            painter.drawPath(path)
        elif self._hover > 0 and enabled:
            hover = QColor(t["surface2"])
            hover.setAlphaF(self._hover)
            path = QPainterPath()
            path.addRoundedRect(rect, 10, 10)
            painter.fillPath(path, hover)
        if self.hasFocus() and not self.framed:
            painter.setPen(QPen(accent, 1, Qt.PenStyle.DashLine))
            painter.drawRoundedRect(rect, 10, 10)

        pad = 14 if self.framed else 10
        x = rect.left() + pad
        if self.icon_name:
            box = QRectF(x, rect.center().y() - 18, 36, 36)
            chip = QPainterPath()
            chip.addRoundedRect(box, 10, 10)
            painter.fillPath(chip, QColor(t["raised"]))
            pm = icons.pixmap(self.icon_name, t["muted"] if enabled else t["disabled"], 20)
            painter.drawPixmap(QRectF(box.center().x() - 10, box.center().y() - 10, 20, 20), pm, QRectF(pm.rect()))
            x = box.right() + 12

        # Anahtar
        track = QRectF(rect.right() - pad - self.TRACK.width(), rect.center().y() - self.TRACK.height() / 2,
                       self.TRACK.width(), self.TRACK.height())
        on = self._knob
        track_color = _mix(QColor(t["line2"]), accent, on) if enabled else QColor(t["line"])
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_color)
        painter.drawRoundedRect(track, track.height() / 2, track.height() / 2)
        knob_d = track.height() - 6
        knob_x = track.left() + 3 + (track.width() - knob_d - 6) * on
        painter.setBrush(QColor(t["accent_text"] if on > 0.5 and enabled else "#FFFFFF"))
        painter.drawEllipse(QRectF(knob_x, track.top() + 3, knob_d, knob_d))

        # Metin
        width = max(10, int(track.left() - 12 - x))
        title_font = QFont(self.font())
        if self.framed:
            title_font.setBold(True)
        tfm, sfm = QFontMetrics(title_font), QFontMetrics(self.font())
        height = tfm.height() + (sfm.height() + 1 if self.subtitle else 0)
        y = rect.center().y() - height / 2
        painter.setFont(title_font)
        painter.setPen(QColor(t["text"] if enabled else t["disabled"]))
        painter.drawText(QRectF(x, y, width, tfm.height()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         tfm.elidedText(self.title, Qt.TextElideMode.ElideRight, width))
        if self.subtitle:
            painter.setFont(self.font())
            painter.setPen(QColor(t["muted"] if enabled else t["disabled"]))
            painter.drawText(QRectF(x, y + tfm.height() + 1, width, sfm.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             sfm.elidedText(self.subtitle, Qt.TextElideMode.ElideRight, width))


class ChoiceCard(QAbstractButton):
    """Simge, ad ve tek satır açıklamadan oluşan seçim kartı.

    Seçili olup olmadığını sahibi belirler (``setChecked``); tıklamak yalnızca ``clicked`` yayar.
    Üstüne gelince kenar ve zemin kısa bir animasyonla belirginleşir.
    """

    def __init__(self, title: str, subtitle: str = "", icon: str = "", parent=None):
        super().__init__(parent)
        self.title = title
        self.subtitle = subtitle
        self.icon_name = icon
        self.setCheckable(True)
        self.setText(title)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._hover = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._set_hover)
        self._pixmaps: dict[tuple, object] = {}

    def nextCheckState(self) -> None:  # seçimi sahibi yapar
        pass

    def sizeHint(self) -> QSize:
        return QSize(190, 70)

    def minimumSizeHint(self) -> QSize:
        return QSize(130, 70)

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

    def _pixmap(self, name: str, color: str, size: int):
        key = (name, color, size)
        if key not in self._pixmaps:
            self._pixmaps[key] = icons.pixmap(name, color, size)
        return self._pixmaps[key]

    def paintEvent(self, _event) -> None:
        from .theme import tokens

        t = tokens()
        accent = QColor(t["accent"])
        checked = self.isChecked()
        enabled = self.isEnabled()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        surface = QColor(t["surface"])
        if checked:
            bg = surface
            border = accent
            width = 2.0
        else:
            bg = _mix(surface, QColor(t["surface2"]), self._hover)
            border = _mix(QColor(t["line2"]), accent, self._hover * 0.75)
            width = 1.0
        if self.hasFocus() and not checked:
            border = accent
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(width / 2, width / 2, -width / 2, -width / 2), 14, 14)
        painter.fillPath(path, bg)
        if checked:
            tint = QColor(accent)
            tint.setAlphaF(0.12 + 0.05 * self._hover)
            painter.fillPath(path, tint)
        painter.setPen(QPen(border, width))
        painter.drawPath(path)

        x = rect.left() + 14
        if self.icon_name:
            box = QRectF(x, rect.center().y() - 18, 36, 36)
            chip = QColor(accent if checked else QColor(t["raised"]))
            if checked:
                chip.setAlphaF(0.22)
            chip_path = QPainterPath()
            chip_path.addRoundedRect(box, 10, 10)
            painter.fillPath(chip_path, chip)
            color = t["accent"] if checked or self._hover > 0.5 else t["muted"]
            if not enabled:
                color = t["disabled"]
            pm = self._pixmap(self.icon_name, color, 20)
            painter.drawPixmap(QRectF(box.center().x() - 10, box.center().y() - 10, 20, 20), pm,
                               QRectF(pm.rect()))
            x = box.right() + 12
        right = rect.right() - (34 if checked else 14)

        title_font = QFont(self.font())
        title_font.setBold(True)
        sub_font = QFont(self.font())
        sub_font.setPointSizeF(max(7.0, self.font().pointSizeF() - 0.5))
        tfm, sfm = QFontMetrics(title_font), QFontMetrics(sub_font)
        width_left = max(10, int(right - x))
        text_h = tfm.height() + (sfm.height() + 2 if self.subtitle else 0)
        y = rect.center().y() - text_h / 2
        painter.setFont(title_font)
        painter.setPen(QColor(t["text"] if enabled else t["disabled"]))
        painter.drawText(QRectF(x, y, width_left, tfm.height()), Qt.AlignmentFlag.AlignLeft
                         | Qt.AlignmentFlag.AlignVCenter, tfm.elidedText(self.title, Qt.TextElideMode.ElideRight,
                                                                        width_left))
        if self.subtitle:
            painter.setFont(sub_font)
            painter.setPen(QColor(t["muted"] if enabled else t["disabled"]))
            painter.drawText(QRectF(x, y + tfm.height() + 2, width_left, sfm.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             sfm.elidedText(self.subtitle, Qt.TextElideMode.ElideRight, width_left))
        if checked:
            badge = QRectF(rect.right() - 28, rect.top() + 10, 18, 18)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(badge)
            pm = self._pixmap("check", t["accent_text"], 12)
            painter.drawPixmap(QRectF(badge.center().x() - 6, badge.center().y() - 6, 12, 12), pm,
                               QRectF(pm.rect()))


class SettingsGroup(QFrame):
    """Yuvarlak köşeli ayar grubu: başlık ve alt alta satırlar (solda ad ve açıklama, sağda denetim)."""

    def __init__(self, title: str, icon: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("SettingsGroup")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 12, 6, 8)
        outer.setSpacing(2)
        head = QHBoxLayout()
        head.setContentsMargins(10, 0, 10, 4)
        head.setSpacing(8)
        if icon:
            glyph = QLabel()
            glyph.setObjectName("GroupIcon")
            self._glyph, self._glyph_name = glyph, icon
            self._restyle()
            head.addWidget(glyph)
        label = QLabel(title)
        label.setObjectName("GroupTitle")
        head.addWidget(label)
        head.addStretch(1)
        outer.addLayout(head)
        self.rows = QVBoxLayout()
        self.rows.setSpacing(0)
        outer.addLayout(self.rows)
        self._count = 0

    def _restyle(self) -> None:
        from .theme import tokens

        if getattr(self, "_glyph", None) is not None:
            self._glyph.setPixmap(icons.pixmap(self._glyph_name, tokens()["accent"], 18))

    def changeEvent(self, event) -> None:
        # Tema değişince grup simgesi yeni vurgu rengiyle yeniden çizilsin
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._restyle()
        super().changeEvent(event)

    def _separator(self) -> None:
        if self._count:
            line = QFrame()
            line.setObjectName("RowSep")
            line.setFixedHeight(1)
            self.rows.addWidget(line)
        self._count += 1

    def add_row(self, title: str, control: QWidget | None = None, hint: str = "", *,
                stretch_control: bool = False) -> QWidget:
        """Solda ad (ve soluk açıklama), sağda denetim olan satır ekler."""
        self._separator()
        row = QWidget()
        row.setObjectName("SettingRow")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(16)
        texts = QVBoxLayout()
        texts.setSpacing(1)
        name = QLabel(title)
        texts.addWidget(name)
        if hint:
            sub = QLabel(hint)
            sub.setProperty("muted", True)
            sub.setProperty("small", True)
            sub.setWordWrap(True)
            texts.addWidget(sub)
        layout.addLayout(texts, 1)
        if control is not None:
            if not stretch_control:
                control.setMinimumWidth(min(240, max(control.minimumWidth(), 200)))
                control.setMaximumWidth(340)
            layout.addWidget(control, 1 if stretch_control else 0)
        self.rows.addWidget(row)
        return row

    def add_widget(self, widget: QWidget, margins: tuple[int, int, int, int] = (0, 1, 0, 1)) -> None:
        """Tüm genişliği kaplayan öğe (anahtarlı satır, liste, not)."""
        self._separator()
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(*margins)
        layout.addWidget(widget)
        self.rows.addWidget(holder)
