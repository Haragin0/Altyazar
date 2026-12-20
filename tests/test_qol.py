"""Elle satır ekleme, toplu kaydırma, taşınan video, oynatıcı araçları ve son klasörler."""

import shutil
import subprocess

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QFileDialog, QMessageBox, QPlainTextEdit

from otoaltyazi import media
from otoaltyazi.models import Cue, Project, TranslationTrack, Word
from otoaltyazi.ui import ui_state


def make_project(video="v.mp4") -> Project:
    return Project(media_path=str(video), language="en", duration=20.0,
                   cues=[Cue(2.0, 4.0, "one", [Word(2.0, 4.0, " one")]), Cue(4.2, 6.0, "two"), Cue(10.0, 12.0, "three")],
                   translations={"tr": TranslationTrack("x", ["bir", "iki", "üç"], ["one", "two", "three"])})


@pytest.fixture
def window(qtbot, tmp_path, monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_confirm_discard", lambda self: True)
    w = MainWindow()
    w.player.audio.setVolume(0)
    qtbot.addWidget(w)
    w.show()
    yield w
    w.player.player.stop()


def _open(window, tmp_path, project=None):
    path = tmp_path / "v.altyazi.json"
    (project or make_project(tmp_path / "yok" / "v.mp4")).save(path)
    window.load_project(path, ask=False)
    return path


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    try:
        ffmpeg = media.find_ffmpeg("").ffmpeg
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")
    out = tmp_path_factory.mktemp("klip") / "v.mp4"
    subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=6", "-f",
                    "lavfi", "-i", "sine=duration=6", "-pix_fmt", "yuv420p", str(out)], check=True, capture_output=True)
    return out


# --- Satır ekleme ---


@pytest.mark.parametrize("at, end, expected", [
    (7.0, None, (7.0, 9.0)),  # boşluğun ortası
    (3.0, None, None),  # satırın içi; ardındaki 4,0–4,2 boşluğu dar
    (5.0, None, (6.0, 8.0)),  # satırın içi; ardında yer var
    (9.0, None, (9.0, 10.0)),  # sonrakine dayanır
    (9.9, None, (8.0, 10.0)),  # boşluğun sonu: öne doğru yer açar
    (7.0, 9.5, (7.0, 9.5)),  # seçilen aralık
    (7.0, 11.0, (7.0, 10.0)),
    (0.0, None, (0.0, 2.0)),
    (20.0, None, (18.0, 20.0)),  # videonun sonu
])
def test_free_span_fits_between_neighbours(at, end, expected):
    assert make_project().free_span(at, end) == expected


def test_free_span_without_duration_or_rows():
    assert Project().free_span(5.0) == (5.0, 7.0)


def test_inserted_row_opens_for_typing_and_can_be_undone(window, tmp_path, qtbot):
    _open(window, tmp_path)
    window.list_search.setText("three")  # süzgeç yeni satırı gizlemesin
    window.insert_row(7.0)
    cues = window.project.cues
    assert [c.start for c in cues] == [2.0, 4.2, 7.0, 10.0] and cues[2].text == ""
    assert window.project.translations["tr"].texts == ["bir", "iki", "", "üç"]
    assert window.table.currentIndex().row() == 2 and not window.table.isRowHidden(2)
    qtbot.waitUntil(lambda: bool(window.table.viewport().findChildren(QPlainTextEdit)), timeout=3000)
    window.undo()
    assert len(window.project.cues) == 3


def test_insert_is_refused_without_room_or_while_locked(window, tmp_path):
    _open(window, tmp_path)
    window.insert_row(3.0)
    assert "yer yok" in window.statusBar().currentMessage()
    window._set_locked(True)
    window.insert_row(7.0)
    assert len(window.project.cues) == 3
    window._set_locked(False)


# --- Kaydırma ---


def test_shift_moves_words_and_stops_at_neighbours():
    project = make_project()
    assert project.shift_cues(1.5) == 1.5
    assert (project.cues[0].start, project.cues[0].words[0].start, project.cues[2].end) == (3.5, 3.5, 13.5)
    assert project.shift_cues(-99) == pytest.approx(-5.2)  # ilk satır 3,5–5,5: başı kırpılır, 0,3 sn'si kalır
    assert (project.cues[0].start, project.cues[0].words[0].start) == (0, 0)
    assert project.cues[0].end == pytest.approx(0.3) and project.cues[1].start == pytest.approx(0.5)
    project = make_project()
    assert project.shift_cues(-9, first=2) == pytest.approx(-4.0)  # önceki satıra dayanır
    assert [c.start for c in project.cues] == [2.0, 4.2, 6.0]


