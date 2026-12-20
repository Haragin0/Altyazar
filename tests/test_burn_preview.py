from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from PySide6.QtGui import QImage

from otoaltyazi import config, media, pipeline
from otoaltyazi.models import Cue, Project


def _info(width=1920, duration=10.0) -> media.MediaInfo:
    return media.MediaInfo(path=Path("v.mp4"), duration=duration, format_name="mp4", has_video=True,
                           has_audio=False, width=width, height=width * 9 // 16, video_codec="h264",
                           audio_codec="")


def test_preview_args_keep_timestamps_and_scale_after_subtitles():
    args = media.build_preview_args(_info(), "a.ass", 4.25, Path("k.png"))
    assert args[args.index("-ss") + 1] == "4.250" and "-copyts" in args
    assert args.index("-copyts") < args.index("-i")  # girişe ait seçenek
    assert args[args.index("-vf") + 1] == "ass=a.ass,scale=1280:-2"
    small = media.build_preview_args(_info(width=1280), "a.ass", 99.0, Path("k.png"))
    assert small[small.index("-vf") + 1] == "ass=a.ass" and small[small.index("-ss") + 1] == "9.950"
    no_video = _info()
    no_video.has_video = False
    with pytest.raises(media.MediaError):
        media.build_preview_args(no_video, "a.ass", 1.0, Path("k.png"))


@pytest.fixture
def video_project(tmp_path) -> Project:
    try:
        paths = media.find_ffmpeg("")
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")
    video = tmp_path / "deneme videosu.mp4"
    subprocess.run([paths.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=0x204060:s=640x360:d=6:r=10",
                    "-pix_fmt", "yuv420p", str(video)], check=True, capture_output=True)
    project = Project(media_path=str(video), source_url="", language="en", duration=6.0, whisper_model="tiny",
                      cues=[Cue(1.0, 2.5, "Hello there"), Cue(3.0, 4.5, "Second line")])
    track = project.ensure_track("tr")
    track.texts[:] = ["Merhaba oradaki", "İkinci satır"]
    track.sources[:] = [c.text for c in project.cues]
    return project


def _changed_pixels(a: QImage, b: QImage) -> int:
    """Alt bölgede (altyazı alanı) farklı piksel sayısı."""
    count = 0
    for y in range(a.height() * 2 // 3, a.height(), 2):
        for x in range(0, a.width(), 2):
            if a.pixel(x, y) != b.pixel(x, y):
                count += 1
    return count


def test_burn_preview_draws_subtitle_only_at_its_time(tmp_path, video_project):
    settings = config.Settings()
    empty = pipeline.burn_preview(video_project, settings, "tr", 0.5, tmp_path / "bos.png")
    shown = pipeline.burn_preview(video_project, settings, "tr", 1.7, tmp_path / "dolu.png")
    later = pipeline.burn_preview(video_project, settings, "tr", 2.8, tmp_path / "ara.png")
    a, b, c = (QImage(str(p)) for p in (empty, shown, later))
    assert a.width() == 640
    assert _changed_pixels(a, b) > 200  # 1,7. saniyede yazı var
    assert _changed_pixels(a, c) == 0  # satırlar arasındaki boşlukta yok
    settings.burn_position = "top"
    top = QImage(str(pipeline.burn_preview(video_project, settings, "tr", 1.7, tmp_path / "ust.png")))
    assert _changed_pixels(a, top) == 0  # üstte çizildi, alt bölge boş


def test_preview_dialog(qtbot, tmp_path, video_project):
    from otoaltyazi.ui.burn_preview import BurnPreviewDialog
    from otoaltyazi.ui.main_window import MainWindow

    path = tmp_path / "p.altyazi.json"
    video_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    paths = media.find_ffmpeg("")
    info = media.probe(video_project.media_path)
    dialog = BurnPreviewDialog(window, info, paths, 1.7)
    qtbot.addWidget(dialog)
    assert dialog.lang_combo.currentData() == "tr"
    qtbot.waitUntil(lambda: bool(dialog.last_image) and dialog._job is None, timeout=15000)
    assert "640×360" in dialog.status.text()

    dialog.box_check.setChecked(True)  # stil ana panele ve ayarlara yazılır
    assert window.burn_bg.isChecked() and config.load_settings().burn_box
    dialog._jump(1)
    assert dialog.seconds() == pytest.approx(3.8, abs=0.1)
    dialog._jump(-1)
    assert dialog.seconds() == pytest.approx(1.8, abs=0.1)
    qtbot.waitUntil(lambda: dialog._job is None and not dialog._pending, timeout=15000)
    dialog.reject()
    window.dirty = False
