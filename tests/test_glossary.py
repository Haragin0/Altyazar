from __future__ import annotations

import pytest

from otoaltyazi import config, pipeline
from otoaltyazi import transcribe as transcribe_module
from otoaltyazi.download import load_media_info, media_info_path, save_media_info, summarize_info
from otoaltyazi.glossary import (
    build_hotwords,
    clean_entries,
    contains_term,
    media_context,
    media_terms,
    missing_terms,
    source_terms,
)
from otoaltyazi.models import Cue, Project, TranslationTrack, Word


def test_contains_term_allows_suffixes_but_not_word_middles():
    assert contains_term("Kubernetes'in mimarisi", "kubernetes", "tr")
    assert contains_term("ISPARTA'da yaşıyor", "Isparta", "tr")  # Türkçe I → ı
    assert contains_term("İSTANBUL'a gitti", "istanbul", "tr")
    assert contains_term("Three clusters", "cluster", "en")
    assert not contains_term("A subcluster", "cluster", "en")
    assert contains_term("我喜欢北京", "北京", "zh")  # boşluksuz dil
    assert not contains_term("metin", "", "tr")


def test_missing_terms_reports_only_unused_translations():
    entries = {"cluster": "küme", "pod": "pod", "Kubernetes": "Kubernetes"}
    source = "We deploy pods to the cluster."
    assert missing_terms(source, "Podları kümeye dağıtıyoruz.", entries, "en", "tr") == []
    assert missing_terms(source, "Podları cluster'a dağıtıyoruz.", entries, "en", "tr") == [("cluster", "küme")]
    assert missing_terms(source, "", entries, "en", "tr") == []  # henüz çevrilmemiş


def test_clean_entries():
    assert clean_entries({" cluster ": " küme ", "Cluster": "x", "": "y", "pod": " ", "a\tb": "c"}) == {
        "cluster": "küme", "a b": "c"}


def test_build_hotwords_combines_and_limits():
    info = {"title": "Kubernetes Eğitimi: Pod ve Cluster",
            "tags": ["kubernetes", "devops", "k8s", "Pod ve Cluster", "ab"]}
    assert media_terms(info) == ["Kubernetes Eğitimi: Pod ve Cluster", "devops", "k8s"]
    hot = build_hotwords("Atatürk", ["Kubernetes", "atatürk"], info)
    assert hot == "Atatürk, Kubernetes, Kubernetes Eğitimi: Pod ve Cluster, devops, k8s"
    assert build_hotwords("", ["a" * 200, "b" * 200]) == "a" * 200
    assert len(build_hotwords("x" * 500)) == 300
    assert build_hotwords("  ") == ""


def test_media_context_drops_links():
    info = {"title": "Başlık", "description": "Açıklama satırı.\n\nAbone ol: https://example.com/abc\n"}
    assert media_context(info) == "Başlık\nAçıklama satırı.\nAbone ol:"
    assert media_context({}) == ""


def test_source_terms_unique_across_languages():
    glossary = {"tr": {"cluster": "küme", "Pod": "pod"}, "de": {"Cluster": "Cluster"}}
    assert source_terms(glossary) == ["cluster", "Pod"]


def test_media_info_sidecar(tmp_path):
    media = tmp_path / "video [abc].mp4"
    media.write_bytes(b"")
    assert load_media_info(media) == {}
    info = summarize_info({"title": " Başlık ", "description": "d" * 9000, "tags": ["a", "b"], "chapters": [
        {"title": "Giriş"}, {"title": ""}], "uploader": "Kanal", "webpage_url": "https://x/y", "view_count": 5})
    assert info == {"title": "Başlık", "description": "d" * 5000, "tags": ["a", "b"], "chapters": ["Giriş"],
                    "uploader": "Kanal", "url": "https://x/y"}
    save_media_info(media, info)
    assert media_info_path(media).name == "video [abc].mp4.bilgi.json"
    assert load_media_info(media) == info
    media_info_path(media).write_text("bozuk", encoding="utf-8")
    assert load_media_info(media) == {}


def test_transcribe_media_uses_glossary_and_media_info(tmp_path, monkeypatch):
    media = tmp_path / "video.mp4"
    media.write_bytes(b"")
    save_media_info(media, {"title": "Kubernetes 101", "tags": ["devops"], "url": "https://example.com/v"})
    captured: dict = {}

    def fake_transcribe(media_path, **kwargs):
        captured.update(kwargs)
        words = [Word(0.0, 0.4, " Hello", 0.9), Word(0.5, 1.0, " cluster.", 0.9)]
        return transcribe_module.TranscriptResult("en", 1.0, 2.0, words, "sahte")

    monkeypatch.setattr(transcribe_module, "transcribe", fake_transcribe)
    previous = Project(glossary={"tr": {"cluster": "küme"}})
    settings = config.Settings(hotwords="Atatürk")
    project = pipeline.transcribe_media(media, settings, previous=previous)
    assert captured["hotwords"] == "Atatürk, cluster, Kubernetes 101, devops"
    assert project.glossary == {"tr": {"cluster": "küme"}}
    assert project.media_info["title"] == "Kubernetes 101"
    assert project.source_url == "https://example.com/v"
    assert [c.text for c in project.cues] == ["Hello cluster."]

    settings.use_media_info = False  # video bilgisi ipucu olmasın; sözlük terimleri yine kullanılır
    pipeline.transcribe_media(media, settings, previous=previous)
    assert captured["hotwords"] == "Atatürk, cluster"


