from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from otoaltyazi import config


def test_theme_menu_applies_and_persists(qtbot):
    from otoaltyazi.ui import theme
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    app = QApplication.instance()
    hints = app.styleHints()
    try:
        assert window.theme_actions["dark"].isChecked()  # varsayılan: Stüdyo (koyu)
        window.theme_actions["light"].trigger()
        assert hints.colorScheme() == Qt.ColorScheme.Light
        assert config.load_settings().theme == "light"
        assert theme.tokens() is theme.LIGHT and app.palette().window().color().name() == theme.LIGHT["bg"].lower()
        assert theme.LIGHT["accent"] in app.styleSheet()
        window.set_theme("dark")
        assert hints.colorScheme() == Qt.ColorScheme.Dark and window.theme_actions["dark"].isChecked()
        assert theme.is_dark() and theme.DARK["surface"] in app.styleSheet()
        window.set_theme("bilinmeyen")  # geçersiz değer sisteme döner
        assert config.load_settings().theme == "system"
    finally:
        theme.reset_theme()


def test_icons_follow_theme(qtbot):
    from PySide6.QtWidgets import QPushButton

    from otoaltyazi.ui import icons, theme

    btn = QPushButton("Oynat")
    qtbot.addWidget(btn)
    try:
        theme.apply_theme("dark")
        icons.set_icon(btn, "play")
        dark = btn.icon().pixmap(16, 16).toImage()
        theme.apply_theme("light")  # refresh_themed_widgets simgeyi yeni renkle üretir
        light = btn.icon().pixmap(16, 16).toImage()
        assert btn.property("iconName") == "play" and dark != light
        assert not icons.logo(34).isNull()
    finally:
        theme.reset_theme()


def test_choice_card_paints_with_theme_tokens(qtbot):
    from PySide6.QtGui import QColor

    from otoaltyazi.ui.home import ChoiceCard
    from otoaltyazi.ui.theme import tokens

    card = ChoiceCard("YouTube", "Yatay video", "monitor")
    qtbot.addWidget(card)
    card.resize(220, 70)
    card.click()
    assert not card.isChecked()  # seçimi sahibi yapar
    card.setChecked(True)
    image = card.grab().toImage()
    border = QColor(image.pixel(image.width() // 2, 2))
    accent = QColor(tokens()["accent"])
    assert abs(border.red() - accent.red()) < 40 and abs(border.blue() - accent.blue()) < 40
