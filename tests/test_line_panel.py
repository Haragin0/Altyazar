from __future__ import annotations

import pytest

from otoaltyazi import config, pipeline
from otoaltyazi.translate.base import translate_project, translation_alternatives
from otoaltyazi.ui.cue_table import COL_TEXT, CueTableModel
from otoaltyazi.ui.line_panel import LinePanel


class AltTranslator:
    """Alternatif üretebilen sahte motor."""

    name = "sahte"
    model_id = "sahte-1"

    def __init__(self):
        self.calls = []

    def translate(self, texts, src, tgt, progress=None):
        return [f"[{tgt}] {t}" for t in texts]

    def alternatives(self, text, src, tgt, count=3, before=(), after=()):
        self.calls.append((text, list(before), list(after)))
        return [f"seçenek {k} {text}" for k in range(count)] + ["seçenek 0 " + text]  # tekrar elenir


def test_alternatives_cover_whole_unit(sample_project, fake_translator):
    translator = AltTranslator()
    result = translation_alternatives(sample_project, 1, "tr", translator, count=2)
    # 1. ve 2. satır tek cümle: birim ikisini birlikte kapsar ve seçenek satırlara dağıtılır
    assert result["unit"] == [0, 1]
    assert result["source"] == "Hello everyone and welcome to our little channel."
    assert [o["text"].split()[1] for o in result["options"]] == ["0", "1"]
    rows = result["options"][0]["rows"]
    assert set(rows) == {0, 1} and all(rows.values())
    assert translator.calls[0][1] == [] and translator.calls[0][2][0] == "Today we talk about cats."
    # Alternatif üretemeyen motor: tek, taze çeviri
    plain = translation_alternatives(sample_project, 2, "tr", fake_translator)
    assert [o["text"] for o in plain["options"]] == ["[tr] TODAY WE TALK ABOUT CATS."]


def test_line_alternatives_pipeline(monkeypatch, sample_project):
    import otoaltyazi.translate as translate

    monkeypatch.setattr(translate, "make_translator", lambda settings, cached=True: AltTranslator())
    result = pipeline.line_alternatives(sample_project, 3, "tr", config.Settings(), count=1)
    assert result["lang"] == "tr" and result["engine"] == "sahte" and result["unit"] == [3, 4]
    assert len(result["options"]) == 1


def test_model_details_and_apply(sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    details = model.row_details(2)
    assert details["text_cps"] == pytest.approx(len("Today we talk about cats.") / 1.5)
    assert details["translation"] and not details["stale"]
    edited = []
    model.edited.connect(lambda: edited.append(1))
    assert model.apply_translation("tr", {0: "Herkese merhaba ve", 1: "kanalımıza hoş geldiniz."})
    assert sample_project.translations["tr"].texts[:2] == ["Herkese merhaba ve", "kanalımıza hoş geldiniz."]
    assert edited and not model.apply_translation("tr", {0: "Herkese merhaba ve"})
    model.setData(model.index(0, COL_TEXT), "Hello all and welcome")
    assert model.row_details(0)["stale"]
    assert model.row_details(99) is None


def test_panel_shows_details_and_emits_choice(qtbot, sample_project, fake_translator):
    translate_project(sample_project, "tr", fake_translator)
    model = CueTableModel()
    model.set_project(sample_project)
    model.set_language("tr")
    panel = LinePanel()
    qtbot.addWidget(panel)
    panel.show_details(None)
    assert not panel.retranslate_btn.isEnabled()
    panel.show_details(model.row_details(1))
    assert panel.retranslate_btn.isEnabled() and "Satır 2" in panel.title.text()
    with qtbot.waitSignal(panel.alternatives_requested) as req:
        panel.alternatives_btn.click()
    assert req.args == [1]

    result = translation_alternatives(sample_project, 1, "tr", AltTranslator(), count=3)
    result["lang"] = "tr"
    panel.show_alternatives(result, {0: sample_project.cues[0].text, 1: sample_project.cues[1].text})
    assert panel.options.count() == 3 and panel.apply_btn.isEnabled()
    panel.show_details(model.row_details(0))  # aynı birim: seçenekler kalır
    assert panel.options.count() == 3
    panel.options.setCurrentRow(2)
    with qtbot.waitSignal(panel.option_chosen) as chosen:
        panel.apply_btn.click()
    assert chosen.args[0]["lang"] == "tr" and set(chosen.args[0]["rows"]) == {0, 1}
    panel.show_details(model.row_details(3))  # başka birim: seçenekler temizlenir
    assert panel.options.count() == 0


def test_main_window_line_retranslate(qtbot, monkeypatch, sample_project, fake_translator, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    translate_project(sample_project, "tr", fake_translator)
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    window._on_timeline_cue(2)
    assert window.line_panel.details["row"] == 2

    started = {}

    def fake_start(args, on_result, label):
        started["args"], started["done"] = args, on_result
        return True

    monkeypatch.setattr(window, "_engine_ready", lambda *a: True)
    monkeypatch.setattr(window, "_start", fake_start)
    assert window._step_line(2, retranslate=True)
    args = started["args"]
    assert args[0] == "alternatives" and args[args.index("--row") + 1] == "3" and "--count" in args
    started["done"]({"lang": "tr", "unit": [2], "options": [{"text": "Bugün kediler.", "rows": {"2": "Bugün kediler."}}]})
    assert window.project.translations["tr"].texts[2] == "Bugün kediler." and window.dirty

    # Satır arada değiştiyse sonuç uygulanmaz
    assert window._step_line(2, retranslate=True)
    window.cue_model.setData(window.cue_model.index(2, COL_TEXT), "Today we talk about dogs.")
    started["done"]({"lang": "tr", "unit": [2], "options": [{"text": "X", "rows": {"2": "X"}}]})
    assert window.project.translations["tr"].texts[2] == "Bugün kediler."
    assert "değişti" in window.line_panel.status.text()
    window.dirty = False
