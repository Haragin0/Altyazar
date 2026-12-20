"""Medya bilgisini PyAV ile okuma (ffprobe gerekmez)."""

from __future__ import annotations

import subprocess

import pytest

from otoaltyazi import media


@pytest.fixture(scope="module")
def ffmpeg():
    try:
        return media.find_ffmpeg().ffmpeg
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg yok")


def make(ffmpeg: str, out, *args: str):
    subprocess.run([ffmpeg, "-v", "error", "-y", *args, str(out)], check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out


def test_video_with_audio(ffmpeg, tmp_path):
    path = make(ffmpeg, tmp_path / "ntsc.mp4", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=30000/1001:duration=2",
                "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac", "-shortest")
    info = media.probe(path)
    assert (info.has_video, info.has_audio, info.width, info.height) == (True, True, 320, 240)
    assert (info.video_codec, info.audio_codec) == ("h264", "aac")
    assert info.frame_rate == pytest.approx(30000 / 1001)
    assert info.duration == pytest.approx(2.0, abs=0.1)
    assert "mp4" in info.format_name and info.path == path.resolve()


def test_vertical_mkv_with_subtitle_track(ffmpeg, tmp_path):
    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nmerhaba\n", encoding="utf-8")
    path = make(ffmpeg, tmp_path / "dikey.mkv", "-f", "lavfi", "-i", "testsrc=size=360x640:rate=60:duration=1",
                "-f", "lavfi", "-i", "sine=d=1", "-i", str(srt), "-map", "0", "-map", "1", "-map", "2",
                "-c:v", "libx264", "-c:a", "libopus", "-c:s", "srt")
    info = media.probe(path)
    assert (info.width, info.height, info.frame_rate) == (360, 640, 60.0)
    assert info.audio_codec == "opus" and info.format_name == "matroska,webm"


def test_cover_art_is_not_video(ffmpeg, tmp_path):
    cover = make(ffmpeg, tmp_path / "kapak.png", "-f", "lavfi", "-i", "testsrc=size=64x64", "-frames:v", "1")
    path = make(ffmpeg, tmp_path / "sarki.mp3", "-f", "lavfi", "-i", "sine=d=2", "-i", str(cover),
                "-map", "0", "-map", "1", "-c:a", "libmp3lame", "-c:v", "png", "-disposition:v", "attached_pic")
    info = media.probe(path)
    assert (info.has_video, info.has_audio, info.audio_codec, info.width) == (False, True, "mp3", 0)


def test_silent_video(ffmpeg, tmp_path):
    path = make(ffmpeg, tmp_path / "sessiz.mp4", "-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=1",
                "-c:v", "libx264")
    info = media.probe(path)
    assert (info.has_video, info.has_audio, info.audio_codec, info.frame_rate) == (True, False, "", 25.0)


def test_unreadable_files(ffmpeg, tmp_path):
    fake = tmp_path / "sahte.mp4"
    fake.write_text("bu bir video değil", encoding="utf-8")
    with pytest.raises(media.MediaError, match="sahte.mp4"):
        media.probe(fake)
    with pytest.raises(media.MediaError):
        media.probe(tmp_path / "yok.mp4")
    full = make(ffmpeg, tmp_path / "tam.mp4", "-f", "lavfi", "-i", "testsrc=duration=1", "-c:v", "libx264")
    half = tmp_path / "yarim.mp4"
    half.write_bytes(full.read_bytes()[:2000])  # moov sonda: kesik dosya okunamaz
    with pytest.raises(media.MediaError):
        media.probe(half)


def test_probe_needs_no_ffmpeg(ffmpeg, tmp_path, monkeypatch):
    path = make(ffmpeg, tmp_path / "a.wav", "-f", "lavfi", "-i", "sine=d=1")
    monkeypatch.setattr(media, "find_ffmpeg", lambda *a: (_ for _ in ()).throw(media.FFmpegNotFoundError("yok")))
    info = media.probe(path)
    assert info.audio_codec == "pcm_s16le" and info.duration == pytest.approx(1.0, abs=0.05)


def test_ffmpeg_alone_is_enough(tmp_path, monkeypatch):
    (tmp_path / "ffmpeg.exe").write_bytes(b"")
    (tmp_path / "ffmpeg").write_bytes(b"")
    found = media.find_ffmpeg(str(tmp_path))
    assert found.ffmpeg.startswith(str(tmp_path))
