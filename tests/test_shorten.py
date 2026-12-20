"""Uzun çevirileri kısaltma: sınır denetimi, birim seçimi, aday seçimi, işlem hattı, komut ve pencere."""

from __future__ import annotations

import json
import threading

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from otoaltyazi import cli, config, pipeline, shorten
from otoaltyazi.models import Cue, Project
from otoaltyazi.segment import SegmentRules
from otoaltyazi.translate import llm

RULES = SegmentRules()  # 42 karakter × 2 satır, 20 krk/sn


def make_project(rows: list[tuple[float, float, str, str]], lang: str = "en", tgt: str = "tr") -> Project:
    project = Project(language=lang, cues=[Cue(a, b, text) for a, b, text, _ in rows])
    track = project.ensure_track(tgt)
    track.texts[:] = [t for *_, t in rows]
    track.sources[:] = [text for _a, _b, text, _t in rows]
    return project


LONG = "Bu gerçekten çok uzun bir çeviri, okunması da hiç kolay değil ne yazık ki."  # 75 karakter


def test_overflows_and_budget():
    assert shorten.overflows("x" * 41, 2.0, RULES)  # 20,5 krk/sn
    assert not shorten.overflows("x" * 40, 2.0, RULES)
    assert shorten.overflows(" ".join(["kelime"] * 16), 10.0, RULES)  # üç satıra taşar
    assert not shorten.overflows("x" * 50, 10.0, RULES)  # tek uzun kelime kısaltmayla düzelmez
    assert not shorten.overflows("", 0.1, RULES)
    assert shorten.row_budget(2.0, RULES) == 40
    assert shorten.row_budget(10.0, RULES) == 77  # 84 karakterin %92'si: kelime kırılmasına pay


def test_jobs_pick_over_limit_units_and_skip_stale():
    project = make_project([
        (0.0, 2.0, "This is a long sentence that keeps", ""),
        (2.0, 3.0, "going on and on.", ""),
        (4.0, 8.0, "Short one.", "Kısa."),
        (9.0, 11.0, "Another rather long line here.", LONG),
    ])
    track = project.translations["tr"]
    track.texts[0], track.texts[1] = "Bu uzun bir cümle ve hiç bitmeyecek gibi devam", "ediyor da ediyor."
    jobs = shorten.jobs_for(project, "tr", RULES)
    assert [j.unit for j in jobs] == [[0, 1], [3]]
    first = jobs[0]
    assert first.old == "Bu uzun bir cümle ve hiç bitmeyecek gibi devam ediyor da ediyor."
    assert first.budgets == [40, 20] and first.limit == min(60, int(len(first.old) * 0.85))
    assert first.source == "This is a long sentence that keeps going on and on."
    assert [j.unit for j in shorten.jobs_for(project, "tr", RULES, rows={3})] == [[3]]
    project.cues[3].text = "Changed after translation."  # çeviri eskidi: önce yeniden çevrilmeli
    assert [j.unit for j in shorten.jobs_for(project, "tr", RULES)] == [[0, 1]]
    assert shorten.jobs_for(project, "de", RULES) == []


def test_pick_prefers_longest_within_limit_and_keeps_terms():
    job = shorten.ShortenJob(unit=[0], filled=[0], source="Subaru is here, finally.", old="x" * 60, limit=40)
    assert shorten.pick(job, ["a" * 30, "b" * 38, "c" * 45], [], "tr") == "b" * 38
    assert shorten.pick(job, ["c" * 50, "d" * 45], [], "tr") == "d" * 45  # sığan yoksa en kısası
    assert shorten.pick(job, ["e" * 10, "f" * 58, "x" * 60], [], "tr") is None  # çok kısa / kısalmamış
    job.old = "Subaru sonunda geldi, gerçekten de buradaymış, inanamıyorum bile."
    assert shorten.required_terms(job, {"Subaru": "Subaru", "Emilia": "Emilia"}, "en", "tr") == ["Subaru"]
    assert shorten.pick(job, ["Sonunda geldi, inanamıyorum.", "Subaru geldi, inanamıyorum."],
                        ["Subaru"], "tr") == "Subaru geldi, inanamıyorum."


class FakeShortener:
    name = "llm"

    def __init__(self, answers: dict[str, list[str]]):
        self.answers = answers
        self.calls: list[tuple[str, int]] = []
        self.lock = threading.Lock()

    def configure(self, context="", glossary=None):
        self.glossary = glossary

    def shorten(self, source, current, src, tgt, limit, count=3, before=(), after=()):
        with self.lock:
            self.calls.append((current, limit))
        return self.answers.get(current, [])


