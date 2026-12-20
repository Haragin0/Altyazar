from __future__ import annotations

from otoaltyazi import config
from otoaltyazi.ui.setup_wizard import CheckRow, SetupWizard, gpu_ok


def test_gpu_detection_from_checks():
    assert gpu_ok([]) is None
    assert gpu_ok([{"name": "GPU (CUDA)", "status": "ok"}]) is True
    assert gpu_ok([{"name": "GPU (CUDA)", "status": "warn"}]) is False


def test_wizard_result_and_gpu_recommendation(qtbot, monkeypatch):
    monkeypatch.setattr(config, "get_deepl_key", lambda: None)  # kullanıcının gerçek anahtarı görülmesin
    settings = config.Settings()
    settings.engine = "nllb"
    wizard = SetupWizard(settings, run_checks=False)
    qtbot.addWidget(wizard)
    assert wizard.transcribe.model() == "large-v3"
    wizard.transcribe.apply_gpu(False)  # GPU yok: hafif model önerilir
    assert wizard.transcribe.model() == "large-v3-turbo" and "CPU" in wizard.transcribe.recommend.text()

    wizard.transcribe.source_combo.setCurrentIndex(wizard.transcribe.source_combo.findData("en"))
    wizard.translate.target_combo.setCurrentIndex(wizard.translate.target_combo.findData("de"))
    wizard.profile.buttons["dikey"].setChecked(True)
    wizard.profile.out_edit.setText("D:/Altyazilar")
    result = wizard.result_settings()
    assert result.whisper_model == "large-v3-turbo" and result.source_lang == "en"
    assert result.target_langs == ["de"] and result.engine == "nllb"
    assert result.max_line_chars == 24 and result.output_dir == "D:/Altyazilar"
    assert settings.whisper_model == "large-v3"  # sihirbaz Bitir'e kadar ayarlara dokunmaz

    wizard.done_page.initializePage()
    assert "Dikey video" in wizard.done_page.summary_text() and "Almanca" in wizard.done_page.summary_text()

    # DeepL seçilip anahtar yoksa sayfa geçilmez
    wizard.translate.deepl_btn.setChecked(True)
    assert not wizard.translate.validatePage()
    wizard.translate.key_edit.setText("deneme-anahtari:fx")
    assert wizard.translate.validatePage() and wizard.deepl_key() == "deneme-anahtari:fx"
    wizard.translate.nllb_btn.setChecked(True)
    assert wizard.deepl_key() == ""


def test_turkish_model_recommended_for_turkish_videos(qtbot):
    wizard = SetupWizard(config.Settings(), run_checks=False)
    qtbot.addWidget(wizard)
    page = wizard.transcribe
    page.source_combo.setCurrentIndex(page.source_combo.findData("tr"))
    # Bitig ana model değil, Türkçe videolarda devreye giren dile özel model
    assert page.model() == "large-v3" and page.lang_checks["tr"].isChecked() and "Bitig" in page.lang_hint.text()
    assert wizard.result_settings().language_models == {"tr": config.TURKISH_WHISPER}
    assert wizard.result_settings().whisper_model == "large-v3"
    page.source_combo.setCurrentIndex(page.source_combo.findData("en"))
    assert not page.lang_hint.text()
    page.apply_gpu(False)  # GPU yoksa büyük model önerilmez, Bitig de kapanır
    assert page.model() == "large-v3-turbo" and not page.lang_checks["tr"].isChecked()
    page.source_combo.setCurrentIndex(page.source_combo.findData("tr"))
    assert not page.lang_checks["tr"].isChecked()


def test_late_gpu_result_keeps_the_users_model(qtbot):
    wizard = SetupWizard(config.Settings(), run_checks=False)
    qtbot.addWidget(wizard)
    page = wizard.transcribe
    page.buttons["large-v3"].click()  # kullanıcı bilerek seçti; kontrol sonra bitti
    page.apply_gpu(False)
    assert page.model() == "large-v3"
    assert page.buttons["large-v3-turbo"].badge.text() == "Önerilen" and not page.buttons["large-v3"].badge.text()


