"""Konuşmacı ayrımı: kelimelere/satırlara eşleme, satır bölme, çeviri birimleri ve proje dosyası."""

from __future__ import annotations

import hashlib
from pathlib import Path

from otoaltyazi.diarize import assign_speakers, label_cues
from otoaltyazi.models import Cue, Project, Word
from otoaltyazi.segment import SegmentRules, segment_words
from otoaltyazi.translate.base import group_units


def _words(spec: list[tuple[float, str]], dur: float = 0.3) -> list[Word]:
    return [Word(t, t + dur, " " + text) for t, text in spec]


def test_assign_speakers_overlap_nearest_and_smoothing():
    turns = [(0.0, 3.0, 0), (3.1, 6.0, 1), (6.0, 6.3, 0), (6.3, 9.0, 1)]
    words = _words([(0.2, "Merhaba"), (1.0, "nasılsın"), (3.3, "İyiyim"), (4.0, "sen"), (5.0, "nasılsın"),
                    (6.05, "ee"), (6.6, "bende"), (7.5, "iyi"), (9.4, "tamam")])
    speakers = assign_speakers(words, turns)
    # 6,05'teki tek kelimelik 0 araya sıkışmış kısa bir parça: komşularına (1) çevrilir.
    # 9,4 hiçbir dönemle örtüşmüyor: en yakın döneme (1) atanır.
    assert speakers == [0, 0, 1, 1, 1, 1, 1, 1, 1]


def test_unknown_words_take_neighbour_speaker():
    words = _words([(0.0, "a"), (10.0, "b"), (20.0, "c")])
    assert assign_speakers(words, [(19.8, 21.0, 2)]) == [2, 2, 2]
    assert assign_speakers(words, []) == [None, None, None]


def test_segment_breaks_at_speaker_change():
    words = _words([(0.0, "Geliyor"), (0.35, "musun"), (0.7, "yarın"), (1.05, "akşam"),
                    (1.4, "Evet,"), (1.75, "gelirim.")])
    plain = segment_words(words, "tr", SegmentRules())
    assert len(plain) == 1 and plain[0].speaker is None
    cues = segment_words(words, "tr", SegmentRules(), speakers=[0, 0, 0, 0, 1, 1])
    assert [c.text for c in cues] == ["Geliyor musun yarın akşam", "Evet, gelirim."]
    assert [c.speaker for c in cues] == [0, 1]


def test_translation_units_split_at_speaker_change():
    cues = [Cue(0.0, 1.0, "Yarın", speaker=0), Cue(1.1, 2.0, "gelir misin", speaker=0),
            Cue(2.1, 3.0, "belki de", speaker=1), Cue(3.1, 4.0, "gelirim.", speaker=1)]
    assert group_units(cues, [c.text for c in cues]) == [[0, 1], [2, 3]]
    for c in cues:
        c.speaker = None
    assert group_units(cues, [c.text for c in cues]) == [[0, 1, 2, 3]]


def test_label_existing_cues_without_resegmenting():
    cues = [Cue(0.0, 2.0, "a b", _words([(0.0, "a"), (1.0, "b")])), Cue(2.5, 4.0, "c", [])]
    assert label_cues(cues, [(0.0, 2.2, 1), (2.4, 4.0, 0)]) == 2
    assert [c.speaker for c in cues] == [1, 0]


def test_project_roundtrip_keeps_speakers(tmp_path):
    project = Project(cues=[Cue(0.0, 1.0, "Selam", speaker=0), Cue(1.0, 2.0, "Merhaba", speaker=1),
                            Cue(2.0, 3.0, "Hmm")], speaker_names=["Ayşe"])
    path = tmp_path / "p.altyazi.json"
    project.save(path)
    loaded = Project.load(path)
    assert [c.speaker for c in loaded.cues] == [0, 1, None]
    assert loaded.speaker_count() == 2
    assert [loaded.speaker_name(s) for s in (0, 1, None)] == ["Ayşe", "Konuşmacı 2", ""]
    assert "speaker" not in loaded.cues[2].to_dict()


def test_speaker_prefixes_styles():
    from otoaltyazi.subtitles import build_entries, speaker_prefixes

    cues = [Cue(0, 1, "Geldin mi?", speaker=0), Cue(1, 2, "Evet.", speaker=1), Cue(2, 3, "Ben de.", speaker=1),
            Cue(3, 4, "Hmm", speaker=None), Cue(4, 5, "Güzel.", speaker=0)]
    project = Project(cues=cues, speaker_names=["Ali"])
    assert speaker_prefixes(cues, "none", project.speaker_name) is None
    assert speaker_prefixes(cues, "dash", project.speaker_name) == ["", "- ", "", "", "- "]
    assert speaker_prefixes(cues, "name", project.speaker_name) == [
        "Ali: ", "Konuşmacı 2: ", "", "", "Ali: "]
    assert speaker_prefixes([Cue(0, 1, "a")], "dash", project.speaker_name) is None
    marks = speaker_prefixes(cues, "dash", project.speaker_name)
    entries = build_entries(cues, ["Did you?", "Yes.", "", "Hmm", "Nice."], marks)
    assert [e[2] for e in entries] == ["Did you?", "- Yes.", "Hmm", "- Nice."]


def test_cli_speaker_options():
    from otoaltyazi import cli, config

    args = cli.build_parser().parse_args(["transcribe", "v.mp4", "--speakers", "--speaker-style", "name"])
    settings = config.Settings()
    cli.apply_overrides(settings, args)
    assert settings.diarize and settings.num_speakers == 0 and settings.speaker_style == "name"
    args = cli.build_parser().parse_args(["speakers", "--project", "p.json", "--speakers", "3"])
    settings = config.Settings()
    cli.apply_overrides(settings, args)
    assert settings.diarize and settings.num_speakers == 3
    assert not config.Settings().diarize


def test_model_download_verifies_hash(tmp_path, monkeypatch):
    import otoaltyazi.diarize as d

    bad = d.ModelFile("x.onnx", "https://example.invalid/x.onnx", "0" * 64, 3, "MIT")

    def fake_retrieve(url, dest):
        Path(dest).write_bytes(b"abc")

    monkeypatch.setattr(d.urllib.request, "urlretrieve", fake_retrieve)
    import pytest

    with pytest.raises(d.DiarizationError):
        d._fetch(bad, tmp_path)
    assert not (tmp_path / "x.onnx").exists()
    good = d.ModelFile("x.onnx", bad.url, hashlib.sha256(b"abc").hexdigest(), 3, "MIT")
    assert d._fetch(good, tmp_path).read_bytes() == b"abc"


def test_line_panel_speaker_choice(qtbot):
    from otoaltyazi.ui.line_panel import LinePanel

    panel = LinePanel()
    qtbot.addWidget(panel)
    details = {"row": 2, "start": 0.0, "end": 1.0, "duration": 1.0, "text": "a", "translation": None,
               "lang": "", "source_lang": "en", "text_cps": 1.0, "trans_cps": 0.0, "max_cps": 20.0,
               "text_issues": [], "trans_issues": [], "unsure": [], "stale": False,
               "speaker": 1, "speakers": ["Ali", "Konuşmacı 2"]}
    panel.show_details(details)
    assert not panel.speaker_combo.isHidden()
    assert panel.speaker_combo.currentData() == 1
    assert panel.speaker_combo.count() == 4  # yok, Ali, Konuşmacı 2, yeni
    with qtbot.waitSignal(panel.speaker_changed) as sig:
        panel.speaker_combo.activated.emit(0)
    assert sig.args == [2, None]
    panel.show_details({**details, "speakers": []})
    assert panel.speaker_combo.isHidden()
