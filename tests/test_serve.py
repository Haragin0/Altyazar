"""Kalıcı işçi: aralık çözme, model önbelleği, serve döngüsü ve arayüz işçisi."""

from __future__ import annotations

import io
import json
import sys

import numpy as np
import pytest

from otoaltyazi import cli, pipeline
from otoaltyazi.pipeline import ModelCache

SR = 16000


def _write_audio(path, seconds: float, codec: str) -> np.ndarray:
    """Genliği zamanla değişen bir ses yazar (kayma olursa karşılaştırma yakalar)."""
    import av

    rate = 44100
    t = np.arange(int(seconds * rate)) / rate
    signal = (0.3 * np.sin(2 * np.pi * (220 + 40 * t) * t) * (0.5 + 0.5 * np.sin(2 * np.pi * 0.7 * t)))
    with av.open(str(path), "w") as out:
        stream = out.add_stream(codec, rate=rate)
        stream.layout = "mono"
        step = 1024
        for i in range(0, len(signal), step):
            block = (signal[i:i + step] * 32767).astype(np.int16).reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(block, format="s16", layout="mono")
            frame.sample_rate = rate
            frame.pts = i
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode(None):
            out.mux(packet)
    return signal


@pytest.mark.parametrize("name,codec", [("ses.wav", "pcm_s16le"), ("ses.m4a", "aac")])
def test_decode_range_matches_full_decode(tmp_path, name, codec):
    from otoaltyazi.transcribe import decode_audio, decode_range

    path = tmp_path / name
    _write_audio(path, 40.0, codec)
    full = decode_audio(path)
    for start, end in ((0.0, 3.0), (12.3, 17.9), (35.0, 45.0)):
        part = decode_range(path, start, end)
        expected = full[int(round(start * SR)):int(round(min(end, len(full) / SR) * SR))]
        assert abs(len(part) - len(expected)) <= SR // 100  # en çok 10 ms
        n = min(len(part), len(expected)) - 200
        lags = range(-80, 81)  # ±5 ms içinde en iyi hizalama sıfır kaymada olmalı
        score = [float(np.dot(part[100 + k:100 + k + n - 200], expected[100:100 + n - 200])) for k in lags]
        assert abs(list(lags)[int(np.argmax(score))]) <= 16  # ≤1 ms
        assert np.abs(part[100:n] - expected[100:n]).max() < 0.05


def test_retranscribe_uses_range_decoding(monkeypatch, sample_project):
    calls = {}

    def fake_range(path, start, end):
        calls["range"] = (start, end)
        return np.zeros(int((end - start) * SR), dtype=np.float32)

    monkeypatch.setattr("otoaltyazi.transcribe.decode_range", fake_range)
    assert len(pipeline._range_audio(sample_project.media_path, 4.8, 7.2)) == int(2.4 * SR)
    assert calls["range"] == (4.8, 7.2)


class _Model:
    def __init__(self, name):
        self.name, self.closed = name, False

    def close(self):
        self.closed = True


def test_model_cache_keeps_one_model_when_enabled():
    cache = ModelCache()
    made = []

    def factory(name):
        def make():
            made.append(name)
            return _Model(name)
        return make

    a = cache.get(("a",), factory("a"))
    cache.done_with(a)
    assert a.closed and not cache.has(("a",))  # kapalıyken her iş kendi modelini bırakır

    cache.enabled = True
    a = cache.get(("a",), factory("a"))
    assert cache.get(("a",), factory("a")) is a and cache.has(("a",)) and cache.holds(a)
    cache.done_with(a)
    assert not a.closed
    b = cache.get(("b",), factory("b"))
    assert a.closed and cache.holds(b) and not cache.has(("a",))  # tek model: eskisi bırakılır
    cache.release()
    assert b.closed and not cache.holds(b)
    assert made == ["a", "a", "b"]


def test_line_alternatives_reuses_translator_in_serve_mode(monkeypatch, sample_project, fake_translator):
    import otoaltyazi.translate as translate
    from otoaltyazi import config

    made = []

    def make(settings, cached=True):
        made.append(settings.engine)
        fake_translator.closed = False
        fake_translator.close = lambda: setattr(fake_translator, "closed", True)
        return fake_translator

    monkeypatch.setattr(translate, "make_translator", make)
    settings = config.Settings(engine="nllb")
    monkeypatch.setattr(pipeline, "models", ModelCache())
    pipeline.line_alternatives(sample_project, 2, "tr", settings, count=1)
    assert made == ["nllb"] and fake_translator.closed  # tek seferlik komut: bırakılır

    pipeline.models.enabled = True
    for _ in range(3):
        result = pipeline.line_alternatives(sample_project, 2, "tr", settings, count=1)
    assert made == ["nllb", "nllb"] and not fake_translator.closed
    assert result["options"][0]["text"].startswith("[tr]")
    pipeline.models.release()
    assert fake_translator.closed


def test_serve_runs_requests_and_reports_done(monkeypatch, capsys, sample_project, tmp_path):
    path = tmp_path / "proje.altyazi.json"
    sample_project.save(path)
    seen = []

    def fake_alternatives(project, row, lang, settings, count, progress):
        seen.append((row, lang, pipeline.models.enabled))
        progress("translate", -1.0, "hazırlanıyor")
        return {"row": row, "unit": [row], "source": "x", "options": [{"text": "y", "rows": {row: "y"}}]}

    monkeypatch.setattr(pipeline, "line_alternatives", fake_alternatives)
    requests = [
        {"args": ["alternatives", "--project", str(path), "--row", "3", "--lang", "tr"]},
        {"args": ["export", "--project", str(path)]},  # kalıcı işçide çalışmaz
        {"args": ["alternatives", "--project", str(tmp_path / "yok.json"), "--row", "1", "--lang", "tr"]},
        {"args": ["alternatives", "--row", "x"]},
    ]
    monkeypatch.setattr(sys, "stdin", io.StringIO("".join(json.dumps(r) + "\n" for r in requests)))
    assert cli.serve(idle=5) == 0
    out = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    done = [m for m in out if m["type"] == "done"]
    assert [d["ok"] for d in done] == [True, False, False, False]
    assert seen == [(2, "tr", True)]
    assert out[0]["type"] == "progress" and out[1]["type"] == "result"
    errors = [m["message"] for m in out if m["type"] == "error"]
    assert "Kalıcı işçide çalışmayan komut" in errors[0] and len(errors) == 3
    assert not pipeline.models.enabled


