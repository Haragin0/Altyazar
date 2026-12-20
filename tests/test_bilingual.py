"""Çift dilli altyazı ve ayrı .ass çıktısı."""

from __future__ import annotations

from pathlib import Path

import pysubs2
import pytest

from otoaltyazi import cli, config, pipeline
from otoaltyazi.models import Cue, Project, Word
from otoaltyazi.segment import SegmentRules
from otoaltyazi.subtitles import (BurnStyle, build_bilingual_entries, write_bilingual_ass,
                                  write_bilingual_text)


def project(tmp_path) -> Project:
    p = Project(media_path=str(tmp_path / "video.mp4"), language="en", cues=[
        Cue(1.0, 3.0, "Hello there, my good friend.", [
            Word(1.0, 1.3, " Hello"), Word(1.4, 1.8, " there,"), Word(2.0, 2.2, " my"),
            Word(2.3, 2.6, " good"), Word(2.7, 2.9, " friend.")]),
        Cue(3.1, 4.0, "How are you?"),
        Cue(6.0, 7.0, "Bye {now}."),
    ])
    p.ensure_track("tr").texts[:] = ["Merhaba dostum, nasılsın?", "", "Hoşça {kal}."]
    return p


def test_bilingual_entries_merge_blank_translation_with_its_original(tmp_path):
    p = project(tmp_path)
    entries = build_bilingual_entries(p.cues, p.translations["tr"].texts, ["- ", "", ""])
    assert entries == [(1.0, 4.0, "- Merhaba dostum, nasılsın?", "Hello there, my good friend. How are you?"),
                       (6.0, 7.0, "Hoşça {kal}.", "Bye {now}.")]


@pytest.mark.parametrize("fmt", ["srt", "vtt"])
def test_bilingual_text_files(tmp_path, fmt):
    p = project(tmp_path)
    entries = build_bilingual_entries(p.cues, p.translations["tr"].texts)
    path = write_bilingual_text(tmp_path / f"a.{fmt}", entries, "tr", "en", SegmentRules(), fmt)
    text = path.read_text(encoding="utf-8-sig")
    assert "<i>Hello there, my good friend. How are you?</i>\nMerhaba dostum, nasılsın?" in text
    assert "<i>Bye (now).</i>\nHoşça (kal)." in text  # süslü parantez etiket sanılmaz


@pytest.mark.parametrize("position", ["bottom", "top"])
def test_bilingual_ass_stacks_original_next_to_translation(tmp_path, position):
    entries = [(0.0, 2.0, "Bir iki üç dört beş altı yedi sekiz dokuz on on bir on iki on üç on dört", "One two"),
               (3.0, 4.0, "Kısa", "Short")]
    path = write_bilingual_ass(tmp_path / "b.ass", entries, "tr", "en", SegmentRules(), 1920, 1080,
                               BurnStyle(position=position))
    subs = pysubs2.load(str(path))
    main, orig = subs.styles["Default"], subs.styles["Orijinal"]
    assert orig.fontsize < main.fontsize
    events = [e for e in subs if not e.is_comment]
    assert [e.style for e in events] == ["Default", "Orijinal", "Default", "Orijinal"]
    two_lines, one_line = events[1], events[3]
    if position == "bottom":
        assert events[0].marginv == 0 and two_lines.marginv > one_line.marginv > main.marginv  # çeviri uzunsa yukarı
    else:
        assert two_lines.marginv == main.marginv and events[0].marginv > main.marginv


def test_export_writes_bilingual_and_ass_files(tmp_path):
    p = project(tmp_path)
    settings = config.Settings(outputs=["srt", "vtt", "ass"], target_langs=["tr"], bilingual=True,
                               output_dir=str(tmp_path / "out"), burn_highlight=True)
    written = {Path(w).name for w in pipeline.export_project(p, settings)}
    assert written == {"video.tr+en.srt", "video.tr+en.vtt", "video.tr+en.ass",
                       "video.en.srt", "video.en.vtt", "video.en.ass"}
    mono = pysubs2.load(str(tmp_path / "out" / "video.en.ass"))
    assert mono.info["PlayResX"] == "1920"  # video yok: varsayılan boyut
    assert sum("\\1c" in e.text for e in mono) == 10  # her kelimeye bir olay: vurgu .ass dosyasında da
    settings.bilingual = False
    settings.include_source_subs = False
    written = {Path(w).name for w in pipeline.export_project(p, settings)}
    assert written == {"video.tr.srt", "video.tr.vtt", "video.tr.ass"}


def test_export_tracks_titles(tmp_path):
    p = project(tmp_path)
    tracks = pipeline.export_tracks(p, config.Settings(target_langs=["tr"], bilingual=True))
    assert [(t.tag, t.title) for t in tracks] == [("tr+en", "Türkçe + İngilizce"), ("en", "İngilizce")]


def test_cli_and_settings():
    args = cli.build_parser().parse_args(["run", "v.mp4", "--outputs", "srt,ass", "--bilingual"])
    settings = config.Settings()
    cli.apply_overrides(settings, args)
    assert settings.outputs == ["srt", "ass"] and settings.bilingual


def test_window_controls(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    window.out_checks["hard"].setChecked(False)
    window.out_checks["ass"].setChecked(True)
    window.bilingual_check.setChecked(True)
    window._sync_settings()
    assert "ass" in window.settings.outputs and window.settings.bilingual
    assert not window.burn_box.isHidden()  # stil .ass için de geçerli
    window.out_checks["ass"].setChecked(False)
    assert window.burn_box.isHidden()
