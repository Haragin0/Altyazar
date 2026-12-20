"""Kullanıcının kendi şablonları: saklama, eşleşme, komut satırı ve ana ekran."""

from __future__ import annotations

import json

import pytest

from otoaltyazi import config, profiles
from otoaltyazi.cli import apply_overrides, build_parser


def _values(**changes) -> dict:
    return {**profiles.recommended("yatay"), **changes}


def test_save_edit_and_delete():
    assert profiles.load_custom() == []
    first = profiles.save_custom("Podcast", "dikey", _values(max_line_chars=30))
    second = profiles.save_custom("Belgesel", "sinema", _values(max_cps=15.5))
    assert [p.name for p in profiles.load_custom()] == ["Podcast", "Belgesel"]
    loaded = profiles.get(first.key)
    assert loaded.custom and loaded.shape == "dikey" and loaded.values["max_line_chars"] == 30
    assert "15,5 krk/sn" in profiles.get(second.key).short
    profiles.save_custom("Podcast 2", "dikey", _values(max_line_chars=26), first.key)
    assert [(p.key, p.name) for p in profiles.load_custom()] == [(first.key, "Podcast 2"), (second.key, "Belgesel")]
    profiles.delete_custom(first.key)
    assert profiles.get(first.key) is None and [p.name for p in profiles.load_custom()] == ["Belgesel"]


def test_names_are_unique():
    saved = profiles.save_custom("Podcast", "yatay", _values())
    assert profiles.name_taken("podcast") and not profiles.name_taken("Podcast", except_key=saved.key)
    assert profiles.name_taken("Dikey video")  # hazır şablonun karttaki adı


def test_values_are_cleaned():
    values = profiles.clean_values({"max_line_chars": 500, "max_lines": "iki", "max_cps": True, "burn_color": "mor",
                                    "outputs": ["hard", "srt", "yok"], "burn_box": 1, "fazla": 3})
    assert values["max_line_chars"] == 80 and values["max_lines"] == 2 and values["max_cps"] == 20.0
    assert values["burn_color"] == "white" and values["outputs"] == ["srt", "hard"] and values["burn_box"] is False
    assert "fazla" not in values and isinstance(values["max_line_chars"], int)


def test_broken_file_is_kept_aside():
    path = profiles.custom_path()
    path.write_text("[{bozuk", encoding="utf-8")
    assert profiles.load_custom() == [] and path.is_file()
    profiles.save_custom("Yeni", "yatay", _values())
    assert [p.name for p in profiles.load_custom()] == ["Yeni"]
    kept = list(path.parent.glob("sablonlar-bozuk-*.json"))
    assert len(kept) == 1 and kept[0].read_text(encoding="utf-8") == "[{bozuk"
    path.write_text(json.dumps([{"key": "youtube", "name": "Taklit", "values": {}}, {"name": "Anahtarsız"}, 5]),
                    encoding="utf-8")
    assert profiles.load_custom() == []


def test_last_applied_template_wins_among_equals():
    settings = config.Settings()
    twin = profiles.save_custom("YouTube'un aynısı", "yatay", _values())
    assert profiles.matching_profile(settings) == "youtube"
    profiles.apply_profile(settings, twin.key)
    assert profiles.matching_profile(settings) == twin.key
    assert config.Settings.from_dict(settings.to_dict()).template == twin.key
    settings.max_line_chars = 50
    assert profiles.matching_profile(settings) == ""


def test_template_color_does_not_leak_into_builtin():
    settings = config.Settings(burn_color="yellow")
    profiles.apply_profile(settings, "dikey")
    assert settings.burn_color == "yellow"  # ayarlardan elle seçilen renk hazır profilde korunur
    custom = profiles.save_custom("Sarı", "dikey", _values(burn_color="yellow"))
    profiles.apply_profile(settings, custom.key)
    profiles.apply_profile(settings, "youtube")
    assert settings.burn_color == "white"


