"""Sol gezinme şeridi: ana ekran, düzenleyici ve iş kuyruğu arasında geçiş; sözlük ve ayarlar."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QLabel, QToolButton, QVBoxLayout

from . import icons

PAGES = (("home", "home", "Ana ekran (Ctrl+Shift+H)"),
         ("editor", "editor", "Düzenleyici (Ctrl+Shift+E)"),
         ("queue", "queue", "İş kuyruğu (Ctrl+Shift+K)"))


class NavRail(QFrame):
    page_requested = Signal(str)  # "home" | "editor" | "queue"
    glossary_requested = Signal()
    settings_requested = Signal()

    WIDTH = 68

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("NavRail")
        self.setFixedWidth(self.WIDTH)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 16, 12, 14)
        layout.setSpacing(6)
        self.logo = QLabel(self)
        self.logo.setFixedSize(44, 44)
        self.logo.setToolTip("OtoVideoAltyazı")
        layout.addWidget(self.logo)
        layout.addSpacing(12)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.page_buttons: dict[str, QToolButton] = {}
        for key, icon, tip in PAGES:
            btn = self._button(icon, tip, checkable=True)
            btn.clicked.connect(lambda _c=False, k=key: self.page_requested.emit(k))
            self.group.addButton(btn)
            self.page_buttons[key] = btn
            layout.addWidget(btn)

        layout.addSpacing(10)
        self.glossary_btn = self._button("book", "Proje sözlüğü")
        self.glossary_btn.clicked.connect(self.glossary_requested)
        layout.addWidget(self.glossary_btn)
        layout.addStretch(1)
        self.settings_btn = self._button("gear", "Ayarlar (Ctrl+,)")
        self.settings_btn.clicked.connect(self.settings_requested)
        layout.addWidget(self.settings_btn)
        self._restyle()

    def _button(self, icon: str, tip: str, checkable: bool = False) -> QToolButton:
        btn = QToolButton(self)
        btn.setObjectName("RailButton")
        btn.setCheckable(checkable)
        btn.setToolTip(tip)
        btn.setAccessibleName(tip.split(" (")[0].split(":")[0])
        btn.setFixedSize(QSize(44, 44))
        icons.set_icon(btn, icon, role="rail", size=20)
        return btn

    def _restyle(self) -> None:
        self.logo.setPixmap(icons.logo(34))

    def set_page(self, key: str) -> None:
        btn = self.page_buttons.get(key)
        if btn is not None:
            btn.setChecked(True)

    def set_editor_tools_enabled(self, enabled: bool) -> None:
        """Sözlük düğmesi yalnızca düzenleyicide anlamlı."""
        self.glossary_btn.setVisible(enabled)
