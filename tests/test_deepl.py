from __future__ import annotations

import re
from types import SimpleNamespace as NS
from xml.sax.saxutils import unescape

import deepl
import pytest

from otoaltyazi.translate.base import TranslationError
from otoaltyazi.translate.deepl_engine import DeepLTranslator, parse_instructions, parse_tagged


class FakeClient:
    keep_tags = True
    used = 0
    limit = 500_000
    error: Exception | None = None
    reject_extras = False  # model_type / custom_instructions içeren istekleri reddet
    glossary_pairs = [("en", "tr"), ("en", "de")]
    glossaries: list = []  # sunucudaki sözlükler (istemciler arasında ortak)
    created = 0

    def __init__(self, auth_key, **kwargs):
        self.calls: list[tuple] = []

    def get_target_languages(self):
        return [NS(code="TR", supports_formality=False), NS(code="DE", supports_formality=True),
                NS(code="EN-US", supports_formality=False)]

    def get_source_languages(self):
        return [NS(code="EN"), NS(code="DE"), NS(code="TR")]

    def get_usage(self):
        return NS(character=NS(count=self.used, limit=self.limit))

    def list_glossaries(self):
        return list(FakeClient.glossaries)

    def get_glossary_languages(self):
        return [NS(source_lang=s, target_lang=t) for s, t in self.glossary_pairs]

    def create_glossary(self, name, source_lang, target_lang, entries):
        FakeClient.created += 1
        glossary = NS(name=name, glossary_id=f"g{FakeClient.created}", source_lang=source_lang,
                      target_lang=target_lang, entries=dict(entries), ready=True)
        FakeClient.glossaries.append(glossary)
        return glossary

    def delete_glossary(self, glossary):
        FakeClient.glossaries.remove(glossary)

    def translate_text(self, text, **kwargs):
        if self.error:
            raise self.error
        if self.reject_extras and ("model_type" in kwargs or "custom_instructions" in kwargs):
            raise deepl.DeepLException("Bad request, message: Value for 'model_type' not supported.")
        self.calls.append((text, kwargs))
        if isinstance(text, list):
            return [NS(text=f"<{kwargs['target_lang']}> {t}") for t in text]
        if not self.keep_tags:
            plain = unescape(re.sub(r"<[^>]+>", "", text))
            return NS(text=plain)
        marker = f"&lt;{kwargs['target_lang']}&gt; "
        return NS(text=re.sub(r'(<u i="\d+">)', lambda m: m.group(1) + marker, text))


@pytest.fixture
def client(monkeypatch):
    FakeClient.keep_tags = True
    FakeClient.used = 0
    FakeClient.error = None
    FakeClient.reject_extras = False
    FakeClient.glossary_pairs = [("en", "tr"), ("en", "de")]
    FakeClient.glossaries = []
    FakeClient.created = 0
    holder = {}

    def factory(*args, **kwargs):
        holder["c"] = FakeClient(*args, **kwargs)
        return holder["c"]

    monkeypatch.setattr(deepl, "DeepLClient", factory)
    return holder


def test_requires_key():
    with pytest.raises(TranslationError, match="anahtar"):
        DeepLTranslator("")


def test_tagged_block_translation(client):
    tr = DeepLTranslator("k:fx")
    out = tr.translate(["Hello & welcome.", "Second <one>."], "en", "tr")
    assert out == ["<TR> Hello & welcome.", "<TR> Second <one>."]
    text, kwargs = client["c"].calls[0]
    assert kwargs["tag_handling"] == "xml"
    assert kwargs["source_lang"] == "EN"
    assert "&amp;" in text


def test_fallback_when_tags_lost(client):
    FakeClient.keep_tags = False
    tr = DeepLTranslator("k:fx")
    out = tr.translate(["One.", "Two."], "en", "tr")
    assert out == ["<TR> One.", "<TR> Two."]
    assert isinstance(client["c"].calls[-1][0], list)


def test_formality_only_when_supported(client):
    tr = DeepLTranslator("k:fx", formality="more")
    tr.translate(["Hi."], "en", "de")
    assert client["c"].calls[-1][1]["formality"] == "prefer_more"
    tr.translate(["Hi."], "en", "tr")
    assert "formality" not in client["c"].calls[-1][1]


def test_unsupported_language(client):
    tr = DeepLTranslator("k:fx")
    with pytest.raises(TranslationError, match="NLLB"):
        tr.translate(["Hi."], "en", "az")


