"""Olası atlanmış konuşmaları ses sınıflandırıcıyla ayıklama: puan, proje, indirme, komut ve pencere."""

from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from otoaltyazi import audiotag, cli, config, pipeline
from otoaltyazi.models import Cue, Project
from otoaltyazi.ui.undo import ProjectState


def test_score_subtracts_laughter():
    assert audiotag.speech_score({0: 0.6, 16: 0.1}) == pytest.approx(0.5)
    assert audiotag.speech_score({11: 0.3, 19: 0.4}) == pytest.approx(-0.1)  # konuşma üstünde kahkaha baskın
    assert audiotag.speech_score({137: 0.9}) == 0.0  # yalnızca müzik
    assert audiotag.likely(None) and audiotag.likely(0.015) and not audiotag.likely(0.014)


def make_project() -> Project:
    return Project(language="ja", media_path="video.mp4",
                   cues=[Cue(0.0, 2.0, "bir"), Cue(10.0, 12.0, "iki")],
                   suspects=[(3.0, 4.0), (5.0, 6.0), (10.5, 11.5)])


def test_project_keeps_scores_and_filters_unlikely():
    project = make_project()
    assert project.open_suspects(likely_only=True) == [(3.0, 4.0), (5.0, 6.0)]  # puansız: hepsi
    project.suspect_scores = [0.1, 0.001, 0.5]
    assert project.open_suspects() == [(3.0, 4.0), (5.0, 6.0)]  # üçüncüsü satırın içinde
    assert project.open_suspects(likely_only=True) == [(3.0, 4.0)]
    back = Project.from_dict(json.loads(json.dumps(project.to_dict())))
    assert back.suspect_scores == [0.1, 0.001, 0.5]
    project.suspect_scores = [0.1]  # hizalı değil (eski sürüm): puansız sayılır
    assert "suspect_scores" not in project.to_dict()
    assert project.open_suspects(likely_only=True) == [(3.0, 4.0), (5.0, 6.0)]
    state = ProjectState.capture(back)
    back.suspect_scores = []
    state.apply_to(back)
    assert back.suspect_scores == [0.1, 0.001, 0.5]


