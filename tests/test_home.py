from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, Qt, QUrl

from otoaltyazi import config, profiles, recent
from otoaltyazi.cli import apply_overrides, build_parser
from otoaltyazi.subtitles import BurnStyle, write_burn_ass


def test_profiles_apply_and_match():
    settings = config.Settings()
    assert profiles.matching_profile(settings) == "youtube"  # varsayılanlar YouTube profiline denk
    profiles.apply_profile(settings, "dikey")
    assert settings.max_line_chars == 24 and "hard" in settings.outputs and settings.burn_position == "raised"
    assert profiles.matching_profile(settings) == "dikey"
    settings.outputs = ["hard", "srt"]  # sıra önemsiz
    assert profiles.matching_profile(settings) == "dikey"
    settings.max_cps = 25
    assert profiles.matching_profile(settings) == ""
    settings.target_langs = ["de"]
    profiles.apply_profile(settings, "yayin")
    assert settings.max_cps == 17 and settings.target_langs == ["de"]  # dil seçimine dokunulmaz
    with pytest.raises(ValueError):
        profiles.apply_profile(settings, "yok")


def test_cli_profile_then_overrides():
    settings = config.Settings()
    apply_overrides(settings, build_parser().parse_args(["run", "x.mp4", "--profile", "Dikey", "--outputs", "srt"]))
    assert settings.max_line_chars == 24 and settings.outputs == ["srt"]


def test_raised_burn_position(tmp_path):
    from otoaltyazi.segment import SegmentRules

    settings = config.Settings()
    profiles.apply_profile(settings, "dikey")
    style = BurnStyle.from_settings(settings)
    assert style.position == "raised"
    path = write_burn_ass(tmp_path / "a.ass", [(0.0, 1.0, "Merhaba")], "tr", SegmentRules(), 1080, 1920, style)
    text = path.read_text(encoding="utf-8-sig")
    assert ",422," in text.split("Style: Default", 1)[1].splitlines()[0]  # 1920 × 0,22 alt boşluk


def test_recent_projects(tmp_path):
    a, b = tmp_path / "a.altyazi.json", tmp_path / "b.altyazi.json"
    a.write_text("{}", encoding="utf-8")
    b.write_text("{}", encoding="utf-8")
    recent.remember(a)
    recent.remember(b)
    recent.remember(a)
    assert [Path(i["path"]).name for i in recent.load_recent()] == ["a.altyazi.json", "b.altyazi.json"]
    b.unlink()
    assert len(recent.load_recent()) == 1 and len(recent.load_recent(existing_only=False)) == 2
    recent.forget(a)
    assert recent.load_recent() == []


