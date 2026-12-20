from __future__ import annotations

import json

import pytest

from otoaltyazi.bench import (
    AsrScore,
    BenchError,
    RefLine,
    _orthographic_words,
    chrf,
    filter_items,
    format_report,
    format_result,
    load_set,
    normalize,
    read_reference,
    score_asr,
    tokenize,
)
from otoaltyazi.models import Word


def test_normalize_turkish_and_english():
    assert normalize("İstanbul'da IŞIK [Müzik] 1,000 kişi (yaklaşık)!", "tr") == "istanbulda ışık 1000 kişi yaklaşık"
    assert normalize("Don't STOP — it’s ♪ la la ♪ fine.", "en") == "dont stop its fine"
    assert normalize("IŞIK", "en") == "işik"  # Türkçe dışında I → i
    assert tokenize("你好，世界", "zh") == ["你", "好", "世", "界"]


def test_orthographic_words_merges_suffix_pieces():
    words = [Word(1.0, 1.3, " Çin"), Word(1.3, 1.4, "'in"), Word(1.4, 1.8, " başkenti")]
    assert _orthographic_words(words, "tr") == [(" Çin'in", 1.0, 1.4), (" başkenti", 1.4, 1.8)]
    assert len(_orthographic_words([Word(0, 1, "你"), Word(1, 2, "好")], "zh")) == 2


def test_score_asr_counts_errors_and_timing():
    ref = [RefLine(1.0, 2.0, "Çin'in başkenti Pekin."), RefLine(3.0, 4.0, "Bugün hava güzel.")]
    words = [Word(1.1, 1.3, " Çin"), Word(1.3, 1.4, "'in"), Word(1.4, 1.8, " başkenti"), Word(1.8, 2.1, " Pekin."),
             Word(2.9, 3.2, " Bugün"), Word(3.2, 3.5, " hava"), Word(3.5, 3.9, " güzeldi.")]
    score = score_asr(ref, words, "tr")
    assert (score.ref_words, score.sub, score.dele, score.ins) == (6, 1, 0, 0)
    assert score.wer == pytest.approx(1 / 6)
    assert score.char_errors == 2  # "güzel" → "güzeldi"
    assert score.onsets == pytest.approx([0.1, -0.1])
    assert score.ends == pytest.approx([0.1])  # son kelimesi yanlış tanınan satırın sonu ölçülmez
    data = score.to_dict()
    assert (data["onset_median_ms"], data["onset_bias_ms"], data["onset_within_300ms"]) == (100, 0, 1.0)


def test_score_asr_empty_hypothesis():
    score = score_asr([RefLine(0, 1, "Bir iki.")], [], "tr")
    assert (score.dele, score.wer) == (2, 1.0)
    merged = AsrScore()
    merged.merge(score)
    assert merged.ref_words == 2


def test_load_set_resolves_paths_and_validates(tmp_path):
    (tmp_path / "set.json").write_text(json.dumps({"items": [
        {"id": "a-1", "media": "medya/a.wav", "language": "tr", "reference": "ref/a.srt",
         "translations": {"en": "ref/a.en.srt"}},
        {"id": "b-1", "media": "C:/tam/yol.mp4", "language": "en"},
    ]}), encoding="utf-8")
    items = load_set(tmp_path / "set.json")
    assert items[0].media == tmp_path / "medya" / "a.wav"
    assert items[0].translations == {"en": tmp_path / "ref" / "a.en.srt"}
    assert items[1].reference is None and items[1].media.as_posix() == "C:/tam/yol.mp4"
    assert [it.id for it in filter_items(items, ["a"])] == ["a-1"]
    with pytest.raises(BenchError):
        filter_items(items, ["yok"])

    (tmp_path / "bad.json").write_text(json.dumps({"items": [{"id": "x", "media": "m", "language": "??"}]}),
                                       encoding="utf-8")
    with pytest.raises(BenchError, match="dili bilinmiyor"):
        load_set(tmp_path / "bad.json")
    with pytest.raises(BenchError, match="bulunamadı"):
        load_set(tmp_path / "yok.json")


def test_read_reference_srt_and_text(tmp_path):
    srt = tmp_path / "r.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,500\nMerhaba\ndünya.\n\n", encoding="utf-8")
    assert read_reference(srt) == [RefLine(1.0, 2.5, "Merhaba dünya.")]
    txt = tmp_path / "r.txt"
    txt.write_text("Bir.\n\n  İki  üç. \n", encoding="utf-8")
    assert read_reference(txt) == [RefLine(None, None, "Bir."), RefLine(None, None, "İki üç.")]


def test_chrf_sanity():
    assert chrf(["merhaba dünya"], ["merhaba dünya"]) == pytest.approx(100.0)
    assert chrf(["tamamen başka"], ["merhaba dünya"]) < 30


def _result(cache: bool, seconds: float) -> dict:
    return {"label": "deneme", "time": "2026-12-10T00:00:00", "load_seconds": 1.0, "items": [{}],
            "config": {"device": "cuda", "cache": cache},
            "summary": {"asr": {"tr": {"wer": 0.04, "cer": 0.01, "duration": 60.0, "seconds": seconds,
                                       "speed": 60.0 / seconds}},
                        "mt": {"tr-en": {"chrf": 67.4, "chrf_ref": 70.7, "seconds": 4.8}}}}


