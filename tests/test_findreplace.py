"""Düzenleyicide bul / değiştir."""

from __future__ import annotations

import pytest

from otoaltyazi.findreplace import Match, PatternError, Query, find_all, next_index, replace_all, replace_one
from otoaltyazi.models import Cue, Project, Word


def pat(text, **kw):
    return Query(text, **kw).pattern()


def test_turkish_case_insensitive():
    p = pat("istanbul")
    assert p.search("İSTANBUL'a gittik") and p.search("Istanbul")
    assert pat("ılık").search("ILIK su")
    assert pat("Ali", case_sensitive=True).search("ali") is None


def test_whole_word_uses_unicode_letters():
    p = pat("şu", whole_word=True)
    assert [m.span() for m in p.finditer("şu şurada şu.")] == [(0, 2), (10, 12)]
    assert pat("çay", whole_word=True).search("çaycı") is None


def test_regex_and_errors():
    assert pat(r"\d+ ?TL", regex=True).search("Fiyat 25 TL")
    assert pat("a.c").search("abc") is None  # düz aramada nokta harfiyen
    with pytest.raises(PatternError, match="Geçersiz"):
        pat("(", regex=True)
    with pytest.raises(PatternError, match="boş"):
        pat("a*", regex=True)
    assert Query("").pattern() is None


def test_replace_all_and_groups():
    assert replace_all("Harry ve harry", pat("harry"), "Hari") == ("Hari ve Hari", 2)
    assert replace_all("10 TL, 5 TL", pat(r"(\d+) TL", regex=True), r"\1 lira", regex=True) == ("10 lira, 5 lira", 2)
    assert replace_all("a \\1 b", pat("a"), r"\1") == ("\\1 \\1 b", 1)  # düz modda ters bölü harfiyen
    assert replace_all("bir  kötü  söz", pat("kötü"), "") == ("bir söz", 1)  # boşluk sadeleşir
    with pytest.raises(PatternError):
        replace_all("abc", pat("b", regex=True), r"\2", regex=True)


def test_replace_one_checks_position():
    p = pat("ev")
    assert replace_one("ev ve ev", p, 6, "oda") == "ev ve oda"
    assert replace_one("ev ve ev", p, 3, "oda") is None  # orada eşleşme yok (metin değişmiş)
    assert replace_one("kev ev", pat("ev", whole_word=True), 1, "x") is None  # kelime sınırı korunur


def test_find_all_and_navigation():
    cells = [(0, 3, "ev ev"), (0, 4, "house"), (2, 3, "ev"), (2, 4, "ev")]
    matches = find_all(cells, pat("ev"))
    assert matches == [Match(0, 3, 0, 2), Match(0, 3, 3, 5), Match(2, 3, 0, 2), Match(2, 4, 0, 2)]
    assert next_index(matches, 1, -1, -1) == 2  # 1. satırdan sonra ilk
    assert next_index(matches, 2, 4, 0) == 0  # sondan başa döner
    assert next_index(matches, 0, 3, 0, forward=False) == 3  # baştan sona döner
    assert next_index([], 0, 0, 0) == -1


# --- Tablo modeli ve çubuk ---

def project() -> Project:
    p = Project(media_path="video.mp4", language="en", cues=[
        Cue(0.0, 1.0, "Harry went home.", [Word(0.0, 0.4, " Harry"), Word(0.4, 0.7, " went"), Word(0.7, 1.0, " home.")]),
        Cue(1.0, 2.0, "Hello Harry."),
        Cue(2.0, 3.0, "Nothing here."),
    ])
    track = p.ensure_track("tr")
    track.texts[:] = ["Harry eve gitti.", "Merhaba Harry.", "Burada bir şey yok."]
    track.sources[:] = [c.text for c in p.cues]
    return p


@pytest.fixture
def bar(qtbot):
    from otoaltyazi.ui.cue_list import CueListView
    from otoaltyazi.ui.cue_table import CueTableModel
    from otoaltyazi.ui.find_bar import FindBar

    model = CueTableModel()
    model.set_project(project())
    model.set_language("tr")
    table = CueListView(model)
    bar = FindBar(table)
    qtbot.addWidget(table)
    qtbot.addWidget(bar)
    bar.show()
    return bar


def test_bar_finds_highlights_and_navigates(bar):
    from otoaltyazi.ui.cue_table import COL_TEXT, COL_TRANS, FIND_RANGES_ROLE

    seeks = []
    bar.seek_requested.connect(seeks.append)
    bar.find_edit.setText("harry")
    assert len(bar.matches) == 4 and bar.count_label.text() == "1/4 eşleşme"
    model = bar.model
    assert model.index(0, COL_TEXT).data(FIND_RANGES_ROLE) == [(0, 5, True)]
    assert model.index(1, COL_TRANS).data(FIND_RANGES_ROLE) == [(8, 5, False)]
    bar.step(True)
    bar.step(True)
    assert bar.count_label.text() == "3/4 eşleşme" and bar.table.currentIndex().row() == 1 and seeks[-1] == 1.0
    bar.scope_combo.setCurrentIndex(2)  # yalnızca çeviri
    assert len(bar.matches) == 2 and model.index(0, COL_TEXT).data(FIND_RANGES_ROLE) is None
    bar.find_edit.setText("(")
    bar.regex_check.setChecked(True)
    assert bar.count_label.text() == "Geçersiz ifade" and not bar.matches
    bar.close_bar()
    assert model.find_pattern is None and model.index(1, COL_TRANS).data(FIND_RANGES_ROLE) is None