@pytest.fixture
def fake_llm(monkeypatch):
    def install(answers):
        fake = FakeShortener(answers)
        monkeypatch.setattr(llm, "server_exe", lambda d: "llama-server.exe")
        monkeypatch.setattr(llm, "model_ready", lambda d, name: True)
        monkeypatch.setattr(pipeline.models, "get", lambda key, factory: fake)
        monkeypatch.setattr(pipeline.models, "done_with", lambda value: None)
        return fake
    return install


def test_pipeline_redistributes_without_model_and_shortens_with_two_rounds(fake_llm, monkeypatch):
    project = make_project([
        # Toplam sığıyor ama ilk satıra fazla düşmüş: yeniden dağıtmak yeter.
        (0.0, 1.0, "Wait,", "Bekle, bir saniye dur bakalım ne oluyor"),
        (1.0, 4.0, "What is going on here, really?", "burada?"),
        (5.0, 7.0, "This is too long for two seconds.", LONG),
    ])
    medium = "Bu çeviri hâlâ biraz uzun, okunması kolay değil ne yazık ki."  # 61 > 40
    fake = fake_llm({LONG: [medium, "Çok kısa."], medium: ["Bu çeviri uzun, okunması kolay değil.", medium]})
    result = pipeline.shorten_translations(project, "tr", config.Settings())
    assert result["checked"] == 2 and result["engine"] == "llm"
    first, second = result["items"]
    assert first["redistributed"] and first["fits"] and first["new"] == first["old"]
    assert first["limit"] == 20 + 60  # satırların toplam kapasitesi
    assert first["rows"][0] == "Bekle," and first["rows"][1].endswith("burada?")
    assert second["unit"] == [2] and second["new"] == "Bu çeviri uzun, okunması kolay değil."
    assert second["fits"] and second["rows"] == {2: second["new"]}
    assert [c for c, _ in fake.calls] == [LONG, medium]  # sığmayınca bir tur daha
    assert project.translations["tr"].texts[2] == LONG  # proje değişmez


def test_pipeline_needs_local_model_only_when_rewriting(monkeypatch):
    monkeypatch.setattr(llm, "server_exe", lambda d: None)
    project = make_project([(0.0, 2.0, "Too long for two seconds really.", LONG)])
    with pytest.raises(ValueError, match="yerel dil modeli"):
        pipeline.shorten_translations(project, "tr", config.Settings())
    fine = make_project([(0.0, 5.0, "Fine.", "Güzel.")])
    assert pipeline.shorten_translations(fine, "tr", config.Settings())["items"] == []


def test_llm_shorten_prompt_and_sampling():
    class Server:
        def __init__(self):
            self.prompts, self.extras = [], []
            self.lock = threading.Lock()

        def chat(self, prompt, *, max_tokens, extra=None):
            with self.lock:
                self.prompts.append(prompt)
                self.extras.append(extra or {})
            return ('"Kısa hâli."' if not (extra or {}).get("seed") else "Başka kısa hâl."), "stop"

    server = Server()
    translator = llm.LlmTranslator("yok", "Hy-MT3-7B-Q4_K_M.gguf", server=server, parallel=4)
    translator.configure(glossary={"tr": {"Subaru": "Subaru"}})
    out = translator.shorten("Subaru, wait for me!", "Subaru, beni bekle, lütfen bekle!", "en", "tr", 20)
    assert out == ["Kısa hâli.", "Başka kısa hâl."]  # yinelenenler elenir
    assert len(server.prompts) == 3 and sorted(e.get("seed", 0) for e in server.extras) == [0, 1, 2]
    prompt = server.prompts[0]
    assert "at most 20 characters" in prompt and "Subaru translates to Subaru" in prompt
    assert "Current Turkish subtitle (33 characters): Subaru, beni bekle, lütfen bekle!" in prompt