def test_home_flow(qtbot, monkeypatch, sample_project, fake_translator, tmp_path):
    from otoaltyazi.translate.base import translate_project
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    assert window.stack.currentWidget() is window.home
    assert window.home.cards["youtube"].isChecked()
    assert not window.home.recent_list.isVisible() or window.home.recent_list.count() == 0

    window.home.cards["dikey"].click()
    assert window.settings.max_line_chars == 24 and window.out_checks["hard"].isChecked()
    assert window.home.cards["dikey"].isChecked() and not window.home.cards["youtube"].isChecked()
    assert window.home.output_cards["burn"].isChecked()
    assert config.load_settings().burn_position == "raised"
    assert window.burn_pos.currentData() == "raised"

    # Çıktı kartı profili bozmaz; ek dosya seçimleri korunur
    window.out_checks["vtt"].setChecked(True)
    window.home.output_cards["embed"].click()
    assert window.settings.outputs == ["srt", "vtt", "soft"] and window.out_checks["soft"].isChecked()
    assert window.home.cards["dikey"].isChecked() and window.home.output_cards["embed"].isChecked()
    assert not window.home.output_cards["burn"].isChecked()

    # Dil kartları: seçim sırası korunur, "Videonun dilinde" hepsini kaldırır
    window.home.lang_cards[""].click()
    window.home.lang_cards["en"].click()
    window.home.lang_cards["tr"].click()
    assert window.settings.target_langs == ["en", "tr"] and window.checked_langs() == ["en", "tr"]
    assert config.load_settings().target_langs == ["en", "tr"]
    assert window.home.lang_cards["en"].isChecked() and not window.home.lang_cards[""].isChecked()
    window.home.lang_picker.changed.emit(["en", "tr", "de"])
    assert window.settings.target_langs == ["en", "tr", "de"] and "de" in window.home.lang_cards

    # Çift dilli kartı aç/kapa; çeviri dili yokken devre dışı
    card = window.home.bilingual_card
    assert card.isEnabled() and not card.isChecked()
    card.click()
    assert window.settings.bilingual and window.bilingual_check.isChecked() and card.isChecked()
    card.click()
    assert not window.settings.bilingual and not card.isChecked()
    window.home.lang_cards[""].click()
    assert window.settings.target_langs == [] and window.home.lang_cards[""].isChecked()
    assert not card.isEnabled()

    # Kart sırası: dikey solda, yayın kalitesi sağda
    window.show()
    qtbot.waitExposed(window)
    xs = {k: c.mapTo(window.home, c.rect().topLeft()).x() for k, c in window.home.cards.items()}
    assert xs["dikey"] < xs["youtube"] < xs["yayin"]

    # Gelişmiş ayarlar ana ekranda açılır; içindeki değişiklik kartlara yansır
    window.home.settings_btn.click()
    assert window.home.advanced.isVisible() and window.side_panel.isVisible()
    assert window.side_panel.parentWidget() is window.home.advanced
    window.out_checks["hard"].setChecked(True)
    qtbot.waitUntil(lambda: window.home.output_cards["burn"].isChecked(), timeout=1000)
    assert "hard" in config.load_settings().outputs
    window.home.settings_btn.click()
    assert not window.home.advanced.isVisible()
    window.job_settings_btn.click()  # düzenleyicide aynı panel sağdaki sayfaya geçer
    assert window.side_panel.parentWidget() is window.settings_sheet.panel and window.side_panel.isVisible()
    window.show_home()
    assert window.side_panel.parentWidget() is window.home.advanced and not window.settings_sheet.isVisible()

    # Bırakılan proje düzenleyicide açılır ve son projelere eklenir
    translate_project(sample_project, "tr", fake_translator)
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    window.home.mime_dropped.emit(mime)
    assert window.stack.currentWidget() is window.editor and window.cue_model.rowCount() == 5
    window.show_home()
    assert window.home.recent_list.count() == 1

    # Son projeler: tek tıkla açılır, çift tıklama ikinci kez açmaz; süre arka planda eklenir
    opened = []
    window.home.project_chosen.connect(opened.append)
    item = window.home.recent_list.item(0)
    window.home._on_thumb(item.data(Qt.ItemDataRole.UserRole), "", 125.0)
    assert "2:05" in item.text()
    window.home.recent_list.itemClicked.emit(item)
    window.home.recent_list.itemActivated.emit(item)
    assert opened == [str(path.resolve())] and window.stack.currentWidget() is window.editor
    window.show_home()

    # Ana ekrana bırakılan video Başlat'a kadar bekler
    calls = []
    monkeypatch.setattr(window, "download_url", lambda: calls.append("indir"))
    monkeypatch.setattr(window, "start_all", lambda: calls.append("hepsi"))
    monkeypatch.setattr(window, "set_media", lambda p, auto_run=False: calls.append(("aç", Path(p).name, auto_run)))
    assert not window.home.start_btn.isEnabled()
    video = tmp_path / "klip.mp4"
    video.write_bytes(b"0")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(video))])
    window.home.mime_dropped.emit(mime)
    assert calls == [] and window.home.pending == ("file", str(video).replace("\\", "/"))
    assert window.home.start_btn.isEnabled() and window.home.drop_zone.title_label.text() == "klip.mp4"
    window.home.start_btn.click()
    assert calls == [("aç", "klip.mp4", True)] and window.home.pending is None
    assert not window.home.start_btn.isEnabled()
    window.home.mime_dropped.emit(mime)
    window.home.drop_zone.clear_btn.click()
    assert window.home.pending is None and window.home.drop_zone.title_label.text() == "Videoyu buraya bırakın"

    # Link: "Yalnızca aç" yalnızca indirir, Başlat tüm adımları çalıştırır
    calls.clear()
    window.home.url_edit.setText("https://www.youtube.com/watch?v=abc")
    window.home.url_btn.click()
    assert window.home.pending == ("url", "https://www.youtube.com/watch?v=abc") and calls == []
    window.home.open_btn.click()
    assert calls == ["indir"] and window.url_edit.text().endswith("abc")
    window.show_home()
    window.home.url_edit.setText("https://example.com/v")
    window.home.url_btn.click()
    window.home.start_btn.click()
    assert calls[-1] == "hepsi" and window.url_edit.text() == "https://example.com/v"