def test_format_result_and_report():
    text = format_result(_result(False, 1.5))
    assert "%4,0" in text and "40×" in text and "67,4" in text and "70,7" in text
    cached = format_result(_result(True, 0.001))
    assert "önbellek" in cached and "60000×" not in cached
    report = format_report([_result(False, 1.5), _result(True, 0.001)])
    assert report.count("40×") == 1  # önbellekli ölçümün hızı gösterilmez


def test_read_reference_drops_signs_and_credits(tmp_path):
    ass = tmp_path / "a.ass"
    ass.write_text(
        "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding\n"
        "Style: Default,Arial,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n"
        "Style: Top,Arial,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,8,10,10,10,1\n"
        "Style: Signs,Arial,40,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,0,2,10,10,10,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,Merhaba!\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Top,,0,0,0,,Bölüm başlığı\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Signs,,0,0,0,,Dükkân\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\an8}Üstte tabela\n"
        "Dialogue: 0,0:00:01.00,0:00:02.00,Default,,0,0,0,,{\\pos(10,10)\\frz5}Eğik tabela\n"
        "Dialogue: 0,0:00:03.00,0:00:04.00,Default,,0,0,0,,{\\pos(10,10)}Konumlu diyalog\n"
        "Dialogue: 0,0:00:05.00,0:00:06.00,Default,,0,0,0,,Çeviri: Biri\\NRedakte: Öteki\n",
        encoding="utf-8")
    assert [line.text for line in read_reference(ass)] == ["Merhaba!", "Konumlu diyalog"]


def test_score_coverage_counts_missed_loud_and_extra():
    import numpy as np

    from otoaltyazi.bench import line_levels, score_coverage
    from otoaltyazi.models import Cue

    lines = [RefLine(1.0, 2.0, "a"), RefLine(3.0, 4.0, "b"), RefLine(5.0, 6.0, "c"), RefLine(7.0, 8.0, "d")]
    audio = np.zeros(16000 * 9, dtype=np.float32)
    for n, amp in enumerate([0.05, 0.05, 0.05, 0.5]):  # son satır bağırma
        a, b = int(lines[n].start * 16000), int(lines[n].end * 16000)
        audio[a:b] = amp * np.sin(np.arange(b - a) / 5.0)
    levels = line_levels(audio, lines)
    words = [Word(1.2, 1.5, "a"), Word(5.1, 5.4, "c")]
    cues = [Cue(1.15, 1.6, "a"), Cue(5.1, 5.5, "c"), Cue(8.6, 8.9, "hayalet")]
    cov = score_coverage(lines, words, cues, levels)
    assert (cov.lines, cov.missed, cov.loud_lines, cov.loud_missed) == (4, 2, 1, 1)
    assert cov.extra == 1
    data = cov.to_dict()
    assert data["missed_rate"] == 0.5 and data["start_median_ms"] >= 0

    en = score_coverage(lines + [RefLine(3.5, 3.9, "yeah"), RefLine(10.0, 11.0, "a much longer line")],
                        words, cues, None, "en")
    # "b" ve "yeah" örtüşüyor: kısa söz sayılmaz; uzun satır da sayılmaz
    assert (en.short_lines, en.short_missed) == (3, 1)
    assert score_coverage(lines, words, cues, None, "ja").short_lines == 0


def test_score_breaks_finds_mid_word_splits():
    fugashi = pytest.importorskip("fugashi")
    from otoaltyazi.bench import score_breaks
    from otoaltyazi.models import Cue
    from otoaltyazi.segment import SegmentRules

    tagger = fugashi.Tagger()
    bad = [Cue(0, 1, "これはサ"), Cue(1, 2, "テラの話です")]
    good = [Cue(0, 1, "これはサテラの"), Cue(1, 2, "話です")]
    assert score_breaks(bad, tagger, SegmentRules(), "ja").mid_word == 1
    assert score_breaks(good, tagger, SegmentRules(), "ja").mid_word == 0


def test_term_recall_allows_suffixes():
    from otoaltyazi.bench import term_recall

    ref = "Subaru'nun yanında Emilia vardı. Subaru gülümsedi."
    hyp = "Subaru'yla birlikte Emiliya vardı. Subaru güldü."
    assert term_recall(hyp, ref, ["Subaru", "Emilia"]) == (2, 3)


def test_load_set_reads_terms(tmp_path):
    (tmp_path / "v.wav").write_bytes(b"")
    (tmp_path / "set.json").write_text(json.dumps({"items": [
        {"id": "a", "media": "v.wav", "language": "ja", "terms": ["Subaru", " "]}]}), encoding="utf-8")
    assert load_set(tmp_path / "set.json")[0].terms == ["Subaru"]


def test_read_reference_drops_sound_notes(tmp_path):
    from otoaltyazi.bench import read_reference

    srt = tmp_path / "a.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:02,000\n(Laughter)\n\n"
                   "2\n00:00:03,000 --> 00:00:04,000\n(Applause) So, thank you.\n\n"
                   "3\n00:00:05,000 --> 00:00:06,000\n♪ la la ♪\n\n"
                   "4\n00:00:07,000 --> 00:00:08,000\n[MUSIC]\n\n", encoding="utf-8")
    assert [ln.text for ln in read_reference(srt)] == ["So, thank you."]
