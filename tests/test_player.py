"""Önizleme oynatıcısı: ilk kare, ilerleme çubuğu, açılamayan ve bulunamayan dosyalar."""

import subprocess

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtTest import QTest

from otoaltyazi import media

PAUSED = QMediaPlayer.PlaybackState.PausedState


@pytest.fixture(scope="module")
def clips(tmp_path_factory):
    """6 saniyelik görüntülü ve yalnızca sesli iki küçük dosya."""
    try:
        ffmpeg = media.find_ffmpeg("").ffmpeg
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")
    folder = tmp_path_factory.mktemp("klip")
    tone = ["-f", "lavfi", "-i", "sine=frequency=300:duration=6"]
    for name, args in (("v.mp4", ["-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=6", *tone,
                                  "-pix_fmt", "yuv420p"]), ("ses.wav", tone)):
        subprocess.run([ffmpeg, "-v", "error", *args, str(folder / name)], check=True, capture_output=True)
    return folder


@pytest.fixture
def player(qtbot):
    from otoaltyazi.ui.player import Player

    widget = Player()
    widget.audio.setVolume(0)
    qtbot.addWidget(widget)
    widget.resize(480, 360)
    widget.show()
    yield widget
    widget.player.stop()


def _colors(player) -> int:
    image = player.view.grab().toImage()
    return len({image.pixelColor(x, y).name() for x in range(15, image.width(), 29)
                for y in range(15, image.height(), 23)})


def _open(player, qtbot, path):
    player.load(path)
    qtbot.waitUntil(lambda: player.player.duration() > 0, timeout=10000)


def test_first_frame_and_duration_show_without_playing(player, qtbot, clips):
    _open(player, qtbot, clips / "v.mp4")
    qtbot.waitUntil(lambda: player.player.playbackState() == PAUSED and _colors(player) > 5, timeout=10000)
    assert player.time_label.text() == "00:00.000 / 00:06.000" and not player.view.message()
    player.load(clips / "v.mp4")  # aynı dosya yeniden açılınca da görünür
    qtbot.waitUntil(lambda: player.player.playbackState() == PAUSED, timeout=10000)


def test_seek_bar_follows_clicks_and_keys(player, qtbot, clips):
    _open(player, qtbot, clips / "v.mp4")
    bar = player.slider
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(bar.width() // 2, bar.height() // 2))
    qtbot.waitUntil(lambda: abs(player.player.position() - 3000) < 60, timeout=5000)
    at = player.player.position()
    QTest.keyClick(bar, Qt.Key.Key_Right)
    qtbot.waitUntil(lambda: player.player.position() == at + 1000, timeout=5000)
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=QPoint(bar.width() // 2, bar.height() // 2))
    QTest.mouseMove(bar, QPoint(bar.width() - 1, bar.height() // 2))
    assert bar.sliderPosition() == bar.maximum()
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=QPoint(1, bar.height() // 2))
    assert not bar.isSliderDown()


def test_row_click_after_the_end_shows_that_frame(player, qtbot, clips):
    _open(player, qtbot, clips / "v.mp4")
    qtbot.waitUntil(lambda: player.player.playbackState() == PAUSED, timeout=10000)
    player.seek(5.7)
    player.player.play()
    qtbot.waitUntil(lambda: player.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia, timeout=10000)
    player.seek(2.0)
    qtbot.waitUntil(lambda: player.player.playbackState() == PAUSED and player.player.position() == 2000, timeout=5000)


def test_unplayable_files_say_why(player, qtbot, clips, tmp_path):
    reasons = []
    player.failed.connect(reasons.append)
    broken = tmp_path / "bozuk.mp4"
    broken.write_bytes(b"bu bir video degil" * 50)
    player.load(broken)
    qtbot.waitUntil(lambda: "önizlenemiyor" in player.view.message(), timeout=10000)
    assert len(reasons) == 1 and reasons[0]
    _open(player, qtbot, clips / "ses.wav")
    qtbot.waitUntil(lambda: player.view.message() == "Bu dosyada yalnızca ses var.", timeout=10000)
    player.load(tmp_path / "tasinmis.mp4")
    assert player.view.message().startswith("Video bulunamadı:") and "tasinmis.mp4" in player.view.message()
    assert player.time_label.text() == "00:00.000 / 00:00.000" and player.slider.maximum() == 0
    _open(player, qtbot, clips / "v.mp4")
    assert not player.view.message()


def test_play_button_is_round(player):
    from PySide6.QtWidgets import QApplication

    from otoaltyazi.ui import theme

    old = QApplication.instance().styleSheet()
    try:
        theme.apply_theme("dark")
        player.layout().activate()
        spot = player.play_btn.geometry()
        assert (spot.width(), spot.height()) == (46, 46)  # basık olursa Qt köşeleri yuvarlamaz
        image = player.grab().toImage()
        fill = image.pixelColor(spot.center().x(), spot.top() + 5)
        assert fill.name().upper() == theme.tokens()["accent"].upper()
        assert all(image.pixelColor(p) != fill for p in (spot.topLeft(), spot.topRight(), spot.bottomLeft(),
                                                         spot.bottomRight()))
    finally:
        QApplication.instance().setStyleSheet(old)