def test_replace_all_is_one_undo_step(bar):
    model = bar.model
    p = model.project
    bar.find_edit.setText("Harry")
    bar.replace_edit.setText("Hari")
    assert bar.replace_everything() == 4
    assert [c.text for c in p.cues[:2]] == ["Hari went home.", "Hello Hari."]
    assert p.translations["tr"].texts[:2] == ["Hari eve gitti.", "Merhaba Hari."]
    # Orijinal ve çeviri birlikte düzeltildi: çeviri güncel kalır; değişen satırın kelime zamanları gider.
    assert p.translations["tr"].sources[:2] == [c.text for c in p.cues[:2]]
    assert p.cues[0].words == [] and not bar.matches
    assert model.undo_stack.count() == 1 and "4 eşleşme" in model.undo_stack.undoText()
    model.undo_stack.undo()
    assert p.cues[0].text == "Harry went home." and p.translations["tr"].texts[1] == "Merhaba Harry."
    assert len(p.cues[0].words) == 3


def test_replace_only_original_marks_translation_stale(bar):
    p = bar.model.project
    bar.scope_combo.setCurrentIndex(1)  # yalnızca orijinal
    bar.find_edit.setText("home")
    bar.replace_edit.setText("house")
    bar.replace_everything()
    assert p.cues[0].text == "Harry went house." and p.translations["tr"].sources[0] == "Harry went home."


def test_replace_current_steps_forward(bar):
    p = bar.model.project
    bar.open_bar(replace=True)
    bar.find_edit.setText("Harry")
    bar.replace_edit.setText("Harry Potter")  # yeni metin de eşleşir: döngüye girmemeli
    bar.replace_current()
    assert p.cues[0].text == "Harry Potter went home."
    assert bar.count_label.text() == "2/4 eşleşme"  # sıradaki: çevirideki Harry
    bar.replace_current()
    assert p.translations["tr"].texts[0] == "Harry Potter eve gitti."
    assert bar.model.undo_stack.count() == 2


def test_refreshes_after_manual_edit(bar, qtbot):
    from otoaltyazi.ui.cue_table import COL_TEXT

    bar.find_edit.setText("Nothing")
    assert len(bar.matches) == 1
    bar.model.setData(bar.model.index(2, COL_TEXT), "Something here.")
    qtbot.waitUntil(lambda: not bar.matches, timeout=1000)


def test_window_menu(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    texts = [a.text() for m in window.menuBar().actions() if m.menu() for a in m.menu().actions()]
    assert {"Bul…", "Bul ve değiştir…", "Sonrakini bul", "Öncekini bul"} <= set(texts)
    window.open_find(True)  # proje yokken bir şey yapmaz
    assert window.find_bar.isHidden()


def test_replace_result_stays_until_next_search(bar, qtbot):
    bar.open_bar(replace=True)
    bar.find_edit.setText("harry")
    bar.replace_edit.setText("Hermione")
    assert bar.replace_everything() == 4
    qtbot.wait(120)  # değişen satırların gecikmeli yenilemesi sonucu silmemeli
    assert bar.count_label.text() == "4 değiştirildi" and not bar.find_edit.styleSheet()
    bar.model.undo_stack.undo()
    qtbot.waitUntil(lambda: bar.count_label.text() == "4 eşleşme")
    bar.find_edit.setText("yok böyle bir şey")
    assert bar.count_label.text() == "Bulunamadı"


def test_locked_rows_are_not_reported_as_replaced(bar):
    bar.open_bar(replace=True)
    bar.find_edit.setText("harry")
    bar.replace_edit.setText("Hermione")
    bar.model.locked = True  # iş sürüyor
    assert bar.replace_everything() == 0
    assert "değiştirildi" not in bar.count_label.text()
    current = bar.current
    bar.replace_current()
    assert bar.current == current and bar.model.project.cues[0].text == "Harry went home."


def test_opening_the_bar_does_not_widen_the_window(qtbot, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    path = tmp_path / "v.altyazi.json"
    project().save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    window.show()
    qtbot.wait(20)
    before = window.minimumSizeHint().width()
    window.open_find(True)
    window.find_bar.find_edit.setText("harry")
    qtbot.wait(20)
    assert window.minimumSizeHint().width() == before