def test_steps_and_validation(qtbot, monkeypatch):
    monkeypatch.setattr(config, "get_deepl_key", lambda: None)
    wizard = SetupWizard(config.Settings(), run_checks=False)
    qtbot.addWidget(wizard)
    wizard.go_to(4)  # görülmemiş adıma atlanmaz
    assert wizard.current_index() == 0 and not wizard.steps[2].isEnabled()
    for _ in range(3):
        wizard.next()
    assert wizard.current_index() == 3 and wizard.steps[1].isEnabled()
    wizard.translate.deepl_btn.click()
    wizard.next()  # anahtar yok
    assert wizard.current_index() == 3 and not wizard.translate.key_error.isHidden()
    wizard.translate.target_combo.setCurrentIndex(0)  # çeviri yoksa motor ve anahtar sorulmaz
    wizard.next()
    assert wizard.current_index() == 4
    wizard.profile.buttons["dikey"].click()
    assert wizard.profile.profile() == "dikey"
    wizard.next()
    assert wizard.done_page.values["target"].text() == "Çeviri yapılmaz"
    # Geri dönüp motor seçilirse ileri giderken o adım yeniden doğrulanır
    wizard.go_to(0)
    wizard.translate.target_combo.setCurrentIndex(1)
    wizard.go_to(5)
    assert wizard.current_index() == 3


def test_check_results_are_listed(qtbot):
    wizard = SetupWizard(config.Settings(), run_checks=False)
    qtbot.addWidget(wizard)
    page = wizard.check
    page.panel.checked.emit([{"name": "GPU (CUDA)", "status": "fail", "detail": "Kütüphane eksik", "action": "gpu"},
                             {"name": "ffmpeg", "status": "ok", "detail": "9.1"}])
    assert "desteği eksik" in page.verdict_title.text() and len(page.group.findChildren(CheckRow)) == 2
    page.panel.checked.emit([{"name": "GPU (CUDA)", "status": "ok", "detail": "RTX"}])
    assert "kullanılacak" in page.verdict_title.text() and len(page.group.findChildren(CheckRow)) == 1


def test_onboarding_covers_window_until_closed(qtbot, monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow
    from otoaltyazi.ui.settings_dialog import DoctorPanel

    monkeypatch.setattr(DoctorPanel, "run", lambda self: None)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    window.open_setup_wizard()
    wizard = window.setup_wizard
    assert wizard.isVisible() and wizard.geometry() == window.rect()
    assert not window.centralWidget().isEnabled() and not window.menuBar().isEnabled() and not window.acceptDrops()
    window.open_setup_wizard()
    assert window.setup_wizard is wizard  # ikinci kez açılmaz
    before = window.settings.whisper_model
    wizard.transcribe.buttons["small"].click()
    wizard.skip()
    assert window.setup_wizard is None and window.settings.whisper_model == before
    assert window.centralWidget().isEnabled() and window.menuBar().isEnabled() and window.acceptDrops()

    window.open_setup_wizard()
    window.setup_wizard.transcribe.buttons["small"].click()
    window.setup_wizard.translate.nllb_btn.click()
    for _ in range(6):
        window.setup_wizard.next()
    assert window.setup_wizard is None and config.load_settings().whisper_model == "small"


def test_old_bitig_main_model_is_migrated(tmp_path):
    import json

    path = tmp_path / "ayarlar.json"
    path.write_text(json.dumps({"whisper_model": config.TURKISH_WHISPER, "language_models": {"ja": "anime-whisper"}}),
                    encoding="utf-8")
    s = config.load_settings(path)
    assert s.whisper_model == "large-v3"
    # Artık sunulmayan Japonca modeli bırakılır
    assert s.language_models == {"tr": config.TURKISH_WHISPER}


def test_turkish_model_always_batched():
    from otoaltyazi.transcribe import use_batching

    assert use_batching(config.TURKISH_WHISPER, False)  # sıralı modda bozuluyor
    assert not use_batching("large-v3", False) and use_batching("large-v3", True)
    assert not use_batching("large-v3-turbo", True)


def test_window_applies_wizard_result(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    settings = config.Settings()
    settings.target_langs = ["fr"]
    settings.engine = "nllb"
    settings.whisper_model = "medium"
    window.apply_wizard_result(settings)
    assert window.checked_langs() == ["fr"] and window.whisper_combo.currentData() == "medium"
    saved = config.load_settings()
    assert saved.target_langs == ["fr"] and saved.whisper_model == "medium"
