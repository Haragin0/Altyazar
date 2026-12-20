"""Dile özel Whisper modelleri: yerel model indirme, doğrulama, düzeltme ve dile göre seçim."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from otoaltyazi import config, whisper_models
from otoaltyazi.whisper_models import LocalModel, Remote


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def fake_model(monkeypatch):
    blobs = {
        "model.bin": b"weights",
        "config.json": json.dumps({"alignment_heads": [[31, 0]], "lang_ids": [1]}).encode(),
        "tokenizer.json": b"{}",
    }
    files = tuple(Remote("org/repo", "abc123", name, _sha(data)) for name, data in blobs.items())
    model = LocalModel("deneme", "deneme-ct2", "~1 KB", files, alignment_heads=((1, 0), (1, 1)),
                       chunk_length=8, prompts=False)
    monkeypatch.setitem(whisper_models.MODELS, "deneme", model)
    fetched: list[str] = []

    def fetch(remote: Remote, target: Path) -> None:
        fetched.append(remote.filename)
        target.write_bytes(blobs[remote.filename])

    monkeypatch.setattr(whisper_models, "_fetch", fetch)
    return blobs, fetched


def test_ensure_downloads_and_patches_alignment_heads(tmp_path, fake_model):
    _blobs, fetched = fake_model
    assert not whisper_models.is_ready("deneme", tmp_path)
    folder = whisper_models.ensure("deneme", tmp_path)
    assert folder == tmp_path / "whisper" / "deneme-ct2"
    assert sorted(fetched) == ["config.json", "model.bin", "tokenizer.json"]
    data = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    assert data["alignment_heads"] == [[1, 0], [1, 1]]
    assert data["lang_ids"] == [1]  # öteki alanlar korunur
    assert (folder / "config.kaynak.json").is_file()
    assert whisper_models.is_ready("deneme", tmp_path)


def test_ensure_is_noop_when_ready_and_reuses_valid_files(tmp_path, fake_model):
    _blobs, fetched = fake_model
    whisper_models.ensure("deneme", tmp_path)
    fetched.clear()
    whisper_models.ensure("deneme", tmp_path)
    assert fetched == []
    # işaret silinirse yalnızca doğrulanır, geçerli dosyalar yeniden indirilmez
    (tmp_path / "whisper" / "deneme-ct2" / ".hazir").unlink()
    (tmp_path / "whisper" / "deneme-ct2" / "model.bin").write_bytes(b"bozuk")
    whisper_models.ensure("deneme", tmp_path)
    assert fetched == ["model.bin"]


def test_resolve_and_model_options(tmp_path, fake_model):
    assert whisper_models.resolve("large-v3", tmp_path) == "large-v3"
    assert whisper_models.resolve("deneme", tmp_path) == str(tmp_path / "whisper" / "deneme-ct2")
    assert whisper_models.chunk_length("deneme", 30) == 8
    assert whisper_models.chunk_length("deneme", 5) == 5
    assert whisper_models.chunk_length("large-v3", 30) == 30
    assert not whisper_models.allows_prompt("deneme")
    assert whisper_models.allows_prompt("large-v3")


def test_fetch_rejects_wrong_checksum(tmp_path, monkeypatch):
    import huggingface_hub

    def download(repo, filename, revision, local_dir):
        path = Path(local_dir) / filename
        path.write_bytes(b"baska")
        return str(path)

    monkeypatch.setattr(huggingface_hub, "hf_hub_download", download)
    remote = Remote("org/repo", "abc", "model.bin", _sha(b"beklenen"))
    with pytest.raises(RuntimeError, match="doğrulanamadı"):
        whisper_models._fetch(remote, tmp_path / "model.bin")
    assert not (tmp_path / "model.bin").exists()


def test_model_for_language_and_settings_roundtrip():
    s = config.Settings(whisper_model="large-v3")
    assert whisper_models.model_for_language(s, "tr") == "large-v3"
    s.language_models = {"tr": config.TURKISH_WHISPER}
    assert whisper_models.model_for_language(s, "tr") == config.TURKISH_WHISPER
    assert whisper_models.model_for_language(s, "en") == "large-v3"
    assert whisper_models.model_for_language(s, None) == "large-v3"
    back = config.Settings.from_dict(s.to_dict())
    assert back.language_models == {"tr": config.TURKISH_WHISPER}
    assert config.Settings.from_dict({"language_models": "bozuk"}).language_models == {}


def test_local_models_need_batching(fake_model):
    from otoaltyazi.transcribe import needs_batching

    assert needs_batching("deneme") and needs_batching(config.TURKISH_WHISPER)
    assert not needs_batching("large-v3")


def test_pick_model_uses_given_language(monkeypatch):
    from otoaltyazi import pipeline

    bitig = config.TURKISH_WHISPER
    s = config.Settings(whisper_model="large-v3", language_models={"tr": bitig})
    called = []
    monkeypatch.setattr("otoaltyazi.transcribe.detect_language", lambda *a: called.append(a) or ("tr", 0.99))
    assert pipeline._pick_model("x.mkv", s, "tr", lambda *a: None) == (bitig, "tr")
    assert called == []  # dil verildiyse bulunmaz
    assert pipeline._pick_model("x.mkv", s, None, lambda *a: None) == (bitig, "tr")
    assert pipeline._pick_model("x.mkv", s, "en", lambda *a: None) == ("large-v3", "en")
    monkeypatch.setattr("otoaltyazi.transcribe.detect_language", lambda *a: ("tr", 0.3))
    assert pipeline._pick_model("x.mkv", s, None, lambda *a: None) == ("large-v3", None)
    plain = config.Settings(whisper_model="large-v3")
    monkeypatch.setattr("otoaltyazi.transcribe.detect_language", lambda *a: pytest.fail("gereksiz dil bulma"))
    assert pipeline._pick_model("x.mkv", plain, None, lambda *a: None) == ("large-v3", None)


def test_language_model_registry():
    langs = [m.language for m in whisper_models.LANGUAGE_MODELS]
    assert langs == ["tr"]  # şimdilik yalnızca Türkçe sunuluyor
    for info in whisper_models.LANGUAGE_MODELS:
        assert whisper_models.language_model(info.language) is info
        assert info.title and info.subtitle and info.size and info.tooltip
    assert whisper_models.language_model("tr").model == config.TURKISH_WHISPER
    assert whisper_models.language_model("ja") is None and whisper_models.language_model("zh") is None
