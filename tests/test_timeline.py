from __future__ import annotations

import wave

import numpy as np
import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from otoaltyazi import media
from otoaltyazi.ui.cue_table import CueTableModel
from otoaltyazi.ui.timeline import Timeline, TimelinePanel


@pytest.fixture
def timeline(qtbot, sample_project):
    widget = Timeline()
    qtbot.addWidget(widget)
    widget.resize(1000, 120)
    widget.scale = 100.0  # 1 sn = 100 piksel
    widget.set_project(sample_project)
    return widget


def _drag(widget, x0: float, x1: float, y: int = 70) -> None:
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x0), y))
    QTest.mouseMove(widget, QPoint(int((x0 + x1) / 2), y))
    QTest.mouseMove(widget, QPoint(int(x1), y))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x1), y))


def test_drag_edges_respect_neighbours(timeline, qtbot):
    changes = []
    timeline.timing_changed.connect(lambda r, s, e: changes.append((r, s, e)))
    # 3. satırın (4,5–6,0) bitişini 1 sn sağa: komşu 9,0'da başladığı için serbest
    _drag(timeline, timeline.x_of(6.0), timeline.x_of(7.0))
    assert changes[-1] == (2, 4.5, pytest.approx(7.0, abs=0.02))
    # 2. satırın bitişini 1 sn sağa: sonraki satır 4,5'te başlıyor, orada durur
    _drag(timeline, timeline.x_of(4.0), timeline.x_of(5.0))
    assert changes[-1][0] == 1 and changes[-1][2] == pytest.approx(4.5)
    # başlangıcı bitişin ötesine çekmek: en az 0,2 sn kalır
    _drag(timeline, timeline.x_of(9.0), timeline.x_of(12.0))
    assert changes[-1][0] == 3 and changes[-1][1] == pytest.approx(11.0 - 0.2)


def test_drag_body_moves_cue_within_gap(timeline):
    changes = []
    timeline.timing_changed.connect(lambda r, s, e: changes.append((r, s, e)))
    _drag(timeline, timeline.x_of(5.2), timeline.x_of(9.2))  # 3. satır 4 sn sağa; 9,0'da duvar
    row, start, end = changes[-1]
    assert row == 2 and end == pytest.approx(9.0) and end - start == pytest.approx(1.5)


def test_click_seeks_and_selects(timeline):
    seeks, selected = [], []
    timeline.seek_requested.connect(seeks.append)
    timeline.cue_selected.connect(selected.append)
    QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(timeline.x_of(7.5)), 70))  # boşluk
    assert seeks[-1] == pytest.approx(7.5, abs=0.02)
    QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(timeline.x_of(10.0)), 70))  # 4. satırın gövdesi
    assert selected == [3] and seeks[-1] == pytest.approx(9.0)


def test_zoom_scroll_follow_and_paint(qtbot, timeline):
    timeline.set_peaks(np.abs(np.sin(np.arange(1300) / 20)).astype(np.float32))
    timeline.set_marked_rows([1])
    timeline.set_current_row(2)
    assert not timeline.grab().isNull()
    timeline.zoom(2.0, 0)
    assert timeline.scale == pytest.approx(200.0)
    timeline.set_position(12.0, follow=True)
    assert timeline.start <= 12.0 <= timeline.start + timeline.visible_seconds()
    panel = TimelinePanel()
    qtbot.addWidget(panel)
    panel.resize(600, 160)
    panel.timeline.set_peaks(np.zeros(500, np.float32))
    panel.fit_all()
    assert panel.timeline.visible_seconds() >= 5.0


def test_model_set_times(sample_project):
    model = CueTableModel()
    model.set_project(sample_project)
    edited = []
    model.edited.connect(lambda: edited.append(1))
    assert model.set_times(0, 0.5, 1.9)
    assert (sample_project.cues[0].start, sample_project.cues[0].end) == (0.5, 1.9) and edited
    assert not model.set_times(0, 0.5, 1.9) and not model.set_times(0, 2.0, 1.0)


def test_waveform_peaks(tmp_path):
    try:
        paths = media.find_ffmpeg("")
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")
    rate = 16000
    t = np.arange(rate) / rate
    audio = np.concatenate([np.zeros(rate), 0.5 * np.sin(2 * np.pi * 440 * t)])
    path = tmp_path / "ses dosyası.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((audio * 32767).astype(np.int16).tobytes())
    peaks = media.waveform_peaks(path, paths)
    assert abs(len(peaks) - 2 * media.PEAK_RATE) <= 2
    assert peaks[:90].max() < 0.01
    assert peaks[110:].min() == pytest.approx(0.5, abs=0.05)
    assert media.waveform_peaks(path, paths, should_stop=lambda: True) is None


