from __future__ import annotations

import pytest

from otoaltyazi.models import Cue, Project, Word


@pytest.fixture(scope="session", autouse=True)
def fusion_style():
    """Uygulama Fusion stiliyle açılır (tema pencerelerden önce uygulanır); testler de öyle çalışsın.

    Windows stiliyle oluşturulmuş bir sihirbaz varken Fusion'a geçip stil sayfasını değiştirmek Qt'yi çökertir.
    """
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    yield


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Ayar, önbellek ve log dosyaları gerçek kullanıcı klasörlerine yazılmasın."""
    home = tmp_path / "ev"
    monkeypatch.setenv("OTOALTYAZI_HOME", str(home))
    monkeypatch.delenv("DEEPL_AUTH_KEY", raising=False)
    return home


def words_from(text: str, start: float = 0.0, step: float = 0.3, gap: float = 0.0) -> list[Word]:
    out = []
    t = start
    for w in text.split():
        out.append(Word(t, t + step - 0.02, " " + w, 0.95))  # Whisper kelimeleri boşlukla başlar
        t += step + gap
    return out


@pytest.fixture
def sample_project(tmp_path) -> Project:
    media = tmp_path / "örnek video.mp4"
    media.write_bytes(b"")
    cues = [
        Cue(0.0, 2.0, "Hello everyone and welcome"),
        Cue(2.1, 4.0, "to our little channel."),
        Cue(4.5, 6.0, "Today we talk about cats."),
        Cue(9.0, 11.0, "They are great"),
        Cue(11.1, 12.5, "companions for people."),
    ]
    return Project(media_path=str(media), source_url="", language="en", duration=13.0,
                   whisper_model="tiny", cues=cues)


class FakeTranslator:
    """Her birimi '[tgt] metin' biçiminde 'çeviren' sahte motor."""

    name = "sahte"
    model_id = "sahte-1"

    def __init__(self):
        self.calls: list[list[str]] = []

    def translate(self, texts, src, tgt, progress=None):
        self.calls.append(list(texts))
        if progress:
            progress(1.0)
        return [f"[{tgt}] {t.upper()}" for t in texts]


@pytest.fixture
def fake_translator() -> FakeTranslator:
    return FakeTranslator()
