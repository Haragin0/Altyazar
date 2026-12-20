from __future__ import annotations

import pysubs2

from otoaltyazi import config, languages
from otoaltyazi.models import Cue, Project
from otoaltyazi.segment import SegmentRules
from otoaltyazi.subtitles import BurnStyle, build_entries, write_burn_ass, write_srt, write_vtt

RULES = SegmentRules()


def test_build_entries_merges_empty_into_previous():
    cues = [Cue(0, 2, "a"), Cue(2.1, 4, "b"), Cue(6, 7, "c")]
    entries = build_entries(cues, ["bir", "", "üç"])
    assert entries == [(0.0, 4.0, "bir"), (6.0, 7.0, "üç")]


def test_build_entries_drops_empty_after_gap():
    cues = [Cue(0, 1, "a"), Cue(3, 4, "b")]
    assert build_entries(cues, ["bir", ""]) == [(0.0, 1.0, "bir")]


def test_srt_roundtrip_turkish(tmp_path):
    text = "Çığ düştü, şöyle böyle; ünlü İstanbul ağırlığıyla gölgede kaldı."
    path = write_srt(tmp_path / "a.tr.srt", [(1.0, 4.5, text)], "tr", RULES)
    raw = path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    subs = pysubs2.load(str(path), encoding="utf-8-sig")
    assert len(subs) == 1
    assert subs[0].start == 1000 and subs[0].end == 4500
    assert subs[0].plaintext.replace("\n", " ") == text
    assert "\n" in subs[0].plaintext  # iki satıra sarıldı


def test_vtt(tmp_path):
    path = write_vtt(tmp_path / "a.en.vtt", [(0.5, 2.0, "Hello")], "en", RULES)
    content = path.read_text(encoding="utf-8")
    assert content.startswith("WEBVTT")
    assert "00:00:00.500 --> 00:00:02.000" in content


def test_burn_ass_style(tmp_path):
    path = write_burn_ass(tmp_path / "b.ass", [(0, 1, "Merhaba {dünya}")], "tr", RULES, 1280, 720,
                          BurnStyle(position="top", box=True))
    subs = pysubs2.load(str(path))
    style = subs.styles["Default"]
    assert subs.info["PlayResY"] == "720"
    assert style.alignment == pysubs2.Alignment.TOP_CENTER
    assert style.borderstyle == 3
    assert 30 <= style.fontsize <= 45
    assert "{" not in subs[0].text


def test_burn_ass_cjk_font(tmp_path):
    path = write_burn_ass(tmp_path / "c.ass", [(0, 1, "你好")], "zh", RULES, 1920, 1080)
    assert pysubs2.load(str(path)).styles["Default"].fontname == languages.get("zh").font


def test_project_roundtrip(tmp_path, sample_project, fake_translator):
    from otoaltyazi.translate.base import translate_project

    translate_project(sample_project, "tr", fake_translator)
    path = Project.default_path_for(sample_project.media_path)
    assert path.name == "örnek video.altyazi.json"
    sample_project.save(path)
    loaded = Project.load(path)
    assert [c.text for c in loaded.cues] == [c.text for c in sample_project.cues]
    assert loaded.translations["tr"].texts == sample_project.translations["tr"].texts
    assert loaded.stale_indices("tr") == []


def test_project_edit_operations(sample_project, fake_translator):
    from otoaltyazi.translate.base import translate_project

    translate_project(sample_project, "tr", fake_translator)
    sample_project.merge_with_next(0)
    assert sample_project.cues[0].text == "Hello everyone and welcome to our little channel."
    assert sample_project.cues[0].end == 4.0
    assert len(sample_project.translations["tr"].texts) == 4
    sample_project.delete_cue(3)
    assert len(sample_project.cues) == 3
    assert len(sample_project.translations["tr"].texts) == 3


def test_settings_roundtrip_and_validation():
    s = config.Settings(target_langs=["tr", "de"], engine="deepl", max_line_chars=37)
    config.save_settings(s)
    loaded = config.load_settings()
    assert loaded.target_langs == ["tr", "de"]
    assert loaded.engine == "deepl"
    assert loaded.max_line_chars == 37
    bad = config.Settings.from_dict({"max_line_chars": "çok", "engine": 5, "bilinmeyen": 1})
    assert bad.max_line_chars == 42
    assert bad.engine == "nllb"


def test_languages_lookup():
    assert languages.get("tr").nllb == "tur_Latn"
    assert languages.get("TR").code == "tr"
    assert languages.is_no_space("ja")
    assert not languages.is_no_space("tr")
    deepl_targets = {lang.code for lang in languages.target_languages("deepl")}
    assert "tr" in deepl_targets and "az" not in deepl_targets
    assert "az" in {lang.code for lang in languages.target_languages("nllb")}
    assert languages.same_language("en", "en")
