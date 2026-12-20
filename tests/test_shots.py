"""Sahne geçişleri: tespit, önbellek, hizalama kuralları ve uygulamaya bağlantılar."""

from __future__ import annotations

import json
import subprocess

import pytest

from otoaltyazi import cli, config, media, pipeline, shots
from otoaltyazi.models import Cue, Project, Word
from otoaltyazi.segment import SegmentRules, shot_in, shot_out, snap_to_shots

FPS = 25.0
FRAME = 1 / FPS


def cue(start: float, end: float, speech: tuple[float, float] | None = None, text: str = "Söz") -> Cue:
    """Konuşması speech aralığında olan satır (verilmezse satırın tamamı konuşma)."""
    a, b = speech or (start, end)
    return Cue(start, end, text, [Word(a, b, " " + text, 0.9)])


def snap(cues, cuts, **kw):
    return snap_to_shots(cues, cuts, SegmentRules(), FPS, **kw)


# --- Tespit -------------------------------------------------------------------------


def test_clean_drops_weak_scores_and_effect_clusters():
    detections = [(1.0, 30.0), (2.0, 8.0), (5.0, 12.0),  # zayıf olan (8) elenir
                  (9.0, 20.0), (9.1, 15.0), (9.25, 40.0), (9.4, 13.0),  # yarım saniyede 4: efekt
                  (12.0, 25.0), (12.4, 25.0)]  # iki yakın kesme kalır
    assert shots.clean(detections) == [1.0, 5.0, 12.0, 12.4]


@pytest.fixture
def ffmpeg_paths():
    try:
        return media.find_ffmpeg("")
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")