def test_cli_rows_and_apply(fake_llm, tmp_path, capsys):
    assert cli.parse_rows("3, 7-9") == {2, 6, 7, 8}
    with pytest.raises(Exception):
        cli.parse_rows("5-2")
    project = make_project([(0.0, 2.0, "Too long for two seconds really.", LONG),
                            (3.0, 5.0, "Also long for two seconds here.", LONG)])
    path = tmp_path / "p.altyazi.json"
    project.save(path)
    fake_llm({LONG: ["Bu uzun bir çeviri, okunması zor."]})
    assert cli.main(["shorten", "--project", str(path), "--lang", "tr", "--rows", "2", "--json-progress"]) == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    data = next(line for line in lines if line["type"] == "result")["data"]
    assert [item["unit"] for item in data["items"]] == [[1]]
    assert Project.load(path).translations["tr"].texts[1] == LONG  # --apply yok: değişmez
    assert cli.main(["shorten", "--project", str(path), "--lang", "tr", "--apply"]) == 0
    saved = Project.load(path).translations["tr"]
    assert saved.texts == ["Bu uzun bir çeviri, okunması zor."] * 2
    assert "shorten" in cli.SERVE_COMMANDS


# --- Pencere ----------------------------------------------------------------------------------


def _result(project: Project) -> dict:
    return {"lang": "tr", "checked": 2, "items": [
        {"unit": [0], "source": "a", "old": LONG, "new": "Kısaltılmış çeviri.", "rows": {"0": "Kısaltılmış çeviri."},
         "limit": 40, "fits": True, "redistributed": False},
        {"unit": [1], "source": "b", "old": LONG, "new": "İkinci kısa.", "rows": {"1": "İkinci kısa."},
         "limit": 40, "fits": False, "redistributed": False},
    ]}


def test_dialog_choices_and_edits(qtbot):
    from otoaltyazi.ui.shorten_dialog import COL_LEN, COL_NEW, COL_ROWS, ShortenDialog

    project = make_project([(0.0, 2.0, "a", LONG), (3.0, 5.0, "b", LONG)])
    dialog = ShortenDialog(_result(project))
    qtbot.addWidget(dialog)
    assert len(dialog.chosen()) == 2
    dialog.table.item(1, COL_ROWS).setCheckState(Qt.CheckState.Unchecked)
    dialog.table.item(0, COL_NEW).setText("Elle  düzeltildi.")
    assert [(i["unit"], t) for i, t in dialog.chosen()] == [([0], "Elle düzeltildi.")]
    assert dialog.table.item(0, COL_LEN).text() == f"{len(LONG)} → 16 / 40"
    over = Qt.ItemDataRole.ForegroundRole
    assert dialog.table.item(0, COL_LEN).data(over) is None
    dialog.table.item(0, COL_NEW).setText("x" * 41)  # elle uzatıldı: yine turuncu
    assert dialog.table.item(0, COL_LEN).data(over) is not None and dialog.table.item(0, COL_LEN).toolTip()


@pytest.fixture
def no_save_prompt(monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_confirm_discard", lambda self: True)


def test_window_applies_reviewed_shortening_in_one_undo_step(qtbot, tmp_path, monkeypatch, no_save_prompt):
    from otoaltyazi.ui import shorten_dialog
    from otoaltyazi.ui.main_window import MainWindow

    project = make_project([(0.0, 2.0, "a", LONG), (3.0, 5.0, "b", LONG), (6.0, 8.0, "c", LONG)])
    project.media_path = str(tmp_path / "video.mp4")
    path = tmp_path / "proje.altyazi.json"
    project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    window.cue_model.set_language("tr")
    started = []
    monkeypatch.setattr(window, "_start", lambda args, done, label: started.append((args, done)) or True)
    window.table.selectRow(0)
    window.shorten_translations()
    args, done = started[-1]
    assert args[:2] == ["shorten", "--project"] and args[-2:] == ["--lang", "tr"]  # tek satır: bütün proje

    class Accept(shorten_dialog.ShortenDialog):
        def exec(self):
            self.table.item(1, shorten_dialog.COL_NEW).setText("Elle yazılmış kısa çeviri.")
            return QDialog.DialogCode.Accepted

    monkeypatch.setattr(shorten_dialog, "ShortenDialog", Accept)
    result = _result(window.project)
    result["items"].append({"unit": [2], "source": "c", "old": "eskimiş metin", "new": "x", "rows": {"2": "x"},
                            "limit": 40, "fits": True, "redistributed": False})
    done(result)
    texts = window.project.translations["tr"].texts
    assert texts == ["Kısaltılmış çeviri.", "Elle yazılmış kısa çeviri.", LONG]  # üçüncüsü eskimişti
    assert "1 öneri" in window.statusBar().currentMessage()
    window.undo()
    assert window.project.translations["tr"].texts == [LONG] * 3
