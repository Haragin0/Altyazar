"""Küçük geçiş animasyonları: sayfa değişiminde yumuşak geçiş ve kapanan katmanın sönmesi.

Animasyonlar yalnızca görüntüyü etkiler; durum (görünürlük, geçerli sayfa) hemen değişir. Böylece
testler ve klavye kısayolları animasyonu beklemez.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QStackedWidget, QWidget

ENABLED = True
FADE_MS = 190


def _ghost(host: QWidget, source: QWidget, duration: int = FADE_MS) -> None:
    """``source``'un anlık görüntüsünü ``host`` üstünde gösterip söndürür."""
    if not ENABLED or not source.isVisible() or source.width() <= 0 or source.height() <= 0:
        return
    pixmap = source.grab()
    ghost = QLabel(host)
    ghost.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    ghost.setPixmap(pixmap)
    ghost.setGeometry(source.geometry() if source.parentWidget() is host else host.rect())
    effect = QGraphicsOpacityEffect(ghost)
    effect.setOpacity(1.0)
    ghost.setGraphicsEffect(effect)
    ghost.show()
    ghost.raise_()
    anim = QPropertyAnimation(effect, b"opacity", ghost)
    anim.setDuration(duration)
    anim.setStartValue(1.0)
    anim.setEndValue(0.0)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    anim.finished.connect(ghost.deleteLater)
    anim.start()


def fade_to(stack: QStackedWidget, widget: QWidget) -> None:
    """Yığında ``widget``'a geçer; eski sayfa üstünde kısa süre sönerek kaybolur."""
    if stack.currentWidget() is widget:
        return
    if stack.isVisible():
        _ghost(stack, stack)
    stack.setCurrentWidget(widget)


def fade_out(widget: QWidget, duration: int = FADE_MS) -> None:
    """Gizlenmek üzere olan ``widget``'ın görüntüsünü ebeveyni üstünde söndürür."""
    parent = widget.parentWidget()
    if parent is not None:
        _ghost(parent, widget, duration)
