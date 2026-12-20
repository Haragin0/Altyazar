"""Sesin zaman damgasına hizalı çözülmesi: kareler arası boşluk ve çakışma, dosya ve aralık çözme."""

from __future__ import annotations

from fractions import Fraction

import numpy as np
import pytest

from otoaltyazi.transcribe import SAMPLE_RATE, _aligned_pcm, decode_audio, decode_range


def _frame(samples: np.ndarray, start: float, rate: int = SAMPLE_RATE):
    import av

    frame = av.AudioFrame.from_ndarray((samples * 32767).astype(np.int16).reshape(1, -1), format="s16",
                                       layout="mono")
    frame.sample_rate = rate
    frame.time_base = Fraction(1, rate)
    frame.pts = int(round(start * rate))
    return frame


def _clicks(length: int, at: list[int]) -> np.ndarray:
    x = np.zeros(length, dtype=np.float32)
    for k in at:
        x[k] = 0.8
    return x


def test_gap_is_filled_and_overlap_trimmed():
    a = _clicks(SAMPLE_RATE, [8000])  # 0,0–1,0 sn; tık 0,5 sn'de
    b = _clicks(SAMPLE_RATE, [4000])  # 1,1 sn'de başlıyor (100 ms boşluk); tık 1,35 sn'de
    c = _clicks(SAMPLE_RATE, [8000])  # 2,05 sn'de başlıyor (50 ms çakışma); tık 2,55 sn'de
    first, audio = _aligned_pcm([_frame(a, 0.0), _frame(b, 1.1), _frame(c, 2.05)], 0.0, SAMPLE_RATE)
    assert first == 0.0
    assert len(audio) == int(3.05 * SAMPLE_RATE)
    peaks = np.flatnonzero(audio > 0.4)
    assert list(peaks) == [8000, int(1.35 * SAMPLE_RATE), int(2.55 * SAMPLE_RATE)]
    assert not audio[SAMPLE_RATE: int(1.1 * SAMPLE_RATE)].any()  # boşluk sessiz


def test_small_jitter_is_not_treated_as_gap():
    a, b = _clicks(SAMPLE_RATE, []), _clicks(SAMPLE_RATE, [100])
    _first, audio = _aligned_pcm([_frame(a, 0.0), _frame(b, 1.0005)], 0.0, SAMPLE_RATE)
    assert len(audio) == 2 * SAMPLE_RATE and audio[SAMPLE_RATE + 100] > 0.4


def _write_gappy(path, rate: int = 48000) -> None:
    """İlk karesinden sonra 90 ms boşluk olan, tıkları bilinen zamanlarda bir dosya (mkv, pcm)."""
    import av

    pieces = [(0.0, 0.5, []), (0.59, 3.0, [1.0, 2.0, 2.9])]  # (başlangıç, süre, tık zamanları)
    with av.open(str(path), "w") as out:
        stream = out.add_stream("pcm_s16le", rate=rate)
        stream.layout = "mono"
        for start, length, clicks in pieces:
            signal = np.zeros(int(length * rate), dtype=np.float32)
            for t in clicks:
                signal[int(round((t - start) * rate))] = 0.8
            for i in range(0, len(signal), 960):
                frame = _frame(signal[i:i + 960], start + i / rate, rate)
                for packet in stream.encode(frame):
                    out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)


def test_file_decoding_follows_timestamps(tmp_path):
    path = tmp_path / "bosluklu.mkv"
    _write_gappy(path)
    audio = decode_audio(path)
    assert len(audio) == pytest.approx(3.59 * SAMPLE_RATE, abs=2)
    for t in (1.0, 2.0, 2.9):  # art arda eklenseydi 90 ms erken çıkardı
        k = int(round(t * SAMPLE_RATE))
        assert np.argmax(np.abs(audio[k - 3000: k + 3000])) - 3000 == pytest.approx(0, abs=2)
    for start, end in ((0.2, 1.5), (2.4, 3.2)):
        part = decode_range(path, start, end)
        ref = audio[int(round(start * SAMPLE_RATE)): int(round(end * SAMPLE_RATE))]
        assert len(part) == len(ref)
        assert np.argmax(np.abs(part)) == pytest.approx(np.argmax(np.abs(ref)), abs=2)