def test_shift_is_one_undo_step(window, tmp_path, monkeypatch):
    from otoaltyazi.ui import shift_dialog

    _open(window, tmp_path)
    window.table.selectRow(1)
    window.timeline.set_position(5.2)

    class Accept(shift_dialog.ShiftDialog):
        def exec(self):
            assert not self.ok_btn.isEnabled()
            self.after_radio.setChecked(True)
            self.sync_btn.click()
            assert self.delta() == 1.0
            return self.DialogCode.Accepted

    monkeypatch.setattr(shift_dialog, "ShiftDialog", Accept)
    window.shift_subtitles()
    assert [c.start for c in window.project.cues] == [2.0, 5.2, 11.0]
    assert "1,00 sn geciktirildi" in window.statusBar().currentMessage()
    window.undo()
    assert [c.start for c in window.project.cues] == [2.0, 4.2, 10.0] and not window.dirty


# --- Taşınan video ---


def test_video_moved_with_its_project_is_found(window, tmp_path, clip):
    shutil.copy(clip, tmp_path / "v.mp4")
    _open(window, tmp_path)
    assert window.media_path == str(tmp_path / "v.mp4") == window.project.media_path
    assert window.dirty and not window.player.locate_btn.isVisible()
    window.cue_model.delete_rows([0])
    window.undo()
    assert window.dirty  # yeni yer kaydedilene kadar değişmiş sayılır


def test_missing_video_can_be_pointed_to(window, tmp_path, clip, monkeypatch):
    path = _open(window, tmp_path)
    assert window.player.locate_btn.isVisible() and not window.dirty
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (str(clip), "")))
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.No))
    window.player.locate_btn.click()
    assert "14 sn kısa" in asked[0] and not window.dirty  # başka video olabilir: vazgeçildi
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))
    window.player.locate_btn.click()
    assert window.media_path == str(clip) and window.dirty and not window.player.locate_btn.isVisible()
    assert window.save_project() and Project.load(path).media_path == str(clip)
    assert ui_state.start_dir("video") == str(clip.parent)


def test_unsaved_flag_survives_opening_over_edited_project(window, tmp_path):
    path = _open(window, tmp_path)
    window.cue_model.delete_rows([0])  # geçmiş "kaydedilmemiş" durumda
    window._set_project(Project.load(path), path, dirty=True)  # ör. kurtarma kopyası
    assert window.dirty


# --- Oynatıcı ---


def test_loop_repeats_the_selected_row(window, tmp_path, clip, qtbot):
    project = make_project(clip)
    project.cues = [Cue(1.0, 1.6, "a"), Cue(3.0, 3.6, "b")]
    project.translations = {}
    _open(window, tmp_path, project)
    player = window.player
    qtbot.waitUntil(lambda: player.player.duration() > 0, timeout=10000)
    window.table.selectRow(1)
    player.loop_btn.click()
    seen = []
    player.position_changed.connect(seen.append)
    player.toggle()
    qtbot.waitUntil(lambda: sum(b < a - 0.3 for a, b in zip(seen, seen[1:])) >= 2, timeout=15000)
    player.toggle()
    played = seen[1:]
    assert min(played) >= 2.9 and max(played) < 3.75 and window.table.currentIndex().row() == 1


def test_speed_and_volume(qtbot):
    from otoaltyazi.ui.player import Player

    player = Player()
    qtbot.addWidget(player)
    player._speeds.actions()[0].trigger()
    assert player.player.playbackRate() == 0.5 and player.speed_btn.text() == "0,5×"
    player.volume_slider.setValue(40)
    assert 0 < player.audio.volume() < 0.4
    player.mute_action.trigger()
    assert player.audio.isMuted()
    player._save_volume()
    again = Player()
    qtbot.addWidget(again)
    assert again.volume_slider.value() == 40 and again.audio.isMuted()
    again.volume_slider.setValue(60)  # çubuğu oynatmak sesi açar
    assert not again.audio.isMuted()


# --- Son klasörler ---


def test_last_folder_is_remembered_per_kind(tmp_path):
    first = ui_state.start_dir("video")
    folder = tmp_path / "klasör"
    folder.mkdir()
    (folder / "a.mp4").write_bytes(b"")
    ui_state.remember_dir("video", folder / "a.mp4")
    assert ui_state.start_dir("video") == str(folder) and ui_state.start_dir("proje") == first
    shutil.rmtree(folder)
    assert ui_state.start_dir("video") == first  # silinmiş klasörde ısrar etmez
    ui_state._path().write_text("bozuk", encoding="utf-8")
    assert ui_state.start_dir("video") == first
