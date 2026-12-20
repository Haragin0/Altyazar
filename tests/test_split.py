from __future__ import annotations

import copy

import pytest

from otoaltyazi.models import Cue, Project, TranslationTrack, Word
from otoaltyazi.segment import split_cue
from otoaltyazi.translate.base import translate_project
from otoaltyazi.ui.cue_table import COL_TEXT, CueTableModel


def _cue() -> Cue:
    words = [Word(0.0, 0.3, " Hello", 0.9), Word(0.3, 0.6, " everyone,", 0.9), Word(1.0, 1.3, " and", 0.9),
             Word(1.3, 1.6, " welcome", 0.9), Word(1.6, 2.0, " back.", 0.9)]
    return Cue(0.0, 2.3, "Hello everyone, and welcome back.", words, speaker=1)


def test_split_in_middle_prefers_punctuation_and_keeps_word_times():
    first, second = split_cue(_cue(), "en")
    assert (first.text, second.text) == ("Hello everyone,", "and welcome back.")
    assert [w.text for w in first.words] == [" Hello", " everyone,"] and len(second.words) == 3
    assert first.start == 0.0 and first.end == pytest.approx(0.9)  # son kelime + bekleme payı, sonrakinden önce
    assert second.start == 1.0 and second.end == 2.3
    assert first.speaker == second.speaker == 1


def test_split_at_time_uses_nearest_word_boundary():
    first, second = split_cue(_cue(), "en", at=1.45)
    assert (first.text, second.text) == ("Hello everyone, and", "welcome back.")
    assert first.end <= second.start == pytest.approx(1.3)
    first, _ = split_cue(_cue(), "en", at=5.0)  # satırın dışı: ortadan
    assert first.text == "Hello everyone,"


def test_split_never_breaks_inside_a_word():
    words = [Word(0.0, 0.4, " Çin", 0.9), Word(0.4, 0.6, "'in", 0.9), Word(0.6, 1.2, " başkenti", 0.9)]
    first, second = split_cue(Cue(0.0, 1.2, "Çin'in başkenti", words), "tr", at=0.45)
    assert (first.text, second.text) == ("Çin'in", "başkenti")
    assert split_cue(Cue(0.0, 1.0, "Merhaba", [Word(0.0, 1.0, " Merhaba")]), "tr") is None


def test_split_without_word_times_uses_text_and_time_ratio():
    cue = Cue(10.0, 14.0, "bir iki üç dört")  # elle düzeltilmiş: kelime zamanı yok
    first, second = split_cue(cue, "tr")
    assert (first.text, second.text) == ("bir iki", "üç dört")
    assert first.end == second.start and 11.5 < first.end < 12.5
    first, second = split_cue(cue, "tr", at=13.0)
    assert (first.text, second.text) == ("bir iki üç", "dört") and first.end == 13.0
    # Metin kelimelerle uyuşmuyorsa (ör. düzeltildiyse) kelime zamanları kullanılmaz.
    stale = _cue()
    stale.text = "Hi everyone, welcome back."
    first, second = split_cue(stale, "en")
    assert first.words == [] and first.text + " " + second.text == stale.text


def test_split_japanese_at_phrase_boundary():
    first, second = split_cue(Cue(0.0, 3.0, "今日はとても良い天気ですね"), "ja")
    assert first.text + second.text == "今日はとても良い天気ですね"
    assert first.text in ("今日は", "今日はとても", "今日はとても良い")


def test_project_split_splits_translations_and_marks_them_stale():
    cue = _cue()
    project = Project(media_path="x", language="en", cues=[cue, Cue(3.0, 4.0, "Next.")],
                      translations={"tr": TranslationTrack("x", ["Herkese merhaba ve tekrar hoş geldiniz.", "Sonraki."],
                                                           [cue.text, "Next."])})
    assert project.split_cue(0)
    assert [c.text for c in project.cues] == ["Hello everyone,", "and welcome back.", "Next."]
    track = project.translations["tr"]
    assert track.texts == ["Herkese merhaba ve", "tekrar hoş geldiniz.", "Sonraki."]
    assert project.stale_indices("tr") == [0, 1]
    assert not project.split_cue(2)  # tek kelime
    with pytest.raises(IndexError):
        project.split_cue(5)


def test_model_split_is_undoable(qtbot, sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    before = copy.deepcopy(sample_project.to_dict())
    assert model.split_row(2)
    assert model.rowCount() == 6 and model.undo_stack.undoText() == "3. satırı bölme"
    assert [c.text for c in sample_project.cues[2:4]] == ["Today we talk", "about cats."]
    model.undo_stack.undo()
    assert sample_project.to_dict() == before
    assert not model.split_row(99)


def test_main_window_split_uses_playhead(qtbot, sample_project, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    assert window.split_action.isEnabled() and window.split_action.shortcut().toString() == "Ctrl+B"

    # Seçim yoksa oynatma noktasındaki satır, oynatma noktasından bölünür.
    window.table.clearSelection()
    window.timeline.set_position(1.0)
    window.split_row()
    assert window.cue_model.rowCount() == 6
    assert window.project.cues[0].text == "Hello everyone"  # kelime zamanı yok: 1,0 sn metnin ortasına düşer
    assert "oynatma noktasından" in window.statusBar().currentMessage()

    # Zaman çizelgesindeki "Satırı burada böl" (satır dışı bir an → ortadan).
    window.split_at(5, 30.0)
    assert window.cue_model.rowCount() == 7
    assert "ortasından" in window.statusBar().currentMessage()
    window.undo()
    window.undo()
    assert window.cue_model.rowCount() == 5 and not window.dirty

    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "Hi")
    window.table.selectRow(0)
    window.split_row()
    assert "bölünemiyor" in window.statusBar().currentMessage()
    window.dirty = False
