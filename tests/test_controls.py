"""Anahtarlı satır, ayar grubu ve Clipchamp tarzı düzenleyici araçları."""

from __future__ import annotations

from otoaltyazi.ui.controls import SettingsGroup, SwitchRow


def test_switch_row_toggles_and_owner_control(qtbot):
    row = SwitchRow("Çift dilli", "Üstte orijinal", "translate")
    qtbot.addWidget(row)
    row.click()
    assert row.isChecked()
    row.click()
    assert not row.isChecked()

    owned = SwitchRow("Çift dilli", framed=True, owner_controlled=True)
    qtbot.addWidget(owned)
    clicks = []
    owned.clicked.connect(lambda: clicks.append(1))
    owned.click()
    assert clicks == [1] and not owned.isChecked()  # durumu sahibi koyar
    owned.setChecked(True)
    assert owned.isChecked()
    assert owned.sizeHint().height() >= 58


def test_settings_group_rows(qtbot):
    from PySide6.QtWidgets import QComboBox

    group = SettingsGroup("Konuşma tanıma", "wave")
    qtbot.addWidget(group)
    combo = QComboBox()
    group.add_row("Model", combo, "Büyük model daha doğru")
    group.add_widget(SwitchRow("Konuşmacıları ayır"))
    group.show()
    qtbot.waitExposed(group)
    assert combo.isVisible() and group.rows.count() == 3  # satır, ayraç, satır


def test_editor_rail_and_timeline_tools(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    assert window.job_settings_btn.text() == "Ayarlar"
    tools = {b.accessibleName(): b for b in window.timeline_panel.findChildren(type(window.style_btn))}
    for name in ("Geri al", "Yinele", "Satırı böl", "Sonraki satırla birleştir", "Seçili satırları sil"):
        assert name in tools
    # Düğmeler eylemlerinin etkinliğini izler
    window.undo_action.setEnabled(True)
    assert tools["Geri al"].isEnabled()
    window.undo_action.setEnabled(False)
    assert not tools["Geri al"].isEnabled()


def test_language_model_switches_roundtrip(qtbot):
    from otoaltyazi import config
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    assert set(window.lang_model_checks) == {"tr"}
    assert window.whisper_combo.findData(config.TURKISH_WHISPER) < 0  # artık ana model seçeneği değil
    window.lang_model_checks["tr"].setChecked(True)
    window._sync_settings()
    assert window.settings.language_models.get("tr") == config.TURKISH_WHISPER
    assert config.load_settings().language_models.get("tr") == config.TURKISH_WHISPER
    window.lang_model_checks["tr"].setChecked(False)
    window._sync_settings()
    assert "tr" not in window.settings.language_models
