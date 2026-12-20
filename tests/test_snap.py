"""Kelime zamanlarını VAD konuşma bölgelerine hizalama (transcribe.snap_to_speech)."""

from __future__ import annotations

import pytest

from otoaltyazi.models import Word
from otoaltyazi.transcribe import (
    SAMPLE_RATE,
    batching_supported,
    level_quiet_speech,
    snap_to_speech,
    window_normalized,
)


def W(start: float, end: float, text: str) -> Word:
    return Word(start, end, text, 0.9)


def test_early_start_and_early_end_are_moved_to_speech():
    words = [W(0.2, 1.4, " Hello"), W(1.5, 1.9, " world.")]
    changed = snap_to_speech(words, [(1.0, 2.0)])
    assert words[0].start == pytest.approx(0.9)  # konuşma başlangıcından 0,1 sn önce
    assert words[1].end == pytest.approx(2.1)  # bölgenin son kelimesi konuşma bitişinden 0,1 sn sonra
    assert changed == 2


def test_stray_sentence_start_in_silence_moves_to_next_speech():
    # "The" bir önceki cümlenin sonuna yapışmış: aslında sonraki konuşma bölgesinin ilk kelimesi.
    words = [W(0.0, 0.9, " Bitti."), W(1.0, 1.2, " The"), W(3.0, 3.4, " cat"), W(3.4, 3.8, " sat.")]
    snap_to_speech(words, [(0.0, 0.95), (2.9, 4.0)])
    assert (words[1].start, words[1].end) == pytest.approx((2.8, 3.0))
    assert words[0].end == pytest.approx(1.0)


def test_stray_word_mostly_after_region_end_is_moved_too():
    # "Bir" önceki bölgenin bitişinden birkaç ms önce başlıyor ama çoğu sessizlikte.
    words = [W(0.0, 0.9, " Bitti."), W(0.93, 1.05, " Bir"), W(3.0, 3.4, " gün"), W(3.4, 3.8, " geldi.")]
    snap_to_speech(words, [(0.0, 0.95), (2.9, 4.0)])
    assert (words[1].start, words[1].end) == pytest.approx((2.8, 2.92))


def test_word_in_silence_mid_sentence_is_left_alone():
    # Cümle ortasında sessizlikte kalan kelime: VAD kısık konuşmayı kaçırmış olabilir, dokunulmaz.
    words = [W(0.0, 0.9, " and"), W(1.0, 1.2, " the"), W(3.0, 3.4, " cat.")]
    snap_to_speech(words, [(0.0, 0.95), (2.9, 3.5)])
    assert (words[1].start, words[1].end) == (1.0, 1.2)


def test_times_stay_monotonic():
    words = [W(0.0, 0.5, " A"), W(0.4, 0.9, " b"), W(0.95, 1.3, " c.")]
    snap_to_speech(words, [(0.3, 1.2)])
    for a, b in zip(words, words[1:]):
        assert a.start <= a.end <= b.start + 1e-9
    assert snap_to_speech([], [(0.0, 1.0)]) == 0
    assert snap_to_speech([W(0, 1, " x")], []) == 0


def _tone(seconds: float, amplitude: float):
    import numpy as np

    t = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return (amplitude * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def _rms_db(x) -> float:
    import numpy as np

    return 20 * float(np.log10(np.sqrt(np.mean(np.square(x)))))


def test_quiet_region_boosted_loud_region_untouched():
    import numpy as np

    loud, quiet = _tone(2, 0.1), _tone(2, 0.001)  # ~−23 ve ~−63 dBFS
    audio = np.concatenate([loud, quiet])
    n = len(loud)
    out, boosted = level_quiet_speech(audio, [(0, n), (n, 2 * n)])
    assert boosted == 1
    assert _rms_db(out[n + 1600: -1600]) == pytest.approx(-23.0, abs=0.5)  # en çok +40 dB
    assert np.allclose(out[: n - 1600], audio[: n - 1600])


def test_boost_limited_by_peak_and_skipped_without_quiet_speech():
    import numpy as np

    quiet = _tone(2, 0.001)
    quiet[8000] = 0.2  # tek bir çıtırtı: tepe −1 dBFS'yi aşmasın
    out, boosted = level_quiet_speech(quiet, [(0, len(quiet))])
    assert boosted == 1 and np.abs(out).max() <= 0.9
    loud = _tone(2, 0.1)
    same, boosted = level_quiet_speech(loud, [(0, len(loud))])
    assert boosted == 0 and np.array_equal(same, loud)


def test_window_normalized_raises_quiet_windows_but_not_silence():
    import numpy as np

    audio = np.concatenate([_tone(1, 0.001), np.zeros(SAMPLE_RATE, dtype=np.float32)])
    out = window_normalized(audio)
    assert _rms_db(out[:SAMPLE_RATE]) == pytest.approx(-23.0, abs=0.5)
    assert not out[SAMPLE_RATE:].any()
    assert _rms_db(audio[:SAMPLE_RATE]) < -60  # özgün ses değişmez


def test_batching_disabled_for_turbo():
    assert batching_supported("large-v3")
    assert not batching_supported("large-v3-turbo")


def test_uncovered_speech_finds_dropped_sentences():
    from otoaltyazi.transcribe import _split_clips, uncovered_speech

    # 0–40 sn tek konuşma bölgesi; kelimeler 23. saniyede bitiyor (Whisper parçanın ortasında durmuş).
    words = [W(t, t + 0.4, "a") for t in range(3, 23)]
    assert uncovered_speech(words, [(2.5, 40.0)]) == [(pytest.approx(22.7), 40.0)]
    # Kelimeler arasındaki kısa duraklamalar ve ±0,3 sn kenarlar boşluk sayılmaz.
    assert uncovered_speech(words, [(2.8, 23.5), (25.0, 26.5)]) == []
    # Hiç kelime çıkmamış bölge; uzun boşluk Whisper penceresine sığacak parçalara bölünür.
    gaps = uncovered_speech([], [(0.0, 70.0)])
    assert gaps == [(0.0, 70.0)]
    assert _split_clips(gaps) == [(0.0, 28.0), (28.0, 56.0), (56.0, 70.0)]