def test_lanes_for_original_and_translations(timeline, sample_project, fake_translator):
    from otoaltyazi.translate.base import translate_project

    timeline.resize(1000, 200)
    wave, lanes = timeline.lane_rects()
    assert [lang for lang, _ in lanes] == [""]  # yalnızca orijinal izi
    for lang in ("de", "tr"):
        translate_project(sample_project, lang, fake_translator)
    timeline.set_language("tr")
    wave, lanes = timeline.lane_rects()
    assert [lang for lang, _ in lanes] == ["", "tr", "de"]  # tabloda görünen dil orijinalin hemen altında
    assert wave.top() >= 18 and all(rect.top() > wave.bottom() for _, rect in lanes)
    assert lanes[-1][1].bottom() <= timeline.height()
    timeline.resize(1000, 130)  # sığmazsa izler incelir, dalga formu kaybolmaz
    wave, lanes = timeline.lane_rects()
    assert wave.height() >= 28 and lanes[-1][1].bottom() <= timeline.height()
    timeline.set_current_row(1)
    assert not timeline.grab().isNull()
    # Bloklar zamanlamada her izde aynı: alt izdeki bloğa tıklamak da satırı seçer
    picked = []
    timeline.cue_selected.connect(picked.append)
    y = int(lanes[2][1].center().y())
    QTest.mouseClick(timeline, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                     QPoint(int(timeline.x_of(5.0)), y))
    assert picked and picked[-1] == 2


def test_fit_shows_long_videos_whole(qtbot, sample_project):
    panel = TimelinePanel()
    qtbot.addWidget(panel)
    panel.resize(1000, 220)
    panel.timeline.set_project(sample_project)
    for duration in (7200.0, 30.0):
        panel.timeline.set_duration(duration)
        panel.fit_all()
        assert panel.timeline.visible_seconds() == pytest.approx(duration, rel=0.01)
        panel.timeline.zoom(0.5)  # videonun tamamından uzağa gidilmez (kısa videoda en az 5 piksel/sn)
        assert panel.timeline.visible_seconds() == pytest.approx(max(duration, panel.timeline.width() / 5), rel=0.01)
    panel.timeline.set_duration(7200.0)
    panel.fit_all()
    panel.timeline.set_marked_rows([1])
    panel.grab()  # bir pikselden dar satırlar da çizilir


def test_broken_waveform_cache_is_rebuilt(tmp_path, monkeypatch):
    from otoaltyazi.ui.timeline import PeaksLoader, _peaks_cache

    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    cache = _peaks_cache(video)
    cache.write_bytes(b"yarim kalmis")
    peaks = np.array([0.1, 0.5], dtype=np.float32)
    monkeypatch.setattr(media, "find_ffmpeg", lambda *a: None)
    monkeypatch.setattr(media, "waveform_peaks", lambda *a, **k: peaks)
    for _ in range(2):  # ikincisi onarılmış önbellekten
        loader, got = PeaksLoader(str(video)), []
        loader.loaded.connect(lambda _path, data: got.append(data))
        loader.failed.connect(lambda _path, why: got.append(why))
        loader.run()
        assert np.array_equal(got[0], peaks)
        monkeypatch.setattr(media, "waveform_peaks", lambda *a, **k: None)
    assert [p.name for p in cache.parent.iterdir()] == [cache.name]


def test_waveform_is_shown_even_if_the_cache_cannot_be_written(tmp_path, monkeypatch):
    from otoaltyazi.ui.timeline import PeaksLoader

    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    peaks = np.array([0.1, 0.5], dtype=np.float32)
    monkeypatch.setattr(media, "find_ffmpeg", lambda *a: None)
    monkeypatch.setattr(media, "waveform_peaks", lambda *a, **k: peaks)

    def full_disk(*_args):
        raise OSError("disk dolu")

    monkeypatch.setattr(np, "save", full_disk)
    loader, got = PeaksLoader(str(video)), []
    loader.loaded.connect(lambda _path, data: got.append(data))
    loader.failed.connect(lambda _path, why: got.append(why))
    loader.run()
    assert len(got) == 1 and np.array_equal(got[0], peaks)
