from __future__ import annotations

from otoaltyazi.models import Cue
from otoaltyazi.translate.base import (
    CachedTranslator,
    TranslationCache,
    distribute,
    group_units,
    split_sentences,
    translate_project,
    unit_text,
)


def test_group_units_until_sentence_end(sample_project):
    texts = [c.text for c in sample_project.cues]
    units = group_units(sample_project.cues, texts)
    assert units == [[0, 1], [2], [3, 4]]


def test_group_units_splits_on_long_gap():
    cues = [Cue(0, 1, "no ending here"), Cue(5, 6, "still no ending")]
    assert group_units(cues, [c.text for c in cues]) == [[0], [1]]


def test_group_units_respects_max_chars():
    cues = [Cue(i, i + 0.9, "a" * 100) for i in range(5)]
    units = group_units(cues, [c.text for c in cues], max_chars=250)
    assert all(len(u) <= 2 for u in units)
    assert sum(units, []) == list(range(5))


def test_unit_text_skips_empty():
    assert unit_text(["a", " ", "b"], [0, 1, 2], False) == "a b"
    assert unit_text(["今日", "は"], [0, 1], True) == "今日は"


def test_distribute_keeps_count_and_words():
    translation = "Herkese merhaba ve küçük kanalımıza hoş geldiniz."
    parts = distribute(translation, [26, 22])
    assert len(parts) == 2
    assert " ".join(parts) == translation
    assert all(parts)


def test_distribute_prefers_punctuation():
    parts = distribute("Merhaba dünya, bugün hava çok güzel ve sıcak", [14, 30])
    assert parts[0] == "Merhaba dünya,"


def test_distribute_more_lines_than_words():
    parts = distribute("Tamam", [5, 5, 5])
    assert len(parts) == 3
    assert "".join(parts) == "Tamam"


def test_distribute_single_and_empty():
    assert distribute("  metin  ", [3]) == ["metin"]
    assert distribute("", [3, 4]) == ["", ""]


def test_distribute_cjk():
    parts = distribute("今日はいい天気ですね。", [5, 5], no_space=True)
    assert "".join(parts) == "今日はいい天気ですね。"
    assert len(parts) == 2


def test_split_sentences():
    assert split_sentences("Bir. İki! Üç?") == ["Bir.", "İki!", "Üç?"]
    assert split_sentences("今日は。明日も。", no_space=True) == ["今日は。", "明日も。"]
    assert split_sentences("  ") == []


def test_translate_project_fills_track(sample_project, fake_translator):
    count = translate_project(sample_project, "tr", fake_translator)
    assert count == 3
    track = sample_project.translations["tr"]
    assert len(track.texts) == len(sample_project.cues)
    assert all(t for t in track.texts)
    assert track.texts[2] == "[tr] TODAY WE TALK ABOUT CATS."
    joined = " ".join(track.texts[:2])
    assert joined == "[tr] HELLO EVERYONE AND WELCOME TO OUR LITTLE CHANNEL."
    assert sample_project.stale_indices("tr") == []


def test_translate_project_only_stale_units(sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    sample_project.cues[2].text = "Today we talk about dogs."
    assert sample_project.stale_indices("tr") == [2]
    count = translate_project(sample_project, "tr", fake_translator)
    assert count == 1
    assert fake_translator.calls[-1] == ["Today we talk about dogs."]
    assert "DOGS" in sample_project.translations["tr"].texts[2]


def test_translate_project_force(sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    assert translate_project(sample_project, "tr", fake_translator, force=True) == 3


def test_cached_translator(tmp_path, fake_translator):
    cache = TranslationCache(tmp_path / "c.sqlite")
    cached = CachedTranslator(fake_translator, cache)
    first = cached.translate(["Hello.", "World.", "Hello."], "en", "tr")
    assert first == ["[tr] HELLO.", "[tr] WORLD.", "[tr] HELLO."]
    assert fake_translator.calls == [["Hello.", "World."]]
    second = cached.translate(["World.", "New."], "en", "tr")
    assert second == ["[tr] WORLD.", "[tr] NEW."]
    assert fake_translator.calls[-1] == ["New."]
    # Farklı hedef dil ayrı önbellek kaydıdır.
    cached.translate(["Hello."], "en", "de")
    assert fake_translator.calls[-1] == ["Hello."]
    cache.close()


def test_cached_translator_uses_engine_cache_key(tmp_path, fake_translator):
    """Bağlam/sözlük gibi seçenekler değişince önbellekteki eski çeviri kullanılmaz."""
    fake_translator.option = "a"
    fake_translator.cache_key = lambda src, tgt: f"sahte|{fake_translator.option}"
    fake_translator.configure = lambda **kw: setattr(fake_translator, "option", kw["option"])
    cache = TranslationCache(tmp_path / "c.sqlite")
    cached = CachedTranslator(fake_translator, cache)
    cached.translate(["Hello."], "en", "tr")
    cached.translate(["Hello."], "en", "tr")
    assert len(fake_translator.calls) == 1
    cached.configure(option="b")  # motorun configure'una iletilir
    cached.translate(["Hello."], "en", "tr")
    assert len(fake_translator.calls) == 2
    cache.close()


def _ja_cues(spec):
    """spec: [(başlangıç, konuşma bitişi, metin)]; altyazı sonu konuşmadan 0,3 sn sonra (ekranda kalma payı)."""
    from otoaltyazi.models import Word

    return [Cue(a, b + 0.3, t, [Word(a, b, t, 0.9)]) for a, b, t in spec]


def test_group_units_infers_japanese_sentence_end():
    cues = _ja_cues([(0.0, 1.5, "それは大事なことだよ"), (2.1, 3.5, "でもまだわからない"), (3.7, 5.0, "ことがたくさんある")])
    texts = [c.text for c in cues]
    assert group_units(cues, texts) == [[0, 1, 2]]  # eski davranış: noktalama yok, tek birim
    # だよ + 0,6 sn duraklama cümleyi bitirir; ない + 0,2 sn bitirmez
    assert group_units(cues, texts, lang="ja") == [[0], [1, 2]]


def test_unit_text_marks_japanese_pauses():
    cues = _ja_cues([(0.0, 1.0, "サテラが"), (1.5, 2.5, "来たんだ"), (2.6, 3.0, "けど")])
    texts = [c.text for c in cues]
    assert unit_text(texts, [0, 1, 2], True) == "サテラが来たんだけど"
    assert unit_text(texts, [0, 1, 2], True, cues, "ja") == "サテラが、来たんだけど"


def test_distribute_japanese_target_at_phrases():
    import pytest

    pytest.importorskip("budoux")
    text = "サテラとボルカニカが一緒にいるなんて信じられない"
    parts = distribute(text, [10, 10], no_space=True, lang="ja")
    assert "".join(parts) == text and len(parts) == 2
    assert not (parts[0].endswith(("ボル", "ボルカ", "サ")) or parts[1].startswith(("カニカ", "テラ")))


def test_translate_project_phrase_aware_switch(fake_translator):
    from otoaltyazi.models import Project

    cues = _ja_cues([(0.0, 1.5, "それは大事なことだよ"), (2.1, 3.5, "でもまだわからない")])
    project = Project(language="ja", cues=cues)
    assert translate_project(project, "en", fake_translator, force=True) == 2
    assert translate_project(project, "en", fake_translator, force=True, phrase_aware=False) == 1