def _shots_video(paths, path, colors_and_seconds, audio_only=False):
    inputs, chains = [], []
    for k, (color, seconds) in enumerate(colors_and_seconds):
        inputs += ["-f", "lavfi", "-i", f"color=c={color}:s=320x180:d={seconds}:r={FPS:g}"]
        chains.append(f"[{k}:v]")
    filt = "".join(chains) + f"concat=n={len(colors_and_seconds)}:v=1:a=0[v]"
    cmd = [paths.ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex", filt, "-map", "[v]",
           "-pix_fmt", "yuv420p", str(path)]
    if audio_only:
        cmd = [paths.ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=d=2", str(path)]
    subprocess.run(cmd, check=True, capture_output=True)


def test_detect_finds_cuts_with_frame_accuracy_and_caches(ffmpeg_paths, tmp_path, monkeypatch):
    video = tmp_path / "kesmeli video.mp4"
    # scdet parlaklığa bakar: renklerin parlaklığı farklı olmalı (kırmızı/mavi/yeşil neredeyse aynı).
    _shots_video(ffmpeg_paths, video, [("black", 2), ("white", 1.6), ("0x808080", 2)])
    found = shots.find(video, ffmpeg_paths)
    assert found is not None and found.frame_rate == pytest.approx(FPS)
    assert found.times == pytest.approx([2.0, 3.6], abs=FRAME / 2)

    def fail(*_a, **_k):
        raise AssertionError("önbellek kullanılmadı")

    monkeypatch.setattr(shots, "detect", fail)
    again = shots.find(video, ffmpeg_paths)
    assert again.times == pytest.approx(found.times)


def test_find_skips_audio_only_and_can_stop(ffmpeg_paths, tmp_path):
    audio = tmp_path / "ses.m4a"
    _shots_video(ffmpeg_paths, audio, [], audio_only=True)
    assert shots.find(audio, ffmpeg_paths) is None
    video = tmp_path / "v.mp4"
    _shots_video(ffmpeg_paths, video, [("black", 2), ("white", 2)])
    assert shots.detect(video, ffmpeg_paths, should_stop=lambda: True) is None


# --- Hizalama kuralları ---------------------------------------------------------------


def test_start_moves_to_nearby_cut_in_either_direction():
    early = [cue(10.0, 12.0)]
    assert snap(early, [9.6]) == 1 and early[0].start == 9.6  # geçiş 0,4 sn önce: erken görünür
    late = [cue(10.0, 12.0)]
    assert snap(late, [10.2]) == 1 and late[0].start == 10.2  # 0,2 sn sonra: biraz gecikir
    far = [cue(10.0, 12.0)]
    assert snap(far, [10.45]) == 0 and far[0].start == 10.0  # gecikme sınırı 0,3 sn
    assert snap([cue(10.0, 12.0)], [9.4]) == 0  # öne alma sınırı 0,5 sn


def test_snapped_times_land_on_frames_in_every_format():
    cues = [cue(10.0, 12.0)]
    snap(cues, [9.6267])  # santisaniyeye aşağı: ASS'te de geçiş karesinden geç kalmaz
    assert cues[0].start == 9.62
    assert shot_in(9.6267) == 9.62
    assert shot_out(14.04, FPS) == pytest.approx(13.96)  # 2 kare (0,08 sn) önce


def test_end_extends_to_two_frames_before_cut_or_pulls_back_after_speech():
    ext = [cue(10.0, 12.0)]
    assert snap(ext, [12.4]) == 1 and ext[0].end == pytest.approx(12.32)
    # Konuşma 11,7'de bitmiş, ekranda kalma payı geçişi aşıyor: çıkış geçişten 2 kare önceye çekilir.
    back = [cue(10.0, 12.0, speech=(10.0, 11.7))]
    assert snap(back, [11.9]) == 1 and back[0].end == pytest.approx(11.82)


def test_speech_is_never_cut_and_short_cues_keep_minimum():
    talking = [cue(10.0, 12.0, speech=(10.0, 11.95))]
    assert snap(talking, [11.6]) == 0  # konuşma geçişten sonra da sürüyor
    short = [cue(10.0, 11.0, speech=(10.0, 10.5))]
    assert snap(short, [10.7]) == 0  # 1 sn'nin altına düşerdi
    no_room = [cue(10.0, 12.0, speech=(10.0, 10.1))]
    assert snap(no_room, [10.25]) == 0 and no_room[0].start == 10.0  # giriş konuşma bitince olmaz
    assert no_room[0].end == 12.0


def test_earlier_start_trims_previous_cue_or_gives_up():
    cues = [cue(5.0, 9.75, speech=(5.0, 9.2)), cue(10.0, 12.0)]
    assert snap(cues, [9.6]) == 2
    assert cues[1].start == 9.6 and cues[0].end == pytest.approx(9.52)  # önceki 2 kare önce biter
    assert cues[1].start - cues[0].end >= SegmentRules().min_gap - 1e-9

    busy = [cue(5.0, 9.75, speech=(5.0, 9.7)), cue(10.0, 12.0)]
    assert snap(busy, [9.6]) == 0  # önceki satırın konuşması kesilirdi
    assert busy[1].start == 10.0 and busy[0].end == 9.75


def test_end_does_not_reach_into_next_cue_and_bounds_hold():
    cues = [cue(10.0, 12.0), cue(12.2, 14.0)]
    snap(cues, [12.4])
    assert cues[0].end <= cues[1].start - SegmentRules().min_gap + 1e-9

    alone = [cue(10.0, 12.0)]
    assert snap(alone, [9.7], floor=9.9) == 0  # dışarıdaki önceki satıra çarpardı
    alone = [cue(10.0, 12.0)]
    assert snap(alone, [12.4], ceiling=12.1) == 0  # dışarıdaki sonraki satıra çarpardı


def test_cue_already_on_cut_is_left_alone():
    cues = [cue(9.6, 11.92)]
    assert snap(cues, [9.6, 12.0]) == 0


# --- Proje, iş akışı, komut satırı ---------------------------------------------------------


def test_project_keeps_shot_changes(tmp_path, sample_project):
    sample_project.shot_changes, sample_project.frame_rate = [1.5, 4.25], 23.976
    path = tmp_path / "p.altyazi.json"
    sample_project.save(path)
    loaded = Project.load(path)
    assert loaded.shot_changes == [1.5, 4.25] and loaded.frame_rate == 23.976
    assert "shot_changes" not in Project().to_dict()


def _fake_transcribe(monkeypatch, words):
    from otoaltyazi import transcribe as transcribe_module

    monkeypatch.setattr(transcribe_module, "transcribe",
                        lambda media_path, **kw: transcribe_module.TranscriptResult("en", 1.0, 8.0, words, "sahte"))


def test_transcribe_media_snaps_to_shots_found_alongside(monkeypatch, tmp_path):
    media_path = tmp_path / "video.mp4"
    media_path.write_bytes(b"")
    words = [Word(1.0, 1.4, " Hello", 0.9), Word(1.5, 2.6, " there.", 0.9)]
    _fake_transcribe(monkeypatch, words)
    calls = []

    def fake_find(path, paths, **kw):
        calls.append(path)
        return shots.ShotChanges([0.7, 5.0], 25.0)

    monkeypatch.setattr(shots, "find", fake_find)
    monkeypatch.setattr(media, "find_ffmpeg", lambda *_a: None)
    project = pipeline.transcribe_media(media_path, config.Settings())
    assert calls and project.shot_changes == [0.7, 5.0] and project.frame_rate == 25.0
    assert project.cues[0].start == 0.7  # 1,0'daki giriş 0,3 sn önceki geçişe

    off = pipeline.transcribe_media(media_path, config.Settings(snap_to_shots=False))
    assert len(calls) == 1 and off.shot_changes == [] and off.cues[0].start == 1.0


def test_transcription_survives_shot_search_failure(monkeypatch, tmp_path):
    media_path = tmp_path / "video.mp4"
    media_path.write_bytes(b"")
    _fake_transcribe(monkeypatch, [Word(1.0, 2.0, " Hello.", 0.9)])

    def broken(*_a, **_k):
        raise media.MediaError("bozuk")

    monkeypatch.setattr(shots, "find", broken)
    monkeypatch.setattr(media, "find_ffmpeg", lambda *_a: None)
    project = pipeline.transcribe_media(media_path, config.Settings())
    assert project.cues and project.shot_changes == []


def test_cli_shots_finds_snaps_and_saves(monkeypatch, tmp_path, capsys):
    project = Project(media_path=str(tmp_path / "v.mp4"), language="en",
                      cues=[cue(10.0, 12.0), cue(20.0, 22.0)])
    (tmp_path / "v.mp4").write_bytes(b"")
    path = tmp_path / "p.altyazi.json"
    project.save(path)
    monkeypatch.setattr(shots, "find", lambda *a, **k: shots.ShotChanges([9.7, 30.0], 25.0))
    monkeypatch.setattr(media, "find_ffmpeg", lambda *_a: None)

    assert cli.main(["shots", "--project", str(path), "--dry-run", "--json-progress"]) == 0
    result = [json.loads(line) for line in capsys.readouterr().out.splitlines() if '"result"' in line][-1]["data"]
    assert result["shot_changes"] == [9.7, 30.0] and result["snapped"] == 1
    assert Project.load(path).cues[0].start == 10.0  # --dry-run

    assert cli.main(["shots", "--project", str(path)]) == 0
    saved = Project.load(path)
    assert saved.cues[0].start == 9.7 and saved.shot_changes == [9.7, 30.0]


def test_retranscribed_cues_snap_without_touching_neighbors(monkeypatch, sample_project):
    sample_project.shot_changes, sample_project.frame_rate = [4.3], 25.0
    sample_project.media_path = __file__  # var olan bir dosya yeter
    new_words = [Word(4.6, 5.0, " Today", 0.9), Word(5.1, 5.9, " cats.", 0.9)]

    class FakeTranscriber:
        def transcribe_clip(self, *_a):
            return [Word(w.start - 4.3, w.end - 4.3, w.text, w.prob) for w in new_words]

    monkeypatch.setattr(pipeline, "_range_audio", lambda *a: None)
    monkeypatch.setattr(pipeline.models, "get", lambda key, factory: FakeTranscriber())
    monkeypatch.setattr("otoaltyazi.whisper_models.model_for_language", lambda *a: "tiny")
    result = pipeline.retranscribe_range(sample_project, 4.5, 6.0, config.Settings())
    # Önceki satır 4,0'da bitiyor: giriş 4,3'teki geçişe alınabilir (aralarında boşluk kalır).
    assert result["cues"][0]["start"] == 4.3


# --- Arayüz ---------------------------------------------------------------------------------


def test_timeline_drag_snaps_to_shot_change(qtbot, sample_project):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from otoaltyazi.ui.timeline import Timeline

    sample_project.shot_changes, sample_project.frame_rate = [7.03], 25.0
    widget = Timeline()
    qtbot.addWidget(widget)
    widget.resize(1000, 120)
    widget.scale = 100.0
    widget.set_project(sample_project)
    widget.grab()  # geçiş çizgileri çizilirken hata olmasın
    changes = []
    widget.timing_changed.connect(lambda r, s, e: changes.append((r, s, e)))
    x0, x1 = widget.x_of(6.0), widget.x_of(6.99)  # geçişin çıkış hedefine (6,95) 4 piksel
    QTest.mousePress(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x0), 70))
    QTest.mouseMove(widget, QPoint(int(x1), 70))
    QTest.mouseRelease(widget, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(int(x1), 70))
    assert changes[-1] == (2, 4.5, pytest.approx(6.95))
    assert widget._snap(4.98, "start", 4.0, 6.0) == 4.98  # yakında geçiş yok
    assert widget._snap(7.0, "start", 0.0, 20.0) == 7.03
    assert widget._snap(7.0, "start", 0.0, 7.01) == 7.0  # sınır dışına yapışmaz


