from __future__ import annotations

import copy

import pytest

from otoaltyazi.models import Cue, Project, Word
from otoaltyazi.translate.base import translate_project
from otoaltyazi.ui.cue_table import COL_END, COL_START, COL_TEXT, COL_TRANS, CueTableModel
from otoaltyazi.ui.undo import ProjectState


@pytest.fixture
def model(qtbot, sample_project, fake_translator) -> CueTableModel:
    translate_project(sample_project, "tr", fake_translator)
    sample_project.cues[0].words = [Word(0.0, 0.5, " Hello", 0.9), Word(0.5, 2.0, " everyone", 0.4)]
    sample_project.cues[1].speaker = 0
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    return model


def _state(model: CueTableModel) -> dict:
    return copy.deepcopy(model.project.to_dict())


def _check_undo_redo(model: CueTableModel, before: dict) -> None:
    """Son adım geri alınınca 'before'a, yinelenince düzenlenmiş hâle dönülmeli."""
    after = _state(model)
    assert after != before
    model.undo_stack.undo()
    assert _state(model) == before
    model.undo_stack.redo()
    assert _state(model) == after


@pytest.mark.parametrize("edit", [
    lambda m: m.setData(m.index(2, COL_TEXT), "Today we talk about dogs."),
    lambda m: m.setData(m.index(0, COL_TEXT), "Hi everyone"),  # kelime zamanları da geri gelmeli
    lambda m: m.setData(m.index(2, COL_TRANS), "Bugün köpekler."),
    lambda m: m.setData(m.index(0, COL_START), "00:00.250"),
    lambda m: m.setData(m.index(0, COL_END), "00:01.800"),
    lambda m: m.set_times(3, 8.5, 11.2),
    lambda m: m.set_speaker(1, None),
    lambda m: m.set_speaker(3, 1),
    lambda m: m.apply_translation("tr", {3: "Harikalar", 4: "insanlar için."}),
    lambda m: m.delete_rows([1, 3]),
    lambda m: m.merge_with_next(0),
    lambda m: m.apply_retranscription({"start": 4.0, "end": 12.6, "cues": [Cue(5.0, 7.0, "Brand new").to_dict()]}),
    lambda m: m.edit_project("sözlük", lambda p: p.glossary.setdefault("tr", {}).update({"cats": "kediler"}) or True),
])
def test_every_edit_can_be_undone_and_redone(model, edit):
    before = _state(model)
    assert edit(model) is not False
    assert model.undo_stack.count() == 1
    _check_undo_redo(model, before)


def test_noop_edits_are_not_recorded(model):
    assert not model.setData(model.index(1, COL_TEXT), "to our little channel.")
    assert not model.setData(model.index(1, COL_TRANS), model.project.translations["tr"].texts[1])
    assert not model.setData(model.index(0, COL_START), "00:00.000")
    assert not model.setData(model.index(0, COL_END), "abc")
    assert not model.set_times(0, 0.0, 2.0)
    assert not model.set_speaker(1, 0)
    assert not model.delete_rows([])
    assert not model.merge_with_next(4)
    assert not model.edit_project("hiçbir şey", lambda p: False)
    assert model.undo_stack.count() == 0


def test_steps_undo_in_order_and_new_edit_drops_redo(model, qtbot):
    original = _state(model)
    model.setData(model.index(0, COL_TEXT), "First edit")
    first = _state(model)
    model.delete_rows([4])
    model.set_times(0, 0.1, 1.9)
    assert model.undo_stack.undoText() == "1. satırın zamanı"

    with qtbot.waitSignal(model.restored) as signal:
        model.undo_stack.undo()
    assert signal.args == [0]  # geri alınan satır seçilsin
    model.undo_stack.undo()
    assert model.rowCount() == 5 and _state(model) == first
    model.undo_stack.undo()
    assert _state(model) == original and not model.undo_stack.canUndo()

    model.undo_stack.redo()
    assert _state(model) == first
    model.setData(model.index(2, COL_TEXT), "Another branch")
    assert not model.undo_stack.canRedo()


def test_snapshots_are_independent_of_later_edits(sample_project):
    state = ProjectState.capture(sample_project)
    sample_project.cues[0].text = "changed"
    sample_project.cues[0].words.append(Word(0, 1, " x"))
    sample_project.suspects.append((1.0, 2.0))
    restored = Project(media_path=sample_project.media_path, language="en")
    state.apply_to(restored)
    assert restored.cues[0].text == "Hello everyone and welcome" and restored.cues[0].words == []
    assert restored.suspects == []
    restored.cues[1].text = "edited after restore"
    state.apply_to(restored)
    assert restored.cues[1].text == "to our little channel."


def test_new_project_clears_history(model, sample_project):
    model.setData(model.index(0, COL_TEXT), "Edited")
    assert model.undo_stack.canUndo()
    model.set_project(sample_project)
    assert not model.undo_stack.canUndo()


def test_main_window_undo_tracks_saved_state(qtbot, sample_project, fake_translator, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    translate_project(sample_project, "tr", fake_translator)
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    assert not window.undo_action.isEnabled() and not window.redo_action.isEnabled()

    window.cue_model.setData(window.cue_model.index(1, COL_TEXT), "to our big channel.")
    assert window.dirty and window.undo_action.isEnabled()
    assert window.undo_action.text() == "Geri al: 2. satırın metni"
    assert window.undo_action.shortcut().toString() == "Ctrl+Z"

    window.undo_action.trigger()
    assert not window.dirty  # kaydedilmiş hâle dönüldü
    assert window.project.cues[1].text == "to our little channel."
    assert window.redo_action.isEnabled() and window.redo_action.text() == "Yinele: 2. satırın metni"
    window.redo_action.trigger()
    assert window.dirty and window.project.cues[1].text == "to our big channel."

    assert window.save_project()
    window.undo_action.trigger()
    assert window.dirty  # kaydedilenden farklı
    window.redo_action.trigger()
    assert not window.dirty

    # Sözlük ve konuşmacı adları da geri alınabilir.
    window.cue_model.edit_project("proje sözlüğü", lambda p: p.glossary.update({"tr": {"cats": "kediler"}}) or True)
    assert window.project.glossary == {"tr": {"cats": "kediler"}}
    window.undo()
    assert window.project.glossary == {} and not window.dirty


def test_translation_result_is_undoable(qtbot, sample_project, fake_translator, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    window.cue_model.setData(window.cue_model.index(0, COL_TEXT), "Hello all")
    assert window.save_project()

    # İşçi çeviriyi dosyaya yazar; sonuç açık projeye geri alınabilir bir adım olarak gelir.
    done = Project.load(path)
    translate_project(done, "tr", fake_translator)
    done.save(path)
    window._take_job_result(path, "çeviri")
    assert "tr" in window.project.translations and not window.dirty
    assert window.view_lang_combo.findData("tr") >= 0
    assert window.undo_action.text() == "Geri al: çeviri"

    window.undo()
    assert "tr" not in window.project.translations and window.dirty
    assert window.view_lang_combo.findData("tr") < 0
    assert window.project.cues[0].text == "Hello all"  # önceki düzenleme korunur
    window.undo()
    assert window.project.cues[0].text == "Hello everyone and welcome"
    window.redo()
    window.redo()
    assert window.project.translations["tr"].texts[0].startswith("[tr]") and not window.dirty
    window.dirty = False
