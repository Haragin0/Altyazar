"""Boşluksuz dillerde ifade sınırından bölme, kinsoku ve cümle sonu çıkarımı."""

from __future__ import annotations

import pytest

from otoaltyazi import phrases
from otoaltyazi.models import Word
from otoaltyazi.segment import SegmentRules, segment_words, wrap_lines

pytest.importorskip("budoux")


def char_words(text: str, start: float = 0.0, step: float = 0.15, pauses: dict[int, float] | None = None) -> list[Word]:
    """Whisper'ın Japonca çıktısı gibi tek karakterlik parçalar; pauses: karakter sırası → öncesindeki ek duraklama."""
    words, t = [], start
    for i, ch in enumerate(text):
        t += (pauses or {}).get(i, 0.0)
        words.append(Word(t, t + step * 0.9, ch, 0.9))
        t += step
    return words


def boundaries(cues) -> list[str]:
    """Ardışık altyazıların birleşim yerleri: 'önceki son 3 | sonraki ilk 3'."""
    return [a.text[-3:] + "|" + b.text[:3] for a, b in zip(cues, cues[1:])]


def test_split_phrases_keeps_words_whole():
    parts = phrases.split_phrases("今日はとても良い天気ですね", "ja")
    assert "".join(parts) == "今日はとても良い天気ですね"
    assert len(parts) >= 3
    assert all("天気" not in p[:-1] or p.startswith(("良い", "天気")) for p in parts)


def test_kinsoku_rules():
    assert not phrases.kinsoku_ok("ちょっと", 1)  # ょ satır başına gelmez
    assert not phrases.kinsoku_ok("すごーい", 2)  # ー satır başına gelmez
    assert not phrases.kinsoku_ok("「はい」", 1)  # 「 satır sonunda kalmaz
    assert phrases.kinsoku_ok("今日は天気", 3)


def test_word_breaks_only_at_phrase_boundaries():
    words = char_words("私はサテラの思いやりを信じている")
    ok = phrases.word_breaks(words, "ja")
    text = "".join(w.text for w in words)
    allowed = {i for i, flag in enumerate(ok) if flag and i}
    # 'サテラ' ve '思いやり' içinden bölünmez
    assert not allowed & {text.index("サテラ") + 1, text.index("サテラ") + 2}
    assert not allowed & set(range(text.index("思いやり") + 1, text.index("思いやり") + 4))
    assert allowed  # ama bölünebilecek yerler var


def test_long_japanese_run_splits_between_phrases():
    # Noktalamasız uzun konuşma: eskiden 36 karakterde, kelimenin ortasından bölünüyordu.
    text = "サテラとボルカニカとレイドが一緒にいるなんて本当に大変なことになったと思うんだけどどうかな"
    cues = segment_words(char_words(text), "ja", SegmentRules())
    assert len(cues) >= 2
    assert "".join(c.text for c in cues) == text
    for joint in boundaries(cues):
        left, right = joint.split("|")
        assert not (left.endswith("サ") and right.startswith("テラ"))
        assert not (left.endswith("ボル") or left.endswith("ボルカ") or left.endswith("レ"))
    for cue in cues:
        assert cue.text[0] not in phrases.NO_LINE_START


def test_old_behaviour_when_disabled():
    text = "サテラとボルカニカとレイドが一緒にいるなんて本当に大変なことになったと思うんだけどどうかな"
    new = segment_words(char_words(text), "ja", SegmentRules())
    old = segment_words(char_words(text), "ja", SegmentRules(phrase_breaks=False))
    assert "".join(c.text for c in old) == text
    assert [c.text for c in old] != [c.text for c in new] or len(old) == 1


def test_sentence_end_inferred_from_pause():
    # 。 yok; "だよ" sonrası 0,6 sn duraklama cümleyi bitirir (duraklama bölme eşiğinin altında).
    first, second = "それは本当に大事なことだよ", "でもまだわからないことがたくさんある"
    words = char_words(first + second, pauses={len(first): 0.6})
    cues = segment_words(words, "ja", SegmentRules())
    assert cues[0].text == first


def test_no_inference_for_short_pause_mid_sentence():
    assert not phrases.likely_sentence_end("それは本当に", 0.3)
    assert phrases.likely_sentence_end("大事なことだよ", 0.5)
    assert phrases.likely_sentence_end("大事な", 1.2)


def test_wrap_japanese_at_phrase_boundary():
    text = "サテラとボルカニカが一緒にいるなんて信じられない"
    wrapped = wrap_lines(text, 13, 2, no_space=True, lang="ja")
    lines = wrapped.split("\n")
    assert "".join(lines) == text and len(lines) == 2
    assert all(len(line) <= 13 for line in lines)
    assert lines[1][0] not in phrases.NO_LINE_START
    assert "ボルカニカ" in wrapped or "ボルカニカ" not in text


def test_wrap_without_lang_keeps_old_behaviour():
    text = "これはとても長い日本語の文章で、二行に分ける必要があります。"
    assert wrap_lines(text, 18, 2, no_space=True) == wrap_lines(text, 18, 2, no_space=True, lang=None)


def test_unsupported_language_falls_back(monkeypatch):
    monkeypatch.setattr(phrases, "_parser", lambda model: None)
    assert phrases.break_offsets("今日はいい天気", "ja") is None
    words = char_words("今日はいい天気")
    assert all(phrases.word_breaks(words, "ja"))


def test_orphan_phrase_start_moves_after_pause():
    # "違うな" + ユ yapışık, sonra 0,6 sn duraklama, sonra "リウス": ユ duraklamanın sonrasına alınır.
    words = char_words("違うなユリウスさん", pauses={4: 0.6})
    fixed = phrases.retime_orphans(words, "ja")
    yu = fixed[3]
    assert yu.text == "ユ" and fixed[4].start - yu.end < 0.1 and yu.start - fixed[2].end >= 0.5
    assert words[3].start < 1.0  # girdi değişmedi
    cues = segment_words(words, "ja", SegmentRules(min_sentence_chars=1))
    assert all(not c.text.startswith("リウス") for c in cues)


def test_word_with_inner_pause_stays_together():
    # "見ての通り全速力だよ" + 1 sn + 思 + 1 sn + "いやりのないやつ": 思 sonraki ifadeye katılır.
    words = char_words("見ての通り全速力だよ思いやりのないやつ", pauses={10: 1.0, 11: 1.0})
    cues = segment_words(words, "ja", SegmentRules(min_sentence_chars=1))
    assert not any(c.text.endswith("思") for c in cues)
    assert any(c.text.startswith("思いやり") for c in cues)