@pytest.fixture
def no_save_prompt(monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_confirm_discard", lambda self: True)


def test_window_snaps_with_saved_shots_and_undoes(qtbot, sample_project, tmp_path, no_save_prompt):
    from otoaltyazi.ui.main_window import MainWindow

    sample_project.shot_changes, sample_project.frame_rate = [4.2], 25.0
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    assert window.shots_action.isEnabled()
    window.snap_shots()
    assert window.project.cues[2].start == 4.2
    assert window.project.cues[1].end == pytest.approx(4.12)  # önceki satır geçişten 2 kare önce biter
    assert "2 satır sahne geçişlerine hizalandı" in window.statusBar().currentMessage()
    window.undo()
    assert window.project.cues[2].start == 4.5 and window.project.cues[1].end == 4.0


def test_window_finds_shots_first_when_missing(qtbot, sample_project, tmp_path, monkeypatch, no_save_prompt):
    from otoaltyazi.ui.main_window import MainWindow

    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    started = []
    monkeypatch.setattr(window, "_start", lambda args, done, label: started.append((args, done)) or True)
    window.snap_shots()
    args, done = started[-1]
    assert args[0] == "shots" and "--dry-run" in args
    done({"shot_changes": [9.3], "frame_rate": 25.0, "snapped": 1})
    assert window.project.shot_changes == [9.3] and window.project.cues[3].start == 9.3
    window.snap_shots()  # artık aranmaz, kayıtlı geçişler kullanılır
    assert len(started) == 1
    assert window.dirty  # bulunan geçişler kaydedilmeli
