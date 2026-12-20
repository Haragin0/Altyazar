"""Sade düzenleyici: altyazı listesi, satır ayrıntıları, süzgeçler, ana düğme ve ⋯ menüsü."""

from __future__ import annotations

from PySide6.QtWidgets import QAbstractItemView

from otoaltyazi.translate.base import translate_project
from otoaltyazi.ui.cue_list import CueListView, short_time
from otoaltyazi.ui.cue_table import COL_NUM, COL_TEXT, COL_TRANS, CueTableModel


def _window(qtbot, sample_project, fake_translator, tmp_path, translate=True):
    from otoaltyazi.ui.main_window import MainWindow

    if translate:
        translate_project(sample_project, "tr", fake_translator)
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.resize(1400, 900)
    window.show()
    qtbot.waitExposed(window)
    window.load_project(path, ask=False)
    window.show_editor()
    return window


def _settle(qtbot):
    qtbot.wait(30)


def test_short_time():
    assert short_time(59.44) == "00:59.4"
    assert short_time(3723.47) == "1:02:03.5"  # saat varsa başa eklenir, onda bire yuvarlanır
    assert short_time(-1) == "00:00.0"


def test_list_rows_expand_with_detail(qtbot, sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    view = CueListView(model)
    qtbot.addWidget(view)
    view.resize(460, 700)
    from otoaltyazi.ui.line_panel import LinePanel

    panel = LinePanel()
    view.set_detail(panel)
    view.selectionModel().currentRowChanged.connect(lambda c, _p: panel.show_details(model.row_details(c.row())))
    view.show()
    qtbot.waitExposed(view)
    collapsed = view.visualRect(model.index(2, COL_NUM)).height()
    view.selectRow(2)
    _settle(qtbot)
    # yerleşim gecikmeli kurulur; yük altında birkaç olay turu sürebilir
    qtbot.waitUntil(lambda: view.visualRect(model.index(2, COL_TRANS)).height() > collapsed + 40, timeout=2000)
    assert view.expanded_row() == 2 and view.selected_rows() == [2]
    rect = view.visualRect(model.index(2, COL_TRANS))  # diğer sütunlar da satırın kartına eşlenir
    assert rect.height() > collapsed + 40
    assert panel.isVisible() and rect.contains(panel.geometry())
    view.grab()  # çizim hata vermemeli

    # Klavyeyle düzenleme çeviriyi, çeviri yoksa orijinali açar
    assert view._edit_column(model.index(2, COL_NUM), None) == COL_TRANS
    view.edit(model.index(2, COL_TRANS))
    assert view.state() == QAbstractItemView.State.EditingState
    editor = view.indexWidget(model.index(2, COL_TRANS)) or view.focusWidget()
    assert editor is not None and editor.isVisible() and rect.contains(editor.geometry().center())


def test_list_filters(qtbot, sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    sample_project.translations["tr"].texts[3] = ""
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    view = CueListView(model)
    qtbot.addWidget(view)
    visible = lambda: [r for r in range(model.rowCount()) if not view.isRowHidden(r)]  # noqa: E731
    view.set_filter("untranslated")
    assert visible() == [3]
    view.set_filter("all", "CATS")
    assert visible() == [2]
    view.set_filter("check")
    assert visible() == model.problem_rows()
    view.set_filter("all")
    assert visible() == list(range(5))


def test_editor_header_primary_step_and_menu(qtbot, monkeypatch, sample_project, fake_translator, tmp_path):
    window = _window(qtbot, sample_project, fake_translator, tmp_path)
    assert not window.menuBar().isVisible() and window.more_btn.menu() is window.more_menu
    titles = [a.text() for a in window.more_menu.actions() if a.menu()]
    assert "&Dosya" in titles and "Dü&zen" in titles
    assert window.save_action in window.actions()  # menü çubuğu gizliyken de Ctrl+S çalışır

    window.settings.target_langs = ["tr"]
    window._update_primary()
    assert window._primary == "export" and window.primary_btn.text() == "Dışa aktar"
    window.cue_model.setData(window.cue_model.index(1, COL_TEXT), "to our big channel.")
    assert window._primary == "translate"  # orijinal değişti: çeviri eskidi
    calls = []
    monkeypatch.setattr(window, "start_translate", lambda: calls.append("çevir"))
    window.primary_btn.click()
    assert calls == ["çevir"]
    window.url_edit.setText("https://www.youtube.com/watch?v=abc")
    assert window._primary == "download" and "İndir" in window.primary_btn.text()
    window.cue_model.undo_stack.setClean()
    window.dirty = False


def test_status_pill_and_chips(qtbot, sample_project, fake_translator, tmp_path):
    sample_project.cues[2].text = "Today we talk about cats and dogs and birds and fish and many other animals all day."
    window = _window(qtbot, sample_project, fake_translator, tmp_path)
    problems = window.cue_model.problem_rows()
    assert problems and window.table_info.isVisible()
    assert f"{len(problems)} satır kontrol bekliyor" in window.table_info.text()
    assert window.filter_buttons["check"].text() == f"Kontrol {len(problems)}"
    window.table_info.click()
    assert window.table.currentIndex().row() == problems[0]
    window.filter_buttons["check"].click()
    assert [r for r in range(5) if not window.table.isRowHidden(r)] == problems
    window.list_search.setText("dogs")
    assert [r for r in range(5) if not window.table.isRowHidden(r)] == [2]
