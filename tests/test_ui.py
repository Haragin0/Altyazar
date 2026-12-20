from __future__ import annotations

import json
import sys

import pytest
from PySide6.QtCore import Qt

from otoaltyazi.translate.base import translate_project
from otoaltyazi.ui.cue_table import COL_END, COL_START, COL_TEXT, COL_TRANS, CueTableModel, format_time, parse_time


def test_time_format_roundtrip():
    assert format_time(83.5) == "01:23.500"
    assert format_time(3723.25) == "1:02:03.250"
    assert parse_time("01:23.500") == pytest.approx(83.5)
    assert parse_time("1:02:03,25") == pytest.approx(3723.25)
    assert parse_time("12.5") == pytest.approx(12.5)
    assert parse_time("abc") is None


def test_cue_model_editing(qtbot, sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    assert model.rowCount() == 5
    assert "Türkçe" in model.headerData(COL_TRANS, Qt.Orientation.Horizontal)

    with qtbot.waitSignal(model.edited):
        assert model.setData(model.index(2, COL_TEXT), "Today we talk  about dogs.")
    assert sample_project.cues[2].text == "Today we talk about dogs."
    assert sample_project.stale_indices("tr") == [2]
    assert model.data(model.index(2, COL_TRANS), Qt.ItemDataRole.ForegroundRole) is not None

    assert model.setData(model.index(2, COL_TRANS), "Bugün köpeklerden bahsediyoruz.")
    assert sample_project.stale_indices("tr") == []

    assert not model.setData(model.index(0, COL_END), "00:00.000")  # bitiş başlangıçtan önce olamaz
    assert model.setData(model.index(0, COL_START), "00:00.250")
    assert sample_project.cues[0].start == pytest.approx(0.25)

    model.merge_with_next(0)
    assert model.rowCount() == 4
    model.delete_rows([3])
    assert model.rowCount() == 3


def test_low_confidence_words_and_problem_navigation(qtbot, sample_project):
    from otoaltyazi.models import Word
    from otoaltyazi.ui.cue_list import CueListView
    from otoaltyazi.ui.cue_table import LOW_RANGES_ROLE

    cue = sample_project.cues[2]
    cue.text = "Today we talk about Çin'in R&D."
    cue.words = [Word(4.5, 4.8, " Today", 0.97), Word(4.8, 5.0, " we", 0.95), Word(5.0, 5.3, " talk", 0.91),
                 Word(5.3, 5.6, " about", 0.93), Word(5.6, 5.7, " Çin", 0.95), Word(5.7, 5.8, "'in", 0.6),
                 Word(5.8, 6.0, " R&D.", 0.42)]
    model = CueTableModel()
    model.set_project(sample_project)
    ranges = model.data(model.index(2, COL_TEXT), LOW_RANGES_ROLE)
    # Ek parçası ("'in") emin değilse kelimenin tamamı ("Çin'in") işaretlenir.
    assert [cue.text[s:s + n] for s, n in ranges] == ["Çin'in", "R&D."]
    assert model.data(model.index(1, COL_TEXT), LOW_RANGES_ROLE) is None  # kelime zamanı yok
    assert "Çin'in, R&D." in model.data(model.index(2, COL_TEXT), Qt.ItemDataRole.ToolTipRole)
    assert model.problem_rows() == [2]

    view = CueListView(model)
    qtbot.addWidget(view)
    view.resize(900, 400)
    view.show()
    qtbot.waitExposed(view)
    view.grab()  # vurgulu hücreyi çizen temsilci hata vermemeli
    assert view.goto_problem() and view.selected_rows() == [2]
    assert view.goto_problem() and view.selected_rows() == [2]  # sona gelince başa döner
    assert view.goto_problem(forward=False) and view.selected_rows() == [2]

    # Metin elle düzeltilince kelime olasılıkları geçersizleşir, satır artık kontrol beklemez.
    assert model.setData(model.index(2, COL_TEXT), "Today we talk about AI.")
    assert model.data(model.index(2, COL_TEXT), LOW_RANGES_ROLE) is None
    assert model.problem_rows() == [] and not view.goto_problem()


def test_glossary_misses_flagged_and_dialog(qtbot, sample_project, fake_translator):
    from otoaltyazi.ui.glossary_dialog import GlossaryDialog

    translate_project(sample_project, "tr", fake_translator)  # "[tr] TODAY WE TALK ABOUT CATS."
    sample_project.glossary = {"tr": {"cats": "kediler"}}
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    assert "“cats” için “kediler” kullanılmamış" in model.data(model.index(2, COL_TRANS), Qt.ItemDataRole.ToolTipRole)
    assert model.data(model.index(2, COL_TRANS), Qt.ItemDataRole.BackgroundRole) is not None
    assert 2 in model.problem_rows()
    assert model.setData(model.index(2, COL_TRANS), "Bugün kedilerden bahsediyoruz.")  # ekli hali de sayılır
    assert 2 not in model.problem_rows()

    source = sample_project.cues[2].text
    assert model.setData(model.index(2, COL_TRANS), source)  # çevrilmeden bırakılmış satır
    assert "Çevrilmemiş" in model.data(model.index(2, COL_TRANS), Qt.ItemDataRole.ToolTipRole)
    assert 2 in model.problem_rows()

    dialog = GlossaryDialog(sample_project.glossary, ["tr", "de"], "en", "tr")
    qtbot.addWidget(dialog)
    assert dialog.table.rowCount() == 1
    dialog._add_row("dogs", "köpekler")
    dialog.lang_combo.setCurrentIndex(1)  # Almanca
    assert dialog.table.rowCount() == 0
    dialog._add_row("cats", "")  # karşılığı boş: kaydedilmez
    dialog._add_row("YouTube", "x")
    dialog.table.selectRow(1)
    dialog._keep_selected()  # "çevrilmesin": karşılığı terimin kendisi
    assert dialog.glossary() == {"tr": {"cats": "kediler", "dogs": "köpekler"}, "de": {"YouTube": "YouTube"}}


def test_main_window_loads_project(qtbot, sample_project, fake_translator, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    translate_project(sample_project, "tr", fake_translator)
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)

    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    assert window.cue_model.rowCount() == 5
    assert window.cue_model.lang == "tr"
    assert window.translate_action.isEnabled() and window.export_action.isEnabled()
    assert window.view_lang_combo.currentData() == "tr"

    window.cue_model.setData(window.cue_model.index(1, COL_TEXT), "to our big channel.")
    assert window.dirty
    assert window.save_project()
    assert not window.dirty
    assert json.loads(path.read_text(encoding="utf-8"))["cues"][1]["text"] == "to our big channel."

    # Panel seçimleri ayar dosyasına yazılır (işçi süreci oradan okur).
    window.out_checks["vtt"].setChecked(True)
    window._sync_settings()
    from otoaltyazi import config

    assert "vtt" in config.load_settings().outputs


def test_worker_runs_cli(qtbot):
    from otoaltyazi.ui.worker import Worker

    worker = Worker()
    with qtbot.waitSignal(worker.finished, timeout=60_000) as blocker:
        worker.start_cli(["doctor", "--quick"])
    ok, result, error = blocker.args
    assert ok, error
    names = [c["name"] for c in result["checks"]]
    assert len(names) >= 5


def test_worker_reports_errors(qtbot, tmp_path):
    from otoaltyazi.ui.worker import Worker

    worker = Worker()
    with qtbot.waitSignal(worker.finished, timeout=60_000) as blocker:
        worker.start_cli(["translate", "--project", str(tmp_path / "yok.altyazi.json")])
    ok, _result, error = blocker.args
    assert not ok
    assert error


@pytest.mark.skipif(sys.platform != "win32", reason="taskkill yalnızca Windows'ta")
def test_worker_cancel(qtbot):
    from otoaltyazi.ui.worker import Worker

    worker = Worker()
    with qtbot.waitSignal(worker.finished, timeout=30_000) as blocker:
        worker.start_script(["-c", "import time; print('basladi', flush=True); time.sleep(60)"])
        qtbot.wait(1500)
        worker.cancel()
    ok, _result, error = blocker.args
    assert not ok
    assert worker.cancelled
    assert "İptal" in error


def test_low_confidence_groups_japanese_phrases():
    from otoaltyazi.models import Cue, Word
    from otoaltyazi.ui.cue_table import low_confidence_ranges, low_confidence_words

    text = "今日は天気がいいですね"
    probs = [0.99] * len(text)
    probs[0] = 0.6  # "今日は" ifadesinde tek düşük karakter: ifade ortalaması yüksek (0,86)
    cue = Cue(0.0, 2.0, text, [Word(i * 0.1, i * 0.1 + 0.1, ch, p) for i, (ch, p) in enumerate(zip(text, probs))])
    assert low_confidence_words(cue, True) == ["今"]  # dil verilmezse eski davranış (parça parça)
    assert low_confidence_words(cue, True, "ja") == []
    for i in range(3, 6):
        cue.words[i].prob = 0.3  # "天気が" ifadesinin tamamı düşük
    assert low_confidence_words(cue, True, "ja") == ["天気が"]
    assert low_confidence_ranges(cue, True, "ja") == [(3, 3)]


def test_wizard_language_model_option(qtbot):
    from otoaltyazi import config
    from otoaltyazi.ui.setup_wizard import SetupWizard

    wizard = SetupWizard(config.Settings(), run_checks=False)
    qtbot.addWidget(wizard)
    assert not wizard.result_settings().language_models
    page = wizard.transcribe
    assert set(page.lang_checks) == {"tr"}
    page.source_combo.setCurrentIndex(page.source_combo.findData("ja"))  # dile özel modeli olmayan dil
    assert not page.lang_checks["tr"].isChecked() and not page.lang_hint.text()
    page.lang_checks["tr"].setChecked(True)
    assert wizard.result_settings().language_models == {"tr": config.TURKISH_WHISPER}
    page.lang_checks["tr"].setChecked(False)
    assert wizard.result_settings().language_models == {}
