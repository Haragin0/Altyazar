from __future__ import annotations

from conftest import words_from

from otoaltyazi.models import Word
from otoaltyazi.segment import SegmentRules, _best_split, cue_issues, join_words, segment_words, wrap_lines

RULES = SegmentRules()


def test_short_sentence_single_cue():
    cues = segment_words(words_from("Hello there, how are you doing today?"), "en", RULES)
    assert len(cues) == 1
    assert cues[0].text == "Hello there, how are you doing today?"


def test_long_text_respects_char_and_duration_limits():
    text = " ".join(["word"] * 120)  # 600 karakter, 36 saniye
    cues = segment_words(words_from(text), "en", RULES)
    assert len(cues) > 5
    for cue in cues:
        assert len(cue.text) <= RULES.max_line_chars * RULES.max_lines
        assert len(cue.words) and cue.words[-1].end - cue.words[0].start <= RULES.max_duration + 1e-6


def test_sentence_end_starts_new_cue():
    words = words_from("This is the first full sentence here. And this is the second one now.")
    cues = segment_words(words, "en", RULES)
    assert [c.text for c in cues] == [
        "This is the first full sentence here.",
        "And this is the second one now.",
    ]


def test_long_pause_splits():
    a = words_from("before the pause", start=0.0)
    b = words_from("after the pause", start=a[-1].end + 2.0)
    cues = segment_words(a + b, "en", RULES)
    assert [c.text for c in cues] == ["before the pause", "after the pause"]


def test_prefers_comma_split():
    text = "We went to the market early in the morning, and then we walked all the way home slowly together"
    cues = segment_words(words_from(text, step=0.2), "en", RULES)
    assert len(cues) == 2
    assert cues[0].text.endswith("morning,")


def test_timings_non_overlapping_and_min_gap():
    words = words_from("One. Two. Three. Four.", step=0.25, gap=0.3)
    rules = SegmentRules(min_sentence_chars=1)
    cues = segment_words(words, "en", rules)
    assert len(cues) == 4
    for prev, nxt in zip(cues, cues[1:]):
        assert prev.end <= nxt.start - rules.min_gap + 1e-6
        assert prev.end > prev.start


def test_min_duration_extended_when_room():
    words = [Word(0.0, 0.3, "Hi.", 0.9), Word(5.0, 5.3, "Bye.", 0.9)]
    cues = segment_words(words, "en", SegmentRules(min_sentence_chars=1))
    assert cues[0].duration >= 1.0


def test_cjk_joins_without_spaces():
    words = [Word(i * 0.2, i * 0.2 + 0.18, ch, 0.9) for i, ch in enumerate("今日はいい天気ですね。")]
    cues = segment_words(words, "ja", RULES)
    assert cues[0].text == "今日はいい天気ですね。"


def test_wrap_balanced_two_lines():
    text = "Bu cümle kesinlikle kırk iki karakterden daha uzun bir cümledir"
    wrapped = wrap_lines(text, 42, 2)
    lines = wrapped.split("\n")
    assert len(lines) == 2
    assert all(len(line) <= 42 for line in lines)
    assert abs(len(lines[0]) - len(lines[1])) <= 12
    assert " ".join(lines) == text


def test_wrap_short_text_untouched():
    assert wrap_lines("Kısa metin", 42, 2) == "Kısa metin"


def test_wrap_overlong_text_never_loses_words():
    text = " ".join(["kelime"] * 30)
    wrapped = wrap_lines(text, 42, 2)
    assert wrapped.replace("\n", " ") == text


def test_wrap_cjk():
    text = "これはとても長い日本語の文章で、二行に分ける必要があります。"
    wrapped = wrap_lines(text, 18, 2, no_space=True)
    assert wrapped.replace("\n", "") == text
    assert len(wrapped.split("\n")) == 2


def test_never_splits_before_suffix_piece():
    # Whisper "Çin'in" kelimesini [" Çin", "'in"] diye verir; aradaki duraklama bölme noktası değildir.
    words = [Word(0.0, 0.4, " Çin", 0.9), Word(1.5, 1.7, "'in", 0.9), Word(1.8, 2.2, " başkenti", 0.9),
             Word(2.3, 2.6, " Pekin.", 0.9)]
    assert [c.text for c in segment_words(words, "tr")] == ["Çin'in başkenti Pekin."]
    ws = [Word(0, 1, " aaaa", 0.9), Word(1, 2, "'nın", 0.9), Word(2, 3, " bbbb.", 0.9)]
    assert _best_split(ws, lambda part: False, 84) == 2


def test_sentence_slightly_too_long_is_split_evenly():
    """Cümleyi bitiren kelime sınırı aşıyorsa tek başına kalmaz; cümle ortadan dengeli bölünür."""
    text = "The quick brown fox jumps over the lazy dog while the farmer watches from his old barn."
    words = words_from(text)
    assert len(join_words(words[:-1])) <= 84 < len(join_words(words))
    cues = segment_words(words, "en")
    assert [c.text for c in cues] == ["The quick brown fox jumps over the lazy dog",
                                      "while the farmer watches from his old barn."]


def test_cue_issues():
    assert cue_issues("Kısa ve rahat.", 2.0, RULES) == []
    issues = cue_issues("x" * 80, 1.0, RULES)
    assert any("okuma hızı" in i for i in issues)
    assert any("kısa süre" in i for i in cue_issues("Merhaba", 0.4, RULES))


def test_row_exactly_at_the_speed_limit_is_fine():
    from otoaltyazi import shorten

    rules = SegmentRules(max_cps=20.0)
    for k in range(400):  # 0,1 saniyelik adımlar ikilik sayılarda tam yazılamaz
        start = k * 0.1
        assert cue_issues("x" * 20, (start + 1.0) - start, rules) == []
        assert shorten.row_budget((start + 1.0) - start, rules) == 20
    assert cue_issues("x" * 41, 2.0, rules) == ["okuma hızı yüksek: 20,5 krk/sn"]
    assert cue_issues("x" * 25, 1.0, rules) == ["okuma hızı yüksek: 25 krk/sn"]