def test_serve_over_real_pipes_loads_libraries(tmp_path, sample_project):
    """Gerçek boru ile: istek sırasında ilk kez yüklenen DLL'ler (numpy, CTranslate2) kilitlenmemeli.

    Eskiden stdin ayrı bir iş parçacığında okunuyordu; Windows'ta bekleyen boru okuması, yeni
    yüklenen DLL'in standart tanıtıcı sorgusunu durdurup süreci sonsuza dek kilitliyordu.
    """
    import os
    import subprocess

    from otoaltyazi.ui.worker import python_executable

    media = tmp_path / "ses.wav"
    _write_audio(media, 4.0, "pcm_s16le")
    sample_project.media_path = str(media)
    project = tmp_path / "proje.altyazi.json"
    sample_project.save(project)
    settings = tmp_path / "ayar.json"
    settings.write_text(json.dumps({"device": "cpu", "models_dir": str(tmp_path / "modeller")}), encoding="utf-8")
    env = {**os.environ, "HF_HUB_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(
        [python_executable(), "-m", "otoaltyazi.cli", "serve", "--idle", "60"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
    )
    args = ["retranscribe", "--project", str(project), "--start", "0.5", "--end", "3", "--dry-run",
            "--settings", str(settings), "--whisper", "tiny"]
    try:
        # Model indirilemez (çevrimdışı); önemli olan faster_whisper yüklenip yanıt gelmesi.
        out, _ = proc.communicate((json.dumps({"args": args}) + "\n").encode("utf-8"), timeout=90)
    except subprocess.TimeoutExpired:
        proc.kill()
        pytest.fail("Kalıcı işçi kilitlendi.")
    lines = [json.loads(line) for line in out.decode("utf-8").splitlines() if line.strip()]
    assert lines[-1]["type"] == "done"
    assert proc.returncode == 0


def test_worker_sends_line_jobs_to_persistent_process(qtbot, tmp_path):
    from otoaltyazi.ui.worker import Worker

    worker = Worker(keep_alive=True)
    missing = str(tmp_path / "yok.altyazi.json")
    args = ["retranscribe", "--project", missing, "--start", "1", "--end", "2", "--dry-run"]
    try:
        with qtbot.waitSignal(worker.finished, timeout=60000) as signal:
            worker.start_cli(args)
            assert worker.is_running() and worker.server_running()
        ok, _result, error = signal.args
        assert not ok and "yok.altyazi.json" in error and not worker.is_running()
        pid = worker._server.processId()

        with qtbot.waitSignal(worker.finished, timeout=60000) as signal:
            worker.start_cli(args)
        assert worker._server.processId() == pid  # aynı süreç yeniden kullanıldı

        # İptal: kalıcı işçi kapanır, iş "İptal edildi." ile biter; sonraki istek yeni süreç açar.
        with qtbot.waitSignal(worker.finished, timeout=60000) as signal:
            worker.start_cli(args)
            worker.cancel()
        assert signal.args[0] is False and signal.args[2] == "İptal edildi."
        assert not worker.server_running()

        with qtbot.waitSignal(worker.finished, timeout=60000):
            worker.start_cli(args)
        assert worker.server_running()
    finally:
        worker.shutdown_server()
    assert not worker.server_running()


def test_cancel_when_reply_arrives_before_process_dies(qtbot, tmp_path, monkeypatch):
    """İptal anında sonuç, süreç ölmeden gelebilir: ölmekte olan işçi yeni isteğe verilmemeli."""
    from otoaltyazi.ui import worker as worker_mod

    real_kill, calls = worker_mod._kill_tree, []

    def late_kill(proc):
        calls.append(proc)
        if len(calls) > 1:  # ilk öldürme gecikmiş gibi davransın
            real_kill(proc)

    monkeypatch.setattr(worker_mod, "_kill_tree", late_kill)
    monkeypatch.setattr(worker_mod, "CANCEL_WAIT_MS", 200)
    worker = worker_mod.Worker(keep_alive=True)
    args = ["retranscribe", "--project", str(tmp_path / "yok.json"), "--start", "1", "--end", "2"]
    try:
        with qtbot.waitSignal(worker.finished, timeout=60000) as signal:
            worker.start_cli(args)
            worker.cancel()
        assert signal.args[0] is False and signal.args[2] == "İptal edildi."
        assert not worker.server_running()
    finally:
        worker.shutdown_server()


def test_worker_without_keep_alive_spawns_each_time(qtbot, tmp_path):
    from otoaltyazi.ui.worker import Worker

    worker = Worker(keep_alive=False)
    with qtbot.waitSignal(worker.finished, timeout=60000) as signal:
        worker.start_cli(["retranscribe", "--project", str(tmp_path / "yok.json"), "--start", "1", "--end", "2"])
    assert signal.args[0] is False and not worker.server_running()


def test_settings_toggle_keep_alive(qtbot):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    assert window.worker.keep_alive  # varsayılan açık
