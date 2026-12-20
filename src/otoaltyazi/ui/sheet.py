"""Açılır sayfa: sayfanın üstünü karartır, dışına tıklayınca ya da Esc ile kapanır.

Varsayılan olarak sağdan kayar; ``center=True`` ile ortada, yukarı kayarak açılan pencere olur.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget

from . import icons, motion

SHEET_WIDTH = 460


class Sheet(QWidget):
    """Ebeveyninin tamamını kaplayan karartma ve sağda (ya da ortada) içerik paneli."""

    closed = Signal()

    def __init__(self, parent: QWidget, title: str, subtitle: str = "", *, center: bool = False,
                 width: int = SHEET_WIDTH):
        super().__init__(parent)
        self.center = center
        self.dismiss_outside = True  # dışına tıklayınca kapansın mı
        self.panel_width = width
        self.setObjectName("SheetOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, False)
        self.panel = QFrame(self)
        self.panel.setObjectName("Dialog" if center else "Sheet")
        layout = QVBoxLayout(self.panel)
        layout.setContentsMargins(24, 22, 24, 18)
        layout.setSpacing(14)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("PageTitle")
        titles.addWidget(self.title)
        self.subtitle = QLabel(subtitle)
        self.subtitle.setProperty("muted", True)
        self.subtitle.setWordWrap(True)
        self.subtitle.setVisible(bool(subtitle))
        titles.addWidget(self.subtitle)
        head.addLayout(titles, 1)
        self.close_btn = QToolButton()
        self.close_btn.setObjectName("Outline")
        self.close_btn.setFixedSize(38, 38)
        self.close_btn.setToolTip("Kapat (Esc)")
        self.close_btn.setAccessibleName("Kapat")
        icons.set_icon(self.close_btn, "x", size=16)
        self.close_btn.clicked.connect(self.close_sheet)
        head.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)

        self.body = QVBoxLayout()
        self.body.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.body, 1)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.foot = foot
        self.footer_label = QLabel("")
        self.footer_label.setProperty("muted", True)
        self.footer_label.setWordWrap(True)
        foot.addWidget(self.footer_label, 1)
        self.done_btn = QPushButton("Bitti")
        self.done_btn.setObjectName("Primary")
        self.done_btn.clicked.connect(self.close_sheet)
        foot.addWidget(self.done_btn)
        layout.addLayout(foot)

        QShortcut(QKeySequence("Escape"), self, self.close_sheet,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        parent.installEventFilter(self)
        self._dim = 150
        self._dim_anim = QVariantAnimation(self)
        self._dim_anim.setDuration(220)
        self._dim_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._dim_anim.valueChanged.connect(self._set_dim)
        self._slide = QPropertyAnimation(self.panel, b"pos", self)
        self._slide.setDuration(260)
        self._slide.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.hide()

    def set_content(self, widget: QWidget) -> None:
        self.body.addWidget(widget, 1)
        widget.show()  # başka bir yerden taşındıysa gizli kalmasın

    def open_sheet(self) -> None:
        self._fit()
        if motion.ENABLED and not self.isVisible():
            end = self.panel.pos()
            start = QPoint(end.x(), end.y() + 28) if self.center else QPoint(self.width(), end.y())
            self._slide.setStartValue(start)
            self._slide.setEndValue(end)
            self.panel.move(start)
            self._dim_anim.setStartValue(0)
            self._dim_anim.setEndValue(150)
            self._dim = 0
            self._slide.start()
            self._dim_anim.start()
        self.show()
        self.raise_()
        self.panel.setFocus()

    def close_sheet(self) -> None:
        if self.isVisible():
            self._slide.stop()
            self._dim_anim.stop()
            motion.fade_out(self, 170)
            self.hide()
            self.closed.emit()

    def _set_dim(self, value) -> None:
        self._dim = int(value)
        self.update()

    def _fit(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        self._slide.stop()
        self.setGeometry(parent.rect())
        if self.center:
            width = min(self.panel_width, self.width() - 48)
            height = max(200, self.height() - 56)
            self.panel.setGeometry((self.width() - width) // 2, (self.height() - height) // 2, width, height)
        else:
            width = min(self.panel_width, self.width())
            self.panel.setGeometry(self.width() - width, 0, width, self.height())

    def eventFilter(self, obj, event) -> bool:
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self._fit()
        return super().eventFilter(obj, event)

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(5, 6, 10, self._dim))

    def mousePressEvent(self, event) -> None:
        if self.dismiss_outside and not self.panel.geometry().contains(event.position().toPoint()):
            self.close_sheet()
        event.accept()
