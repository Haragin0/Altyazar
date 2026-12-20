"""Olası atlanmış konuşma işaretleri ve aralığı yeniden çözme."""

from __future__ import annotations

import json

import numpy as np
import pytest

from otoaltyazi import cli, pipeline
from otoaltyazi.models import Cue, Project, TranslationTrack, Word
from otoaltyazi.transcribe import SAMPLE_RATE, TranscriptResult, missed_speech, quiet_pieces


def _project() -> Project:
    cues = [Cue(0.0, 1.0, "bir"), Cue(2.0, 3.0, "iki"), Cue(4.0, 5.0, "üç"), Cue(8.0, 9.0, "dört")]
    track = TranslationTrack("nllb", ["one", "two", "three", "four"], ["bir", "iki", "üç", "dört"])
    return Project(media_path="x.mkv", language="tr", cues=cues, translations={"en": track},
                   suspects=[(5.5, 7.5), (8.1, 8.9)])


def test_replace_range_keeps_tracks_aligned():
    p = _project()
    first, count = p.replace_range(1.8, 5.2, [Cue(2.1, 3.0, "iki yeni"), Cue(3.2, 4.0, "ara"), Cue(4.2, 5.0, "üç")])
    assert (first, count) == (1, 3)
    assert [c.text for c in p.cues] == ["bir", "iki yeni", "ara", "üç", "dört"]
    track = p.translations["en"]
    assert track.texts == ["one", "", "", "", "four"]
    assert p.stale_indices("en") == [1, 2, 3]


def test_replace_range_inserts_into_empty_gap():
    p = _project()
    first, count = p.replace_range(5.5, 7.5, [Cue(6.0, 7.0, "bağırma")])
    assert (first, count) == (3, 1)
    assert [c.text for c in p.cues] == ["bir", "iki", "üç", "bağırma", "dört"]
    assert len(p.translations["en"].texts) == 5


def test_open_suspects_hides_covered_regions_and_roundtrips():
    p = _project()
    assert p.open_suspects() == [(5.5, 7.5)]  # 8.1–8.9 "dört" satırının içinde
    p.replace_range(5.5, 7.5, [Cue(5.6, 7.4, "bağırma")])
    assert p.open_suspects() == []
    back = Project.from_dict(json.loads(json.dumps(p.to_dict())))
    assert back.suspects == [(5.5, 7.5), (8.1, 8.9)]
    assert "suspects" not in Project().to_dict()


def test_transcript_result_keeps_suspects():
    r = TranscriptResult("ja", 1.0, 10.0, [Word(0, 1, "a")], suspects=[(2.0, 3.5)])
    assert TranscriptResult.from_dict(r.to_dict()).suspects == [(2.0, 3.5)]
    assert TranscriptResult.from_dict({"language": "ja"}).suspects == []


def _tone(seconds: float, spans: list[tuple[float, float, float]]) -> np.ndarray:
    audio = np.zeros(int(seconds * SAMPLE_RATE), dtype=np.float32)
    for a, b, amp in spans:
        i, j = int(a * SAMPLE_RATE), int(b * SAMPLE_RATE)
        audio[i:j] = amp * np.sin(np.arange(j - i) / 3.0)
    return audio


def test_missed_speech_marks_wordless_speech_and_loud_parts():
    audio = _tone(12.0, [(1.0, 3.0, 0.3), (5.0, 8.0, 0.3), (10.0, 10.8, 0.4)])
    regions = [(1.0, 3.0), (5.0, 8.0)]
    words = [Word(1.1, 2.9, "var")]
    spans = missed_speech(audio, regions, words)
    assert any(a <= 5.4 and b >= 7.6 for a, b in spans)  # VAD bölgesi, kelime yok
    assert any(a <= 10.1 and b >= 10.6 for a, b in spans)  # VAD'ın saymadığı yüksek ses
    assert not any(a < 2.9 and b > 1.1 for a, b in spans)


def test_quiet_pieces_cut_at_silence_and_respect_limit():
    audio = _tone(20.0, [(0.0, 6.0, 0.3), (6.5, 13.0, 0.3), (13.4, 20.0, 0.3)])
    pieces = quiet_pieces(audio, 8.0)
    assert pieces[0][0] == 0.0 and pieces[-1][1] == pytest.approx(20.0)
    assert all(b - a <= 8.0 + 1e-6 for a, b in pieces)
    assert 6.0 <= pieces[0][1] <= 6.5  # sessizlikten kesildi
    assert quiet_pieces(audio[: 5 * SAMPLE_RATE], 8.0) == [(0.0, 5.0)]


@pytest.mark.parametrize("text, value", [("83.5", 83.5), ("1:23.5", 83.5), ("0:01:23,5", 83.5), ("12", 12.0)])
def test_parse_time(text, value):
    assert cli.parse_time(text) == pytest.approx(value)


def test_parse_time_rejects_garbage():
    import argparse

    with pytest.raises(argparse.ArgumentTypeError):
        cli.parse_time("bir dakika")


def test_retranscribe_cli_writes_project(tmp_path, monkeypatch, capsys):
    path = tmp_path / "p.altyazi.json"
    _project().save(path)

    def fake(project, start, end, settings, model="", progress=None):
        assert (start, end) == (5.5, 83.5)
        return {"start": start, "end": end, "model": "deneme", "rows": project.rows_in_range(start, end),
                "old_texts": [], "cues": [Cue(6.0, 7.0, "bağırma").to_dict()]}

    monkeypatch.setattr(pipeline, "retranscribe_range", fake)
    assert cli.main(["retranscribe", "--project", str(path), "--start", "5.5", "--end", "1:23.5", "--dry-run"]) == 0
    assert len(Project.load(path).cues) == 4  # --dry-run: değişmedi
    assert cli.main(["retranscribe", "--project", str(path), "--start", "5.5", "--end", "1:23.5"]) == 0
    texts = [c.text for c in Project.load(path).cues]
    assert texts == ["bir", "iki", "üç", "bağırma"]  # 8–9 "dört" aralığın içindeydi
    assert "bağırma" in capsys.readouterr().out


def test_drop_collapsed_removes_zero_length_runs_only():
    from otoaltyazi.transcribe import drop_collapsed

    words = [Word(0.0, 0.3, "見て"), Word(0.3, 0.5, "よ"), Word(0.5, 0.5, "ぢ"), Word(0.5, 0.5, "ゅ"),
             Word(0.5, 0.5, "っ、"), Word(0.5, 0.5, "ぢ"), Word(0.5, 0.5, "ゅ"), Word(1.0, 1.0, "あ"),
             Word(1.0, 1.0, "っ"), Word(1.0, 1.3, "た")]
    assert drop_collapsed(words) == 5
    assert "".join(w.text for w in words) == "見てよあった"  # kısa sıfır süreli parçalar kalır