def test_load_previous_tolerates_missing_and_broken(tmp_path):
    assert pipeline.load_previous(None) is None
    assert pipeline.load_previous(tmp_path / "yok.altyazi.json") is None
    broken = tmp_path / "bozuk.altyazi.json"
    broken.write_text("{", encoding="utf-8")
    assert pipeline.load_previous(broken) is None


def test_project_roundtrip_keeps_glossary_and_media_info(tmp_path):
    project = Project(language="en", cues=[Cue(0, 1, "The cluster is up.")],
                      media_info={"title": "T"}, glossary={"tr": {"cluster": "küme"}, "de": {}})
    path = tmp_path / "p.altyazi.json"
    project.save(path)
    loaded = Project.load(path)
    assert loaded.media_info == {"title": "T"}
    assert loaded.glossary == {"tr": {"cluster": "küme"}}  # boş diller yazılmaz


def test_mark_terms_for_retranslation():
    project = Project(language="en", cues=[Cue(0, 1, "The cluster is up."), Cue(1, 2, "Pods run."),
                                           Cue(2, 3, "Not translated cluster.")])
    project.translations["tr"] = TranslationTrack("sahte", ["Küme ayakta.", "Podlar çalışıyor.", ""],
                                                  ["The cluster is up.", "Pods run.", ""])
    assert project.stale_indices("tr") == [2]
    assert project.mark_terms_for_retranslation("tr", ["Cluster"]) == 1  # çevrilmemiş satır sayılmaz
    assert project.stale_indices("tr") == [0, 2]
    assert project.mark_terms_for_retranslation("de", ["cluster"]) == 0  # o dilde çeviri yok


def test_shared_glossary_roundtrip_and_merge(tmp_path):
    from otoaltyazi.glossary import import_glossary, load_shared, merged, save_shared

    path = tmp_path / "ortak.json"
    assert load_shared(path) == {}
    save_shared({"tr": {"スバル": "Subaru", " ": "x"}, "xx-bilinmez": {"a": "b"}}, path)
    assert load_shared(path) == {"tr": {"スバル": "Subaru"}}
    project = {"tr": {"すばる": "Sübaru", "エミリア": "Emilia"}, "en": {"レム": "Rem"}}
    out = merged(project, {"tr": {"スバル": "Subaru", "エミリア": "Emiliya"}})
    assert out["tr"] == {"スバル": "Subaru", "すばる": "Sübaru", "エミリア": "Emilia"}  # proje önceliklidir
    assert out["en"] == {"レム": "Rem"}
    path.write_text("{bozuk", encoding="utf-8")
    assert load_shared(path) == {}

    text = tmp_path / "liste.tsv"
    text.write_text("# yorum\nスバル\tSubaru\nエミリア,Emilia\n\n", encoding="utf-8")
    assert import_glossary(text) == {"*": {"スバル": "Subaru", "エミリア": "Emilia"}}
    js = tmp_path / "s.json"
    js.write_text('{"tr": {"レム": "Rem"}}', encoding="utf-8")
    assert import_glossary(js) == {"tr": {"レム": "Rem"}}


def test_sample_rezero_glossary_is_valid():
    from pathlib import Path

    from otoaltyazi.glossary import import_glossary

    data = import_glossary(Path(__file__).parents[1] / "ornekler" / "sozluk-rezero.json")
    assert data["tr"]["スバル"] == "Subaru" and data["en"]["魔女教"] == "Witch Cult"


def test_import_reads_excel_files(tmp_path):
    from otoaltyazi.glossary import import_glossary

    path = tmp_path / "liste.csv"
    rows = "ship;gemi\ncity;şehir\n\"Hello; you\";\"Merhaba; sen\"\n"
    for encoding in ("cp1254", "utf-8-sig", "utf-16"):  # Türkçe Excel'in üç kaydetme biçimi
        path.write_text(rows, encoding=encoding)
        assert import_glossary(path) == {"*": {"ship": "gemi", "city": "şehir", "Hello; you": "Merhaba; sen"}}
    path.write_text('"Hello, you","Merhaba, sen"\nMr.,Bay, Bayan\nx,y; z\n', encoding="utf-8")
    assert import_glossary(path)["*"] == {"Hello, you": "Merhaba, sen", "Mr.": "Bay, Bayan", "x": "y; z"}
    path.write_text("{bozuk", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON dosyası bozuk"):
        import_glossary(path)
