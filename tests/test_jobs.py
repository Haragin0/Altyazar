from __future__ import annotations

import json

import pytest
from PySide6.QtCore import QMimeData, QUrl

from otoaltyazi import cli, config, jobs


def test_queue_add_move_retry_and_persist(tmp_path):
    q = jobs.JobQueue(tmp_path / "kuyruk.json")
    s = config.Settings()
    a = q.add("C:/v/a.mp4", s)
    s.target_langs = ["de"]
    b = q.add("https://example.com/v", s)
    assert q.add("C:/v/a.mp4", s) is None  # zaten bekliyor
    assert a.settings["target_langs"] == ["tr"] and b.settings["target_langs"] == ["de"]  # ayar kopyası
    q.move(b.id, -1)
    assert [j.id for j in q.jobs] == [b.id, a.id]

    args = q.start_job(b, tmp_path / "ayarlar")
    assert args[:2] == ["run", "https://example.com/v"] and args[2] == "--settings"
    assert json.loads(open(args[3], encoding="utf-8").read())["target_langs"] == ["de"]
    b.set_stage("transcribe", 0.5, "Transkript…")
    assert b.progress == pytest.approx(0.35) and q.current() is b
    b.set_stage("download", 1.0, "")  # geri gitmez
    assert b.progress == pytest.approx(0.35)

    # Uygulama iş sürerken kapandı: yeniden açılışta iş bekliyor olur
    reloaded = jobs.JobQueue(tmp_path / "kuyruk.json")
    assert [j.status for j in reloaded.jobs] == [jobs.PENDING, jobs.PENDING]

    q.finish_job(b, False, {}, "Ağ hatası")
    assert b.status == jobs.FAILED and q.next_pending() is a
    q.retry([b.id])
    assert b.status == jobs.PENDING and not b.error
    q.finish_job(a, True, {"project": "p.altyazi.json", "files": ["a.tr.srt"]}, "")
    q.clear_finished()
    assert [j.id for j in q.jobs] == [b.id]
    assert "Türkçe" not in b.summary() and "Almanca" in b.summary()


def test_media_files_in_skips_outputs(tmp_path):
    for name in ("b.mp4", "A.mkv", "a.tr.srt", "b.tr.yakilmis.mp4", "notlar.txt"):
        (tmp_path / name).write_bytes(b"")
    (tmp_path / "alt").mkdir()
    assert [p.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for p in jobs.media_files_in(tmp_path)] == ["A.mkv", "b.mp4"]


def test_cli_settings_file(tmp_path, capsys):
    path = tmp_path / "ayar.json"
    s = config.Settings()
    s.target_langs = ["ja"]
    config.save_settings(s, path)
    args = cli.build_parser().parse_args(["doctor", "--quick", "--settings", str(path)])
    assert args.settings_file == str(path)
    assert cli.main(["translate", "--project", "yok.json", "--settings", str(tmp_path / "yok.json"),
                     "--json-progress"]) == 1
    assert "Ayar dosyası bulunamadı" in capsys.readouterr().out


def test_sources_from_mime(tmp_path):
    from otoaltyazi.ui.queue_page import sources_from_mime

    (tmp_path / "x.mp4").write_bytes(b"")
    (tmp_path / "p.altyazi.json").write_text("{}", encoding="utf-8")
    sub = tmp_path / "klasor"
    sub.mkdir()
    (sub / "y.wav").write_bytes(b"")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(tmp_path / "x.mp4")), QUrl.fromLocalFile(str(tmp_path / "p.altyazi.json")),
                  QUrl.fromLocalFile(str(sub)), QUrl("https://example.com/a")])
    names = [s.replace("\\", "/").rsplit("/", 1)[-1] for s in sources_from_mime(mime)]
    assert names == ["x.mp4", "y.wav", "a"]


class FakeWorker:
    def __init__(self):
        self.started: list[list[str]] = []
        self.running = False
        self.cancelled = False

    def is_running(self):
        return self.running

    def start_cli(self, args):
        self.started.append(args)
        self.running = True

    def cancel(self):
        self.cancelled = True

    def stop(self):
        self.cancelled, self.running = True, False

    def shutdown_server(self):
        pass


def test_window_runs_queue_in_order(qtbot, monkeypatch, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    window = MainWindow()
    qtbot.addWidget(window)
    fake = FakeWorker()
    window.worker = fake  # sinyal bağlantıları gerçek işçide kalır; sonucu elle bildiriyoruz
    monkeypatch.setattr(window, "_engine_ready", lambda *a: True)
    files = [str(tmp_path / f"v{n}.mp4") for n in range(3)]
    for f in files:
        open(f, "wb").close()

    try:
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(f) for f in files[:2]])
        window._handle_mime(mime, from_home=True)  # çoklu bırakma kuyruğa ekler
        window.add_to_queue([files[2]])
        assert window.stack.currentWidget() is window.queue_page and len(window.jobs.jobs) == 3
        assert window.home.queue_btn.text() == "İş kuyruğu (3)"

        window.queue_page.run_btn.click()
        assert fake.started[-1][1] == files[0] and window.jobs.running
        window._on_progress("transcribe", 0.5, "Transkript çıkarılıyor")
        assert window.jobs.jobs[0].progress == pytest.approx(0.35)
        fake.running = False
        window._on_finished(True, {"project": str(tmp_path / "v0.altyazi.json"), "files": ["a.srt"]}, "")
        qtbot.waitUntil(lambda: len(fake.started) == 2)
        assert fake.started[-1][1] == files[1] and window.jobs.jobs[0].status == jobs.DONE

        fake.running = False
        window._on_finished(False, {}, "ffmpeg bulunamadı")  # hata kutusu açılmadan sıradakine geçer
        qtbot.waitUntil(lambda: len(fake.started) == 3)
        assert window.jobs.jobs[1].status == jobs.FAILED and window.jobs.jobs[1].error == "ffmpeg bulunamadı"

        window.queue_page.run_btn.click()  # duraklat: çalışan iş biter, yenisi başlamaz
        assert not window.jobs.running
        fake.running = False
        window._on_finished(True, {"project": "", "files": []}, "")
        qtbot.wait(50)
        assert len(fake.started) == 3 and window.jobs.next_pending() is None
        assert window.jobs.counts()[jobs.DONE] == 2
    finally:
        fake.running = False  # kapanışta 'iş sürüyor' sorusu çıkmasın


def test_queue_table_keeps_selection_and_shows_percent(qtbot, tmp_path):
    from PySide6.QtCore import QItemSelectionModel

    from otoaltyazi.ui.queue_page import COL_PROGRESS, QueuePage

    queue = jobs.JobQueue(tmp_path / "kuyruk.json")
    for name in "abc":
        queue.add(str(tmp_path / f"{name}.mp4"), config.Settings())
    page = QueuePage(queue)
    qtbot.addWidget(page)
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    for row in (0, 2):
        page.table.selectionModel().select(page.table.model().index(row, 0), flags)
    queue.jobs[0].status, queue.jobs[0].progress = jobs.RUNNING, 0.42
    page.refresh()
    assert page.selected_ids() == [queue.jobs[0].id, queue.jobs[2].id]
    cells = [page.table.cellWidget(row, COL_PROGRESS) for row in (0, 1)]
    assert [(c.bar.value(), c.label.text()) for c in cells] == [(420, "%42"), (0, "")]
    queue.remove([queue.jobs[2].id])
    page.refresh()
    assert page.selected_ids() == [queue.jobs[0].id]