def _archive(tmp_path: Path, files: dict[str, bytes]) -> Path:
    path = tmp_path / "arsiv.tar.bz2"
    with tarfile.open(path, "w:bz2") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(f"{audiotag.ARCHIVE_DIR}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return path


def test_download_extracts_and_verifies(tmp_path, monkeypatch):
    model, labels = b"onnx", b"index,mid,display_name\n"
    archive = _archive(tmp_path, {"model.int8.onnx": model, "class_labels_indices.csv": labels, "x.wav": b"1"})
    monkeypatch.setattr(audiotag, "MODEL", audiotag._Member("model.int8.onnx", hashlib.sha256(model).hexdigest()))
    monkeypatch.setattr(audiotag, "LABELS",
                        audiotag._Member("class_labels_indices.csv", hashlib.sha256(labels).hexdigest()))
    calls = []
    monkeypatch.setattr(audiotag.urllib.request, "urlretrieve",
                        lambda url, dest: calls.append(url) or Path(dest).write_bytes(archive.read_bytes()))
    models_dir = tmp_path / "models"
    assert not audiotag.model_ready(models_dir)
    folder = audiotag.ensure_model(models_dir)
    assert sorted(p.name for p in folder.iterdir()) == ["class_labels_indices.csv", "model.int8.onnx"]
    assert audiotag.ensure_model(models_dir) == folder and len(calls) == 1  # ikinci kez indirilmez

    other = tmp_path / "baska"
    monkeypatch.setattr(audiotag, "MODEL", audiotag._Member("model.int8.onnx", "0" * 64))
    with pytest.raises(audiotag.AudioTagError, match="doğrulanamadı"):
        audiotag.ensure_model(other)
    assert not audiotag.model_ready(other)


def test_pipeline_scoring_and_failure(monkeypatch, tmp_path):
    settings = config.Settings(models_dir=str(tmp_path))
    project = make_project()
    seen = []
    monkeypatch.setattr(audiotag, "score_spans", lambda media, spans, d: seen.append(list(spans)) or [0.2, 0.0, 0.01])
    assert pipeline.score_suspects(project, settings) == 2
    assert project.suspect_scores == [0.2, 0.0, 0.01] and seen == [project.suspects]

    def broken(media, spans, d):
        raise audiotag.AudioTagError("indirilemedi")

    monkeypatch.setattr(audiotag, "score_spans", broken)
    assert pipeline.score_suspects(project, settings) == 0
    assert project.suspect_scores == []  # puansız: hepsi gösterilir
    assert pipeline.score_suspects(Project(), settings) == 0


def test_cli_suspects(monkeypatch, tmp_path, capsys):
    path = tmp_path / "p.altyazi.json"
    make_project().save(path)
    monkeypatch.setattr(audiotag, "score_spans", lambda media, spans, d: [0.3, 0.001, 0.0])
    assert cli.main(["suspects", "--project", str(path), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "3 bölgeden 2 tanesi konuşma sayılmadı" in out and "müzik/efekt/kahkaha" in out
    assert Project.load(path).suspect_scores == []
    assert cli.main(["suspects", "--project", str(path)]) == 0
    assert Project.load(path).suspect_scores == [0.3, 0.001, 0.0]
    args = cli.build_parser().parse_args(["transcribe", "video.mp4", "--no-classify"])
    assert args.no_classify


@pytest.mark.skipif(not audiotag.model_ready(config.load_settings().resolved_models_dir()),
                    reason="ses sınıflandırma modeli indirilmemiş")
def test_real_model_does_not_call_a_tone_speech():
    import numpy as np

    t = np.arange(audiotag.SAMPLE_RATE) / audiotag.SAMPLE_RATE
    tone = 0.3 * np.sin(2 * np.pi * 440 * t)
    probs = audiotag.classify(tone, config.load_settings().resolved_models_dir())
    assert len(probs) == 527
    assert not audiotag.likely(audiotag.speech_score(probs))


# --- Pencere ----------------------------------------------------------------------------------


@pytest.fixture
def no_save_prompt(monkeypatch):
    from otoaltyazi.ui.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "_confirm_discard", lambda self: True)


def test_window_classifies_dims_and_skips(qtbot, tmp_path, monkeypatch, no_save_prompt):
    from otoaltyazi.ui.main_window import MainWindow

    project = make_project()
    project.media_path = str(tmp_path / "video.mp4")
    path = tmp_path / "proje.altyazi.json"
    project.save(path)
    window = MainWindow()
    qtbot.addWidget(window)
    window.load_project(path, ask=False)
    assert "2 olası atlanmış konuşma" in window.table_info.text()
    assert window.classify_action.isEnabled()
    started = []
    monkeypatch.setattr(window, "_start", lambda args, done, label: started.append((args, done)) or True)
    window.classify_suspects()
    args, done = started[-1]
    assert args[0] == "suspects" and "--dry-run" in args
    done({"scored": True, "scores": [0.001, 0.3, 0.2], "unlikely": 1})
    assert window.project.suspect_scores == [0.001, 0.3, 0.2]
    assert "1 olası atlanmış konuşma" in window.table_info.text()
    assert window.timeline.faint_suspects == {(3.0, 4.0)}
    window.timeline.set_position(0.0)
    monkeypatch.setattr(window.player, "seek", lambda t: None)
    window.goto_suspect(True)
    assert window.timeline.position == pytest.approx(4.5)  # 3–4 soluk: atlandı, 5–6'ya gidildi
    window.undo()
    assert window.project.suspect_scores == []
    assert "2 olası atlanmış konuşma" in window.table_info.text()
