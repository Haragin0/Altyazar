from __future__ import annotations

from otoaltyazi.checks import foreign_script_share, repeated_phrase, translation_issues

SRC = "The committee will meet again next week to discuss the budget."
GOOD = "Komite bütçeyi görüşmek için gelecek hafta yeniden toplanacak."


def test_good_translation_has_no_issues():
    assert translation_issues(SRC, GOOD, "en", "tr") == []
    assert translation_issues(SRC, "", "en", "tr") == []  # boş satır dağıtımda olağan
    assert translation_issues(SRC, SRC, "en", "en") == []  # aynı dil: çeviri yok


def test_untranslated_line_flagged_but_short_names_allowed():
    assert any("Çevrilmemiş" in i for i in translation_issues(SRC, SRC, "en", "tr"))
    assert translation_issues("YouTube", "YouTube", "en", "tr") == []


def test_repetition_loop_flagged_unless_in_source():
    looped = "Komite toplanacak toplanacak toplanacak toplanacak."
    assert any("tekrarlanıyor" in i for i in translation_issues(SRC, looped, "en", "tr"))
    assert repeated_phrase("bir iki bir iki bir iki üç", "tr") == "bir iki"
    assert translation_issues("No, no, no, no!", "Hayır, hayır, hayır, hayır!", "en", "tr") == []


def test_same_as_previous_row_flagged():
    issues = translation_issues("Second sentence is different.", GOOD, "en", "tr", previous=GOOD, previous_source=SRC)
    assert any("Önceki satır" in i for i in issues)
    assert translation_issues(SRC, GOOD, "en", "tr", previous=GOOD, previous_source=SRC) == []


def test_length_ratio_and_script():
    assert any("çok kısa" in i for i in translation_issues(SRC, "Komite.", "en", "tr"))
    long = GOOD + " " + "Ayrıca başka konular da konuşulacak ve uzun uzun tartışılacak, karar verilecek. " * 2
    assert any("çok uzun" in i for i in translation_issues(SRC, long, "en", "tr"))
    assert any("yazısında değil" in i for i in translation_issues(SRC, "Комитет соберется снова", "en", "tr"))
    assert foreign_script_share("東京で会議があります", "ja") == 0.0
    assert translation_issues("今日はいい天気ですね。", "Bugün hava çok güzel.", "ja", "tr") == []
