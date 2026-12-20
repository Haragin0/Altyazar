"""Uçtan uca test: sentetik konuşmalı video → transkript → NLLB çevirisi → tüm çıktılar.

Çalıştırma: .venv\\Scripts\\python -m pytest -m e2e
Gerekenler: ffmpeg, Whisper modeli (ilk çalıştırmada iner), hazırlanmış NLLB modeli, Windows konuşma sentezi.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pysubs2
import pytest

from otoaltyazi import config, media
from otoaltyazi.translate.nllb import model_ready

pytestmark = pytest.mark.e2e

SPEECH = (
    "Hello and welcome to this short video. Today we are going to talk about the weather. "
    "It is sunny and warm, so we will go to the beach with our friends. "
    "Thank you very much for watching."
)
OUT = config.PROJECT_ROOT / "tests" / "_cikti"


def _ffmpeg() -> media.FFmpegPaths:
    try:
        return media.find_ffmpeg(config.load_settings().ffmpeg_path)
    except media.FFmpegNotFoundError:
        pytest.skip("ffmpeg kurulu değil")


@pytest.fixture(scope="module")
def video() -> Path:
    paths = _ffmpeg()
    OUT.mkdir(parents=True, exist_ok=True)
    wav = OUT / "konusma.wav"
    if not wav.exists():
        script = (
            "Add-Type -AssemblyName System.Speech;"
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
            "$s.Rate = -1;"
            f"$s.SetOutputToWaveFile('{wav}');"
            f"$s.Speak('{SPEECH}');"
            "$s.Dispose()"
        )
        subprocess.run(["powershell", "-NoProfile", "-Command", script], check=True)
    target = OUT / "Güzel bir gün – şöyle böyle.mp4"
    if not target.exists():
        subprocess.run(
            [paths.ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "lavfi", "-i", "color=c=0x203040:s=1280x720:r=25",
             "-i", str(wav), "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", str(target)],
            check=True,
        )
    return target


def _subtitle_languages(path: Path) -> list[str]:
    import av

    with av.open(str(path)) as container:
        return [s.metadata.get("language", "") for s in container.streams.subtitles]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows konuşma sentezi gerekir")
def test_full_pipeline(video: Path):
    settings = config.load_settings()
    nllb_dir = config.default_models_dir() / settings.nllb_model
    if not model_ready(nllb_dir):
        pytest.skip("NLLB modeli hazır değil")
    paths = _ffmpeg()

    cmd = [
        sys.executable, "-m", "otoaltyazi.cli", "run", str(video),
        "--from", "en", "--to", "tr", "--engine", "nllb", "--outputs", "srt,vtt,soft,hard",
        "--whisper", settings.whisper_model, "--json-progress",
    ]
    # Ayarlar yalıtılmış klasörden okunur; modeller varsayılan proje içi models\ klasöründen gelir.
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(cmd, capture_output=True, env=env, timeout=1800)
    lines = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
    errors = [m for m in lines if m["type"] == "error"]
    assert proc.returncode == 0, (errors, proc.stderr.decode("utf-8", "replace")[-3000:])
    result = next(m["data"] for m in lines if m["type"] == "result")
    files = [Path(f) for f in result["files"]]
    stem = video.stem

    en_srt = video.with_name(f"{stem}.en.srt")
    tr_srt = video.with_name(f"{stem}.tr.srt")
    assert en_srt in files and tr_srt in files
    en = pysubs2.load(str(en_srt), encoding="utf-8-sig")
    tr = pysubs2.load(str(tr_srt), encoding="utf-8-sig")
    en_text = " ".join(e.plaintext for e in en).lower()
    for word in ("welcome", "weather", "beach", "watching"):
        assert word in en_text
    tr_text = " ".join(e.plaintext for e in tr)
    assert any(ch in tr_text for ch in "çğıöşüÇĞİÖŞÜ"), tr_text
    assert abs(tr[0].start - en[0].start) < 1000
    assert abs(tr[-1].end - en[-1].end) < 1500

    assert video.with_name(f"{stem}.tr.vtt").read_text(encoding="utf-8").startswith("WEBVTT")

    soft = video.with_name(f"{stem}.altyazili.mp4")
    assert _subtitle_languages(soft) == ["tur", "eng"]

    hard = video.with_name(f"{stem}.tr.yakilmis.mp4")
    original = media.probe(video).duration
    burned = media.probe(hard).duration
    assert abs(original - burned) < 0.5
