from __future__ import annotations

from pathlib import Path

import pytest

from otoaltyazi.media import (
    MediaError,
    MediaInfo,
    SubtitleTrack,
    build_burn_args,
    build_soft_mux_args,
    soft_container_for,
)

VIDEO = Path("D:/Videolar/Güzel bir gün (2024).mp4")


def info(path=VIDEO, video=True, audio=True, acodec="aac") -> MediaInfo:
    return MediaInfo(path=path, duration=60.0, format_name="mov,mp4", has_video=video, has_audio=audio,
                     width=1920, height=1080, video_codec="h264", audio_codec=acodec)


def test_container_choice():
    assert soft_container_for(info()) == "mp4"
    assert soft_container_for(info(), "mkv") == "mkv"
    assert soft_container_for(info(Path("a.webm"))) == "mkv"
    assert soft_container_for(info(Path("a.mp4"), video=False)) == "mkv"


def test_soft_mux_mp4_args():
    tracks = [SubtitleTrack(Path("x.tr.srt"), "tr", "Türkçe"), SubtitleTrack(Path("x.en.srt"), "en", "English")]
    out = Path("D:/Çıktı/x.altyazili.mp4")
    args = build_soft_mux_args(info(), tracks, out, "mp4")
    assert args[:2] == ["-i", str(VIDEO)]
    assert ["-map", "1:0"] == args[args.index("1:0") - 1 : args.index("1:0") + 1]
    assert "mov_text" in args
    assert "language=tur" in args and "language=eng" in args
    assert "title=Türkçe" in args
    i = args.index("-disposition:s:0")
    assert args[i + 1] == "default"
    assert args[args.index("-disposition:s:1") + 1] == "0"
    assert args[-1] == str(out)


def test_soft_mux_mkv_uses_bibliographic_codes():
    tracks = [SubtitleTrack(Path("x.de.srt"), "de", "Deutsch")]
    args = build_soft_mux_args(info(Path("a.mkv")), tracks, Path("a.altyazili.mkv"), "mkv")
    assert "srt" in args
    assert "language=ger" in args
    assert "-movflags" not in args


def test_burn_args():
    args = build_burn_args(info(), "altyazi.ass", Path("o.mp4"), "nvenc")
    assert args[args.index("-vf") + 1] == "ass=altyazi.ass"
    assert "h264_nvenc" in args
    assert args[args.index("-c:a") + 1] == "copy"


def test_burn_args_reencode_audio():
    args = build_burn_args(info(acodec="opus"), "a.ass", Path("o.mp4"), "x264")
    assert "libx264" in args
    assert args[args.index("-c:a") + 1] == "aac"


def test_burn_requires_video():
    with pytest.raises(MediaError):
        build_burn_args(info(video=False), "a.ass", Path("o.mp4"), "x264")
