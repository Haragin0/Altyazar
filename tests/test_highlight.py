"""Kelime vurgulu yakılmış altyazı: vurgu zamanları, ASS olayları, dışa aktarma ve ayarlar."""

from __future__ import annotations

import pysubs2
import pytest

from otoaltyazi import cli, config, pipeline, profiles
from otoaltyazi.models import Cue, Project, Word
from otoaltyazi.segment import SegmentRules
from otoaltyazi.subtitles import (BurnStyle, WordMark, build_entries, build_marked_entries, cue_marks,
                                  estimated_marks, write_burn_ass)


def spoken() -> Cue:
    return Cue(1.0, 4.0, "Hello there, my good friend.", [
        Word(1.0, 1.3, " Hello"), Word(1.4, 1.8, " there,"), Word(2.0, 2.2, " my"),
        Word(2.3, 2.6, " good"), Word(2.7, 3.5, " friend.")])


def test_exact_marks_follow_word_timings():
    marks = cue_marks(spoken(), spoken().text, "en", translated=False)
    assert [(m.start, m.a, m.b) for m in marks] == [(1.0, 0, 5), (1.4, 6, 12), (2.0, 13, 15), (2.3, 16, 20),
                                                    (2.7, 21, 28)]
    assert all(m.exact for m in marks)


def test_edited_and_translated_text_is_estimated_within_speech():
    cue = spoken()
    edited = cue_marks(cue, "Hello there, my friend.", "en", translated=False)
    assert len(edited) == 4 and not any(m.exact for m in edited)
    tr = cue_marks(cue, "Merhaba sevgili dostum.", "tr", translated=True)
    assert [m.a for m in tr] == [0, 8, 16]
    assert tr[0].start == 1.0 and tr[-1].start < 3.5  # konuşma 1,0–3,5 sn arasında
    assert tr[1].start == pytest.approx(1.0 + 2.5 * 8 / 24)  # ağırlık: uzunluk + 1


def test_no_space_estimate_uses_phrases():
    marks = estimated_marks("今日はとても良い天気ですね", 0.0, 2.0, "ja")
    assert len(marks) >= 2
    assert marks[0].a == 0 and marks[-1].b == len("今日はとても良い天気ですね")
    assert [m.start for m in marks] == sorted(m.start for m in marks)


def test_marked_entries_match_build_entries():
    cues = [spoken(), Cue(4.2, 5.0, "Bye.", [Word(4.2, 4.6, " Bye.")]), Cue(5.1, 6.0, "Again.")]
    texts = ["Merhaba dostum.", "", "Yine."]
    prefixes = ["", "", "- "]
    entries, marks = build_marked_entries(cues, texts, prefixes, "tr")
    assert entries == build_entries(cues, texts, prefixes)
    assert len(marks) == len(entries) == 2
    assert entries[1][2][marks[1][0].a:marks[1][0].b] == "Yine."  # konuşmacı tiresi vurgulanmaz


def _events(tmp_path, entries, marks, **style):
    rules = SegmentRules()
    rules.max_line_chars = 14
    path = write_burn_ass(tmp_path / "a.ass", entries, "en", rules, 1920, 1080, BurnStyle(**style), marks)
    return [e for e in pysubs2.load(str(path)) if not e.is_comment]


def test_ass_events_highlight_current_word(tmp_path):
    entries, marks = build_marked_entries([spoken()], lang="en")
    events = _events(tmp_path, entries, marks, highlight=True)
    assert [(e.start, e.end) for e in events] == [(1000, 1400), (1400, 2000), (2000, 2300), (2300, 2700),
                                                  (2700, 4000)]
    assert events[0].text == "{\\1c&H28E6FF&}Hello{\\r} there, my\\Ngood friend."
    assert events[3].text == "Hello there, my\\N{\\1c&H28E6FF&}good{\\r} friend."
    assert {e.plaintext for e in events} == {"Hello there, my\ngood friend."}  # kırma hep aynı
    yellow = _events(tmp_path, entries, marks, highlight=True, color="yellow")
    assert "&HFFFFFF&" in yellow[0].text
    plain = _events(tmp_path, entries, marks, highlight=False)
    assert len(plain) == 1 and "{" not in plain[0].text


def test_ass_highlight_keeps_braces_literal_and_leading_pause(tmp_path):
    cue = Cue(0.0, 2.0, "a {b} c", [Word(0.5, 0.7, " a"), Word(0.8, 1.0, " {b}"), Word(1.2, 1.5, " c")])
    entries, marks = build_marked_entries([cue], lang="en")
    events = _events(tmp_path, entries, marks, highlight=True)
    assert (events[0].start, events[0].end, events[0].text) == (0, 500, "a (b) c")  # ilk kelimeden önce vurgusuz
    assert events[2].text == "a {\\1c&H28E6FF&}(b){\\r} c"


def test_marks_out_of_range_are_ignored(tmp_path):
    entries = [(0.0, 1.0, "Tek")]
    events = _events(tmp_path, entries, [[WordMark(0.0, 5, 9)]], highlight=True)
    assert len(events) == 1 and events[0].text == "Tek"


def test_pipeline_burn_entries_and_settings():
    project = Project(language="en", cues=[spoken()])
    project.ensure_track("tr").texts[0] = "Merhaba sevgili dostum."
    settings = config.Settings()
    entries, marks = pipeline.burn_entries(project, settings, "en")
    assert entries[0][2] == spoken().text and marks[0][0].exact
    entries, marks = pipeline.burn_entries(project, settings, "tr")
    assert entries[0][2] == "Merhaba sevgili dostum." and not marks[0][0].exact
    assert BurnStyle.from_settings(config.Settings(burn_highlight=True)).highlight
    vertical = profiles.apply_profile(config.Settings(), "dikey")
    assert vertical.burn_highlight
    assert not profiles.apply_profile(vertical, "youtube").burn_highlight
    args = cli.build_parser().parse_args(["run", "v.mp4", "--highlight-words"])
    settings = config.Settings()
    cli.apply_overrides(settings, args)
    assert settings.burn_highlight


def test_window_checkbox_syncs_setting(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.burn_highlight.setChecked(True)
    window._sync_settings()
    assert window.settings.burn_highlight
    window.burn_highlight.setChecked(False)
    window._sync_settings()
    assert not window.settings.burn_highlight