def test_quota_check(client):
    FakeClient.used = 499_990
    tr = DeepLTranslator("k:fx")
    with pytest.raises(TranslationError, match="kotası yetersiz"):
        tr.translate(["Bu metin on karakterden uzun."], "en", "tr")


def test_error_messages(client):
    FakeClient.error = deepl.AuthorizationException("bad")
    tr = DeepLTranslator("k:fx")
    with pytest.raises(TranslationError, match="geçersiz"):
        tr.translate(["Hi."], "en", "tr")


def test_blocks_split_large_input(client):
    tr = DeepLTranslator("k:fx", block_units=2)
    out = tr.translate(["a.", "b.", "c."], "en", "tr")
    assert len(out) == 3
    assert len(client["c"].calls) == 2


def test_model_type_instructions_and_context_sent(client):
    tr = DeepLTranslator("k:fx", instructions=["Kısa ve doğal yaz.", "  "])
    tr.configure(context="Video: Kubernetes eğitimi")
    tr.translate(["Hi."], "en", "tr")
    kwargs = client["c"].calls[-1][1]
    assert kwargs["model_type"] == "prefer_quality_optimized"
    assert kwargs["custom_instructions"] == ["Kısa ve doğal yaz."]
    assert kwargs["context"] == "Video: Kubernetes eğitimi"
    assert parse_instructions("Bir\n\n  iki   üç \n" + "x\n" * 20) == ["Bir", "iki üç"] + ["x"] * 8


def test_rejected_extras_fall_back_to_classic(client):
    FakeClient.reject_extras = True
    tr = DeepLTranslator("k:fx", instructions=["Kısa yaz."])
    key_before = tr.cache_key("en", "tr")
    assert tr.translate(["One."], "en", "tr") == ["<TR> One."]
    assert "model_type" not in client["c"].calls[-1][1]
    assert tr.model_id == "deepl|klasik"
    assert tr.cache_key("en", "tr") != key_before  # klasik modelin çevirisi ayrı saklanır
    tr.translate(["Two."], "en", "tr")  # artık hiç denenmez
    assert "model_type" not in client["c"].calls[-1][1]


def test_other_errors_are_not_hidden_by_fallback(client):
    FakeClient.error = deepl.QuotaExceededException("quota")
    tr = DeepLTranslator("k:fx")
    with pytest.raises(TranslationError, match="kotası doldu"):
        tr.translate(["Hi."], "en", "tr")


def test_glossary_created_once_and_reused(client):
    glossary = {"tr": {"cluster": "küme", " ": "boş"}}
    tr = DeepLTranslator("k:fx")
    tr.configure(glossary=glossary)
    tr.translate(["The cluster."], "en", "tr")
    tr.translate(["Another cluster."], "en", "tr")
    assert FakeClient.created == 1
    used = client["c"].calls[-1][1]["glossary"]
    assert used.entries == {"cluster": "küme"} and (used.source_lang, used.target_lang) == ("EN", "TR")
    tr.translate(["Hallo."], "en", "de")  # Almanca için sözlük girilmemiş
    assert "glossary" not in client["c"].calls[-1][1]

    # Aynı girdilerle yeni bir oturum sunucudaki sözlüğü yeniden kullanır.
    other = DeepLTranslator("k:fx")
    other.configure(glossary=glossary)
    other.translate(["The cluster."], "en", "tr")
    assert FakeClient.created == 1

    # Girdiler değişince eski sözlük silinir, yenisi oluşturulur; önbellek anahtarı da değişir.
    key_before = other.cache_key("en", "tr")
    other.configure(glossary={"tr": {"cluster": "kümelenme"}})
    assert other.cache_key("en", "tr") != key_before
    other.translate(["The cluster."], "en", "tr")
    assert FakeClient.created == 2
    assert [g.entries for g in FakeClient.glossaries] == [{"cluster": "kümelenme"}]


def test_glossary_skipped_when_pair_unsupported(client):
    FakeClient.glossary_pairs = [("en", "de")]
    tr = DeepLTranslator("k:fx")
    tr.configure(glossary={"tr": {"cluster": "küme"}})
    assert tr.translate(["The cluster."], "en", "tr") == ["<TR> The cluster."]
    assert "glossary" not in client["c"].calls[-1][1]
    assert FakeClient.created == 0


def test_parse_tagged():
    assert parse_tagged('<u i="0">Bir</u> <u i="1">İki  üç</u>', 2) == ["Bir", "İki üç"]
    assert parse_tagged('<u i="0">Bir</u>', 2) is None
    assert parse_tagged('<u i="0">Bir', 1) is None
    assert parse_tagged('<u i="0">a</u><u i="0">b</u>', 1) is None
