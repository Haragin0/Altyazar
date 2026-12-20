"""Otomatik kaydetme ve kurtarma kopyaları."""

from __future__ import annotations

import os
import time

import pytest
from PySide6.QtWidgets import QMessageBox

from otoaltyazi import recovery
from otoaltyazi.models import Project
from otoaltyazi.ui.cue_table import COL_TEXT


@pytest.fixture(autouse=True)
def no_real_dialogs(monkeypatch):
    """Hiçbir soru kutusu gerçekten açılıp beklemesin. pytest-qt pencereleri kapatırken (değişiklik
    kaydedilmemişse) "Kaydedilsin mi?" sorulur; bu yama qtbot'tan önce kurulduğu için ondan sonra kalkar."""
    monkeypatch.setattr(QMessageBox, "exec", lambda box: QMessageBox.StandardButton.Discard)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)


def test_write_find_remove(sample_project, tmp_path):
    path = tmp_path / "p.altyazi.json"
    written = recovery.write(sample_project, path)
    assert written.parent == recovery.recovery_dir()
    item = recovery.find(str(path).upper() if os.name == "nt" else path, sample_project.media_path)
    assert item is not None and item.lines == 5 and item.project_path == str(path)
    assert item.load().cues[2].text == "Today we talk about cats."
    assert recovery.find(None, sample_project.media_path) is None  # anahtar proje yolundan
    recovery.remove(path, sample_project.media_path)
    assert recovery.find(path, sample_project.media_path) is None


def test_unsaved_project_keyed_by_media(sample_project):
    recovery.write(sample_project, None)
    item = recovery.find(None, sample_project.media_path)
    assert item is not None and item.project_path == "" and not item.is_stale()


def test_pending_drops_copies_older_than_project(sample_project, tmp_path):
    old, new = tmp_path / "eski.altyazi.json", tmp_path / "yeni.altyazi.json"
    for p in (old, new):
        sample_project.save(p)
    recovery.write(sample_project, old)
    recovery.write(sample_project, new)
    later, earlier = time.time() + 120, time.time() - 120
    os.utime(old, (later, later))  # proje kopyadan sonra kaydedilmiş
    os.utime(new, (earlier, earlier))  # kopyadan önce (dosya zamanı kopya anını birkaç ms geçebiliyor)
    items = recovery.pending()
    assert [i.project_path for i in items] == [str(new)]
    assert recovery.find(old, sample_project.media_path) is None  # eski kopya silindi


def test_corrupt_copy_is_ignored(sample_project):
    (recovery.recovery_dir() / f"bozuk{recovery.SUFFIX}").write_text("{", encoding="utf-8")
    recovery.write(sample_project, None)
    assert len(recovery.pending()) == 1


# --- Pencere ---

@pytest.fixture
def window(qtbot, sample_project, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    path = tmp_path / "örnek video.altyazi.json"
    sample_project.save(path)
    w = MainWindow()
    qtbot.addWidget(w)
    w.load_project(path, ask=False)
    return w


def answer(monkeypatch, label: str | None = None, standard=None):
    """Kurtarma sorusunda label düğmesine, kaydetme sorusunda standard düğmeye basılmış say."""
    def fake_exec(box):
        if standard is not None and box.standardButtons():
            return standard
        for button in box.buttons():
            if button.text() == label:
                box._clicked = button
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: getattr(box, "_clicked", None))


def test_autosave_only_when_dirty_and_changed(window):
    path = window.project_path
    assert not window.autosave()  # değişiklik yok
    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "Kurtarılacak satır.")
    assert window.autosave()
    assert not window.autosave()  # aynı içerik yeniden yazılmaz
    item = recovery.find(path, window.project.media_path)
    assert item.load().cues[0].text == "Kurtarılacak satır."
    assert Project.load(path).cues[0].text == "Hello everyone and welcome"  # proje dosyasına dokunulmaz


def test_save_and_undo_to_clean_remove_copy(window):
    path, media = window.project_path, window.project.media_path
    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "Bir.")
    window.autosave()
    assert window.save_project()
    assert recovery.find(path, media) is None
    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "İki.")
    window.autosave()
    window.undo()  # kaydedilmiş hâle dönüldü
    assert not window.dirty and recovery.find(path, media) is None


def test_discard_removes_copy(window, monkeypatch):
    path, media = window.project_path, window.project.media_path
    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "Atılacak.")
    window.autosave()
    answer(monkeypatch, standard=QMessageBox.StandardButton.Discard)
    assert window._confirm_discard()
    assert recovery.find(path, media) is None


def test_autosave_project_setting_saves_file(window):
    window.settings.autosave_project = True
    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "Doğrudan kaydedildi.")
    assert window.autosave()
    assert not window.dirty and Project.load(window.project_path).cues[0].text == "Doğrudan kaydedildi."
    assert recovery.pending() == []


def test_crash_then_restore_on_next_start(window, qtbot, monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    path = window.project_path
    window.cue_model.setData(window.cue_model.index(1, COL_TEXT), "Çökmeden önceki düzeltme.")
    window.autosave()
    # Çökme: pencere kapatılmadan bırakılır; yeni oturum açılır.
    second = MainWindow()
    qtbot.addWidget(second)
    answer(monkeypatch, "Geri yükle")
    second.offer_recovery()
    assert second.project is not None and second.dirty
    assert second.project_path == path and second.project.cues[1].text == "Çökmeden önceki düzeltme."
    assert "*" in second.windowTitle()
    assert second.save_project() and Project.load(path).cues[1].text == "Çökmeden önceki düzeltme."
    assert recovery.pending() == []


def test_later_then_offered_when_project_opened(window, qtbot, monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    path = window.project_path
    window.cue_model.setData(window.cue_model.index(1, COL_TEXT), "Sonra sorulacak.")
    window.autosave()
    second = MainWindow()
    qtbot.addWidget(second)
    answer(monkeypatch, "Sonra")
    second.offer_recovery()
    assert second.project is None and len(recovery.pending()) == 1
    answer(monkeypatch, "Geri yükle")
    second.load_project(path, ask=False)
    assert second.dirty and second.project.cues[1].text == "Sonra sorulacak."


def test_delete_copy_choice(window, qtbot, monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    window.cue_model.setData(window.cue_model.index(1, COL_TEXT), "Silinecek.")
    window.autosave()
    second = MainWindow()
    qtbot.addWidget(second)
    answer(monkeypatch, "Kopyayı sil")
    second.offer_recovery()
    assert second.project is None and recovery.pending() == []


def test_timer_follows_setting(window):
    window.settings.autosave_minutes = 3
    window.apply_autosave_settings()
    assert window._autosave_timer.isActive() and window._autosave_timer.interval() == 180_000
    window.settings.autosave_minutes = 0
    window.apply_autosave_settings()
    assert not window._autosave_timer.isActive()


def test_settings_dialog_fields(qtbot):
    from otoaltyazi import config
    from otoaltyazi.ui.settings_dialog import SettingsDialog

    s = config.Settings()
    dialog = SettingsDialog(s)
    qtbot.addWidget(dialog)
    assert dialog.autosave_spin.value() == 2 and not dialog.autosave_project_check.isChecked()
    dialog.autosave_spin.setValue(0)
    dialog.autosave_project_check.setChecked(True)
    dialog.accept()
    assert s.autosave_minutes == 0 and s.autosave_project