def test_cli_accepts_template_name():
    profiles.save_custom("Podcast Kliplerim", "dikey", _values(max_line_chars=31))
    settings = config.Settings()
    apply_overrides(settings, build_parser().parse_args(["run", "x.mp4", "--profile", "podcast kliplerim"]))
    assert settings.max_line_chars == 31
    with pytest.raises(ValueError):
        apply_overrides(settings, build_parser().parse_args(["run", "x.mp4", "--profile", "yok"]))


def test_create_template_from_home(qtbot, monkeypatch):
    from otoaltyazi.ui import home as home_module
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    home, editor = window.home, window.home.template_editor
    window.burn_scale.setValue(1.3)  # alanlar o anki ayarlarla gelir
    home.new_template_card.click()
    assert editor.isVisible() and editor.scale.value() == 1.3
    editor.save()
    assert editor.isVisible() and "ad verin" in editor.name_error.text()
    editor.name_edit.setText("Dikey video")
    editor.save()
    assert editor.isVisible() and "bir şablon var" in editor.name_error.text()

    editor.shape_cards["dikey"].click()  # yeni şablonda biçimin önerilen kuralları gelir
    assert editor.chars.value() == 24 and editor.highlight.isChecked() and editor.output_cards["burn"].isChecked()
    assert editor.look_note.isHidden()
    editor.chars.setValue(28)
    editor.color.setCurrentIndex(editor.color.findData("yellow"))
    editor.name_edit.setText("  Podcast   kliplerim ")
    editor.save()
    assert not editor.isVisible()
    key = window.settings.template
    assert profiles.get(key).name == "Podcast kliplerim"
    assert home.cards[key].isChecked() and home.sheet_cards[key].isChecked() and not home.cards["youtube"].isChecked()
    assert window.settings.max_line_chars == 28 and window.burn_color.currentData() == "yellow"
    assert config.load_settings().template == key

    # Düzenleme: biçim yalnızca önizlemeyi değiştirir; seçili şablonun yeni kuralları hemen uygulanır
    home.cards[key].edit_requested.emit()
    editor.shape_cards["yatay"].click()
    assert editor.chars.value() == 28
    editor.chars.setValue(33)
    editor.save()
    assert window.settings.max_line_chars == 33 and profiles.get(key).shape == "yatay"
    assert len(profiles.load_custom()) == 1

    # Seçili olmayan şablonu düzenlemek ayarlara dokunmaz
    window.apply_profile("youtube")
    home.cards[key].edit_requested.emit()
    editor.chars.setValue(36)
    editor.save()
    assert window.settings.max_line_chars == 42 and home.cards["youtube"].isChecked()

    # Hazır şablonun kopyası
    home.cards["yayin"].copy_requested.emit()
    assert editor.name_edit.text() == "Yayın kalitesi kopyası" and editor.cps.value() == 17
    editor.close_sheet()
    assert len(profiles.load_custom()) == 1
    assert home.cards["yayin"].menu_btn is None and home.cards[key].menu_btn is not None

    # Silme: onaylanmazsa durur
    monkeypatch.setattr(home_module, "confirm_delete", lambda *_args: False)
    home.cards[key].delete_requested.emit()
    assert key in home.cards
    monkeypatch.setattr(home_module, "confirm_delete", lambda *_args: True)
    home.cards[key].delete_requested.emit()
    assert key not in home.cards and key not in home.sheet_cards and profiles.load_custom() == []


def test_wizard_keeps_custom_template(qtbot):
    from otoaltyazi.ui.setup_wizard import SetupWizard

    custom = profiles.save_custom("Podcast", "dikey", _values(max_line_chars=30))
    settings = profiles.apply_profile(config.Settings(), custom.key)
    wizard = SetupWizard(settings, run_checks=False)
    qtbot.addWidget(wizard)
    assert wizard.profile.profile() == custom.key
    assert wizard.result_settings().max_line_chars == 30
