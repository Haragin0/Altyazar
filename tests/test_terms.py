"""Sözlük önerisi: aday terimler, çeviriden karşılık, tutarsızlık ve pencere."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from otoaltyazi.models import Cue, Project
from otoaltyazi.terms import suggest_terms


def project_of(lang: str, lines: list[str], translations: list[str] | None = None, tgt: str = "tr",
               tags: list[str] | None = None) -> Project:
    project = Project(language=lang, cues=[Cue(float(i), i + 0.9, t) for i, t in enumerate(lines)])
    if translations is not None:
        track = project.ensure_track(tgt)
        track.texts[:] = translations
        track.sources[:] = lines
    if tags:
        project.media_info = {"tags": tags}
    return project


def by_source(suggestions):
    return {s.source: s for s in suggestions}


EN = [
    "Alright, I talked to Subaru yesterday.",
    "Oh no. Oh no.",
    "Then Subaru left the room.",
    "Alright, we bought a new GPU for Hollow Knight.",
    "It runs Hollow Knight fine, but the GPU is hot.",
    "Nope.",
    "Nope.",
    "I told Subaru about it.",
]
TR = [
    "Tamam, dün Subaru'yla konuştum.",
    "Olamaz. Olamaz.",
    "Sonra Subaru odadan çıktı.",
    "Tamam, Hollow Knight için yeni bir GPU aldık.",
    "Hollow Knight'ı iyi çalıştırıyor ama GPU sıcak.",
    "Hayır.",
    "Hayır.",
    "Subaru'ya bundan bahsettim.",
]


def test_names_acronyms_and_phrases_but_not_sentence_starts():
    found = by_source(suggest_terms(project_of("en", EN, TR), "tr"))
    assert set(found) == {"Subaru", "GPU", "Hollow Knight"}  # "Alright", "Oh", "Nope", "Hollow" yok
    subaru = found["Subaru"]
    assert subaru.count == 3 and subaru.target == "Subaru" and subaru.keep and not subaru.inconsistent
    assert found["Hollow Knight"].target == "Hollow Knight"
    assert subaru.example == 0


def test_known_terms_and_untranslated_projects():
    found = by_source(suggest_terms(project_of("en", EN, TR), "tr", known={"subaru": "Subaru"}))
    assert "Subaru" not in found
    plain = by_source(suggest_terms(project_of("en", EN), "tr"))
    assert plain["Subaru"].target == "Subaru" and plain["Subaru"].keep  # çeviri yok: ad aynen kalır


JA = [
    "スバル、待って！",
    "スバルはどこ？",
    "レムとラムが来た。",
    "スバル君、ありがとう。",
    "レムは強い。",
    "ラムは姉です。",
]
JA_TR = [
    "Subaru, bekle!",
    "Subaru nerede?",
    "Rem ve Ram geldi.",
    "Subaro, teşekkürler.",
    "Rem güçlü.",
    "Ram ablası.",
]


def test_katakana_names_targets_and_spelling_inconsistency():
    found = by_source(suggest_terms(project_of("ja", JA, JA_TR), "tr"))
    subaru = found["スバル"]
    assert subaru.count == 3 and subaru.target == "Subaru" and not subaru.keep
    assert subaru.variants == [("Subaru", 2), ("Subaro", 1)] and subaru.inconsistent
    assert found["レム"].target == "Rem" and found["ラム"].target == "Ram"
    assert not found["レム"].inconsistent  # "Rem" ile "Ram" aynı adın yazımları sayılmaz
    assert list(found)[0] == "スバル"  # tutarsızlar önce
    untranslated = by_source(suggest_terms(project_of("ja", JA), "tr"))
    assert untranslated["スバル"].target == ""  # karşılığı kullanıcı yazar
    # Yalnızca "Rem ve Ram geldi." çevrilmişse iki ad ayırt edilemez: karşılık boş kalır.
    partial = by_source(suggest_terms(project_of("ja", JA, JA_TR[:3] + ["", "", ""]), "tr"))
    assert partial["レム"].target == "" and partial["ラム"].target == ""
    assert partial["スバル"].target == "Subaru"


def test_reading_filters_translated_words_and_resolves_spellings():
    from otoaltyazi.terms import romaji

    assert romaji("フェルト") == "feruto" and romaji("オットー") == "ottoo" and romaji("パック") == "pakku"
    lines = ["フェルト様、お待たせしました", "フェルト様にしては珍しい", "ツラを見せろ", "そのツラは何だ",
             "ラインハルト、来い", "ラインハルトは強い"]
    translations = ["Ferth Efendi, beklettim.", "Felt-sama için sıra dışı.", "Gerçek yüzünü göster.",
                    "Gerçek ne bu surat?", "Linhart-kun, gel.", "Linhart güçlü."]
    found = by_source(suggest_terms(project_of("ja", lines, translations), "tr"))
    felt = found["フェルト"]
    assert felt.target == "Felt" and felt.inconsistent  # "Efendi" okunuşa benzemez; Felt/Ferth aynı ad
    assert set(dict(felt.variants)) == {"Felt", "Ferth"}
    assert found["ツラ"].target == ""  # "Gerçek" bir çeviri, ad değil
    assert found["ラインハルト"].target == "Linhart"  # hitap eki atılır
    assert list(found)[-1] == "ツラ"  # karşılığı bulunamayanlar sonda


def test_german_nouns_are_not_names_and_tags_count():
    lines = ["Der Hund läuft mit der GPU.", "Der Hund schläft.", "Die GPU ist heiß.", "Minecraft macht Spaß.",
             "Wir spielen Minecraft."]
    found = by_source(suggest_terms(project_of("de", lines, tags=["Minecraft", "gaming"]), "tr"))
    assert "Hund" not in found and "GPU" in found
    assert "Minecraft" in found  # etiket transkriptte de geçiyor


# --- Pencere ----------------------------------------------------------------------------------


def test_suggest_dialog_checks_filled_targets(qtbot):
    from otoaltyazi.ui.term_suggest import COL_TARGET, COL_TERM, TermSuggestDialog

    dialog = TermSuggestDialog(project_of("ja", JA, JA_TR), "tr", {})
    qtbot.addWidget(dialog)
    rows = {dialog.table.item(r, COL_TERM).text(): r for r in range(dialog.table.rowCount())}
    assert dialog.selected() == {"スバル": "Subaru", "レム": "Rem", "ラム": "Ram"}
    dialog.table.item(rows["レム"], COL_TERM).setCheckState(Qt.CheckState.Unchecked)
    assert "レム" not in dialog.selected()
    dialog.table.item(rows["レム"], COL_TARGET).setText("Remu")  # yazınca yeniden işaretlenir
    assert dialog.selected()["レム"] == "Remu"


def test_glossary_dialog_adds_chosen_suggestions(qtbot, monkeypatch):
    from otoaltyazi.ui import term_suggest
    from otoaltyazi.ui.glossary_dialog import GlossaryDialog

    project = project_of("ja", JA, JA_TR)
    seen = {}

    class Fake:
        def __init__(self, project, tgt, known, parent=None):
            seen.update(tgt=tgt, known=known)

        def exec(self):
            return QDialog.DialogCode.Accepted

        def selected(self):
            return {"スバル": "Subaru", "エミリア": "Emilia"}

    monkeypatch.setattr(term_suggest, "TermSuggestDialog", Fake)
    dialog = GlossaryDialog({"tr": {"エミリア": "Emilia-tan"}}, ["tr"], "ja", "tr", project=project,
                            other={"tr": {"レム": "Rem"}})
    qtbot.addWidget(dialog)
    assert dialog.suggest_btn.isVisibleTo(dialog)
    dialog._suggest()
    assert seen["tgt"] == "tr" and set(seen["known"]) == {"エミリア", "レム"}
    # Var olan terim ezilmez, yenisi eklenir.
    assert dialog.glossary() == {"tr": {"エミリア": "Emilia-tan", "スバル": "Subaru"}}

    plain = GlossaryDialog({}, ["tr"], "ja", "tr")
    qtbot.addWidget(plain)
    assert not plain.suggest_btn.isVisibleTo(plain)  # proje yoksa öneri yok