def test_nav_rail_switches_pages(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    rail = window.rail
    assert rail.page_buttons["home"].isChecked() and rail.glossary_btn.isHidden()
    rail.page_buttons["editor"].click()
    assert window.stack.currentWidget() is window.editor and not rail.glossary_btn.isHidden()
    window.show()
    window.job_settings_btn.click()  # iş ayarları sağdan açılır
    assert window.settings_sheet.isVisible() and window.side_panel.isVisible()
    assert window.side_panel.tabText(1) == "Çeviri"
    window.settings_sheet.done_btn.click()
    assert not window.settings_sheet.isVisible()
    rail.page_buttons["queue"].click()
    assert window.stack.currentWidget() is window.queue_page and rail.page_buttons["queue"].isChecked()
    window.show_home()  # menüden geçişte de şerit izler
    assert rail.page_buttons["home"].isChecked()


def test_recent_thumbnail_and_duration(qtbot, tmp_path, monkeypatch):
    import subprocess

    from PySide6.QtGui import QColor, QImage

    from otoaltyazi import media
    from otoaltyazi.ui import thumbs

    try:
        paths = media.find_ffmpeg("")
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")
    monkeypatch.setattr(config, "cache_dir", lambda: tmp_path / "cache")
    video = tmp_path / "klip.mp4"
    subprocess.run([paths.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=0x204060:s=640x360:d=4:r=10",
                    "-pix_fmt", "yuv420p", str(video)], check=True, capture_output=True)
    project = tmp_path / "klip.altyazi.json"
    project.write_text('{"media_path": "%s", "duration": 4.0}' % video.as_posix(), encoding="utf-8")

    loader = thumbs.ThumbLoader([{"path": str(project), "media": ""}])
    results = []
    loader.ready.connect(lambda *args: results.append(args))
    loader.start()
    qtbot.waitUntil(lambda: bool(results), timeout=10000)
    loader.wait()
    project_path, thumb, duration = results[0]
    assert project_path == str(project) and duration == 4.0
    image = QImage(thumb)
    assert image.width() == thumbs.THUMB_WIDTH and image.height() == 180
    pixel = QColor(image.pixel(160, 90))
    assert abs(pixel.red() - 0x20) < 12 and abs(pixel.blue() - 0x60) < 12
    assert thumbs.thumb_cache(video) == Path(thumb)  # ikinci açılışta önbellekten


def test_home_sections_and_new_dialog(qtbot, monkeypatch, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    qtbot.waitExposed(window)
    home = window.home
    # Üstten alta: yeni altyazı, hazır şablonlar, son projeler
    ys = [w.mapTo(home, w.rect().topLeft()).y() for w in (home.new_btn, home.cards["youtube"], home.recent_empty)]
    assert ys == sorted(ys)
    assert not home.new_sheet.isVisible()
    home.new_btn.click()
    assert home.new_sheet.isVisible() and home.drop_zone.isVisible()
    home.close_new()
    # Şablon tıklanınca uygulanır ve pencere açılır
    home.cards["yayin"].click()
    assert window.settings.max_cps == 17.0 and home.new_sheet.isVisible()
    assert home.cards["yayin"].isChecked() and home.sheet_cards["yayin"].isChecked()
    home.close_new()
    # Bırakılan video pencereyi açar; Başlat pencereyi kapatır
    calls = []
    monkeypatch.setattr(window, "set_media", lambda p, auto_run=False: calls.append(auto_run))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0")
    home.set_pending("file", str(video))
    assert home.new_sheet.isVisible()
    home.start_btn.click()
    assert calls == [True] and not home.new_sheet.isVisible()

