"""Emek kaybına karşı: eski projenin saklanması, iş sürerken düzenleme ve proje değiştirme, yarım çıktılar."""

import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QMessageBox

from otoaltyazi import config, jobs, media, pipeline, recent, subtitles
from otoaltyazi.models import Cue, Project, TranslationTrack
from otoaltyazi.segment import SegmentRules

# --- Eski projenin saklanması ---


def _project(path, *texts, lang="en"):
    return Project(media_path=str(path), language=lang, duration=10.0,
                   cues=[Cue(float(i), i + 0.9, t) for i, t in enumerate(texts)])


def _fake_steps(monkeypatch, new):
    monkeypatch.setattr(pipeline, "transcribe_media", lambda *a, **k: new)
    monkeypatch.setattr(pipeline, "translate_targets", lambda *a, **k: {})
    monkeypatch.setattr(pipeline, "export_project", lambda *a, **k: [])


def test_rerun_keeps_previous_project(monkeypatch, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    path = tmp_path / "v.altyazi.json"
    _project(video, "Elle düzeltilmiş satır").save(path)
    _fake_steps(monkeypatch, _project(video, "Ham satır"))
    kept = []
    for _ in range(2):
        pipeline.run_all(str(video), config.Settings(), on_backup=kept.append)
    assert Project.load(path).cues[0].text == "Ham satır"
    backup = tmp_path / "v.onceki.altyazi.json"
    assert kept == [str(backup)]  # ikinci çalıştırmada sonuç aynı: gereksiz kopya bırakılmaz
    assert Project.load(backup).cues[0].text == "Elle düzeltilmiş satır"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["v.altyazi.json", "v.mp4", "v.onceki.altyazi.json"]


def test_second_backup_gets_own_name(tmp_path):
    path = tmp_path / "v.altyazi.json"
    for n in (1, 2):
        _project(tmp_path / "v.mp4", f"sürüm {n}").save(path)
        backup = pipeline.ProjectBackup(path)
        backup.take()
        assert backup.finish(_project(tmp_path / "v.mp4", "yeni"))
    assert Project.load(tmp_path / "v.onceki.altyazi.json").cues[0].text == "sürüm 1"
    assert Project.load(tmp_path / "v.onceki-2.altyazi.json").cues[0].text == "sürüm 2"


def test_previous_project_of_other_video_is_not_reused(tmp_path):
    other, video, path = tmp_path / "a.mkv", tmp_path / "a.mp4", tmp_path / "a.altyazi.json"
    for f in (other, video):
        f.write_bytes(b"x")
    _project(other, "x").save(path)
    assert pipeline.load_previous(path, other) is not None
    assert pipeline.load_previous(path, video) is None
    other.unlink()  # videosu taşınmış/yeniden adlandırılmış proje: aynı video say
    assert pipeline.load_previous(path, video) is not None


# --- Bozuk dosyalar ---


@pytest.mark.parametrize("text", ["[]", "{", "", '{"cues": 5}', '{"cues": [{"start": null}]}', '{"engine": "nllb"}'])
def test_broken_project_is_explained(tmp_path, text):
    path = tmp_path / "c.altyazi.json"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="bozuk ya da bir altyazı projesi değil"):
        Project.load(path)


def test_broken_queue_entries_are_skipped(tmp_path):
    path = tmp_path / "kuyruk.json"
    good = {"source": "a.mp4", "settings": config.Settings().to_dict()}
    path.write_text(json.dumps([{"source": "b.mp4"}, {"source": 3, "settings": {}}, "x", good]), encoding="utf-8")
    assert [j.source for j in jobs.JobQueue(path).jobs] == ["a.mp4"]


def test_corrupt_media_is_explained(tmp_path):
    from otoaltyazi.transcribe import decode_audio

    path = tmp_path / "bozuk.mp4"
    for data in (b"", b"bu bir video degil" * 100):
        path.write_bytes(data)
        with pytest.raises(ValueError, match="Dosya açılamadı: bozuk.mp4"):
            decode_audio(path)


# --- Birleştirme ve komut satırı ---


def test_merge_is_current_only_if_both_halves_are():
    p = _project("v.mp4", "One.", "Two.")
    p.translations["tr"] = TranslationTrack("x", ["Bir.", ""], ["One.", ""])
    p.merge_with_next(0)
    assert p.stale_indices("tr") == [0]
    p = _project("v.mp4", "One.", "Two.")
    p.translations["tr"] = TranslationTrack("x", ["Bir.", "İki."], ["One.", "Two."])
    p.merge_with_next(0)
    assert p.stale_indices("tr") == [] and p.translations["tr"].texts == ["Bir. İki."]


def test_merge_joins_without_space_in_japanese():
    p = _project("v.mp4", "今日は", "天気がいい", lang="ja")
    p.translations["tr"] = TranslationTrack("x", ["Bugün", "hava güzel"], ["今日は", "天気がいい"])
    p.merge_with_next(0)
    assert p.cues[0].text == "今日は天気がいい" and p.translations["tr"].texts == ["Bugün hava güzel"]


def test_explicit_whisper_model_beats_language_model():
    from otoaltyazi.cli import apply_overrides, build_parser

    settings = config.Settings(language_models={"tr": "bitig"})
    apply_overrides(settings, build_parser().parse_args(["run", "v.mp4", "--whisper", "small"]))
    assert settings.whisper_model == "small" and not settings.language_models


# --- Altyazı metni olduğu gibi yazılır ---


@pytest.mark.parametrize("text", [r"C:\Notlar\hedef", "if {x} then", r"{\an8}üst"])
def test_text_is_not_taken_for_ass_commands(tmp_path, text):
    entries, rules = [(0.0, 2.0, text)], SegmentRules()
    shown = text.replace("{", "(").replace("}", ")")
    for kind in ("srt", "vtt"):
        path = getattr(subtitles, f"write_{kind}")(tmp_path / f"a.{kind}", entries, "tr", rules)
        assert shown in path.read_text(encoding="utf-8-sig")
        path = subtitles.write_bilingual_text(tmp_path / f"b.{kind}", [(0.0, 2.0, text, text)], "tr", "en", rules, kind)
        assert path.read_text(encoding="utf-8-sig").count(shown) == 2
    ass = subtitles.write_burn_ass(tmp_path / "a.ass", entries, "tr", rules, 1920, 1080).read_text(encoding="utf-8")
    line = ass.strip().rsplit(",,", 1)[1]
    assert not any(code in line for code in ("{", r"\N", r"\h"))


def test_vtt_escapes_html(tmp_path):
    from otoaltyazi.importsub import read_cues

    path = subtitles.write_vtt(tmp_path / "a.vtt", [(0.0, 2.0, "a < b & c")], "en", SegmentRules())
    assert "a &lt; b &amp; c" in path.read_text(encoding="utf-8")
    assert read_cues(path)[0].text == "a < b & c"


# --- Yarım kalan ve kilitli video çıktıları ---


def test_failed_encode_leaves_old_output(monkeypatch, tmp_path):
    out = tmp_path / "v.tr.yakilmis.mp4"
    out.write_bytes(b"eski")

    def broken(partial):
        partial.write_bytes(b"yar")
        raise media.MediaError("durdu")

    with pytest.raises(media.MediaError):
        media._encode(out, broken)
    assert out.read_bytes() == b"eski" and list(tmp_path.iterdir()) == [out]
    assert media._encode(out, lambda p: p.write_bytes(b"yeni")) == out
    assert out.read_bytes() == b"yeni" and list(tmp_path.iterdir()) == [out]


def test_output_open_elsewhere_gets_new_name(monkeypatch, tmp_path):
    out = tmp_path / "v.mp4"
    out.write_bytes(b"eski")
    real = media.os.replace

    def replace(src, dst):
        if Path(dst) == out:
            raise PermissionError(13, "kullanımda")
        real(src, dst)

    monkeypatch.setattr(media.os, "replace", replace)
    written = media._encode(out, lambda p: p.write_bytes(b"yeni"))
    assert written.name == "v (2).mp4" and written.read_bytes() == b"yeni" and out.read_bytes() == b"eski"


def test_only_own_partials_are_removed(tmp_path):
    names = ["v.tr.yakilmis.yarim.mp4", "v.altyazili.yarim.mkv", "v.tr.yakilmis.mp4", "v.mp4", "w.x.yarim.mp4",
             "v.yarim.txt"]
    for name in names:
        (tmp_path / name).write_bytes(b"")
    assert media.remove_partials(tmp_path) == 0  # ne ad ne zaman verilmiş: hiçbirine dokunma
    assert media.remove_partials(tmp_path, "v") == 2
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(names[2:])
    assert [Path(p).name for p in jobs.media_files_in(tmp_path)] == ["v.mp4"]


def test_audio_file_skips_burning_but_writes_the_rest(monkeypatch, tmp_path):
    audio = tmp_path / "ses.mp3"
    audio.write_bytes(b"x")
    monkeypatch.setattr(media, "probe", lambda p, *a: media.MediaInfo(Path(p), 10.0, "mp3", False, True))
    monkeypatch.setattr(media, "find_ffmpeg", lambda *a: media.FFmpegPaths("ffmpeg"))
    settings = config.Settings(outputs=["srt", "hard"], target_langs=[])
    written = pipeline.export_project(_project(audio, "One."), settings)
    assert [p.name for p in written] == ["ses.en.srt"]
    settings.outputs = ["hard"]
    with pytest.raises(ValueError, match="yalnızca ses"):
        pipeline.export_project(_project(audio, "One."), settings)


# --- Pencere: iş sürerken ---


class FakeWorker:
    def __init__(self):
        self.started, self.running, self.cancelled, self.keep_alive = [], False, False, False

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


@pytest.fixture
def win(qtbot, monkeypatch, tmp_path):
    from otoaltyazi.ui.main_window import MainWindow

    boxes = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: boxes.append(a[2]))
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: boxes.append(a[2]))
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: boxes.append(a[2]) or QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Discard)
    window = MainWindow()
    qtbot.addWidget(window)
    window.worker, window.boxes = FakeWorker(), boxes
    monkeypatch.setattr(window, "_engine_ready", lambda *a: True)
    for name in ("a", "b"):
        (tmp_path / f"{name}.mp4").write_bytes(b"x")
        project = _project(tmp_path / f"{name}.mp4", f"{name} one.", f"{name} two.")
        project.translations["tr"] = TranslationTrack("x", ["bir", "iki"], [c.text for c in project.cues])
        project.save(tmp_path / f"{name}.altyazi.json")
    window.load_project(tmp_path / "a.altyazi.json")
    yield window
    window.worker.running = False
    window.dirty = False


def test_other_project_cannot_open_while_job_runs(win, tmp_path):
    win.start_transcribe()
    assert win.worker.running
    win.load_project(tmp_path / "b.altyazi.json")
    win.set_media(str(tmp_path / "b.mp4"))
    assert Path(win.media_path).name == "a.mp4" and len(win.boxes) == 2
    win.worker.running = False
    win._on_finished(True, {"project": str(tmp_path / "a.altyazi.json"), "backup": "eski.json"}, "")
    assert "Önceki proje saklandı: eski.json" in win.log_view.toPlainText()
    win._queue.clear()
    win.load_project(tmp_path / "b.altyazi.json")
    assert Path(win.media_path).name == "b.mp4"


def test_rows_are_locked_while_translation_rewrites_them(win, tmp_path):
    from otoaltyazi.ui.cue_table import COL_TEXT

    model = win.cue_model
    index = model.index(0, COL_TEXT)
    assert model.setData(index, "düzenleme")
    win.start_translate()
    assert win.worker.started[-1][0] == "translate"
    assert not model.setData(index, "kaybolacaktı") and "düzenlenemez" in win.statusBar().currentMessage()
    assert not win.undo_action.isEnabled() and not win.delete_action.isEnabled()
    win.table.selectRow(0)
    win.delete_rows(), win.merge_rows(), win.split_row(), win.undo()
    assert [c.text for c in win.project.cues] == ["düzenleme", "a two."]
    win.worker.running = False
    win._on_finished(True, {}, "")
    assert not model.locked and win.undo_action.isEnabled() and win.delete_action.isEnabled()
    assert model.setData(index, "yine düzenlenir")


def test_rows_unlock_after_failed_job(win):
    win.start_translate()
    win.worker.running = False
    win._on_finished(False, {}, "hata")
    assert not win.cue_model.locked


def test_start_while_busy_goes_to_queue(win, qtbot, tmp_path):
    win.start_export()
    win.home.set_pending("file", str(tmp_path / "b.mp4"))
    win._start_pending(run_all=True)
    assert [Path(j.source).name for j in win.jobs.jobs] == ["b.mp4"] and win.jobs.running
    assert win.home.pending is None and len(win.worker.started) == 1
    win.worker.running = False
    win._on_finished(True, {"files": []}, "")
    qtbot.waitUntil(lambda: len(win.worker.started) == 2)
    assert win.worker.started[-1][:2] == ["run", str((tmp_path / "b.mp4").resolve())]
    win.home.set_pending("file", str(tmp_path / "a.mp4"))
    win._start_pending(run_all=False)  # kuyruk işi açık projeye dokunmaz: başka video açılabilir
    assert Path(win.media_path).name == "a.mp4"


def test_queue_without_translation_needs_no_engine(win, monkeypatch, tmp_path):
    asked = []
    monkeypatch.setattr(win, "_engine_ready", lambda s=None: asked.append(s.engine) or False)
    win.jobs.add(str(tmp_path / "a.mp4"), config.Settings(target_langs=[], outputs=["srt"]))
    assert win._queue_engines_ready() and not asked
    win.jobs.add(str(tmp_path / "b.mp4"), config.Settings(target_langs=["tr"], engine="llm"))
    assert not win._queue_engines_ready() and asked == ["llm"]


def test_same_named_videos_in_queue_warn(win, tmp_path):
    win.settings.output_dir = ""
    (tmp_path / "a.mkv").write_bytes(b"x")
    win.add_to_queue([str(tmp_path / "a.mp4"), str(tmp_path / "b.mp4")])
    assert not win.boxes
    win.add_to_queue([str(tmp_path / "a.mkv")])
    assert len(win.boxes) == 1 and "a.mkv" in win.boxes[0] and "b.mp4" not in win.boxes[0]


def test_link_job_remembers_downloaded_video(win, tmp_path):
    job = win.jobs.add("https://example.com/v", config.Settings())
    win._queue_job = job
    win._on_finished(True, {"project": str(tmp_path / "b.altyazi.json"), "media": str(tmp_path / "b.mp4")}, "")
    assert recent.load_recent()[0]["media"] == str(tmp_path / "b.mp4")


def test_close_keeps_job_if_user_stays(win, monkeypatch):
    from PySide6.QtGui import QCloseEvent

    win.start_export()
    monkeypatch.setattr(win, "_confirm_discard", lambda: False)
    event = QCloseEvent()
    win.closeEvent(event)
    assert not event.isAccepted() and not win.worker.cancelled


def test_problem_rows_follow_edits(win):
    from otoaltyazi.ui.cue_table import COL_TEXT

    model = win.cue_model
    model.set_language("tr")

    def fresh():
        return [r for r in range(model.rowCount()) if model.row_problems(r)]

    assert model.problem_rows() == fresh() == []
    model.setData(model.index(0, COL_TEXT), "changed, so its translation is stale")
    assert model.problem_rows() == fresh() == [0]
    model.undo_stack.undo()
    assert model.problem_rows() == fresh() == []
    model.rules = SegmentRules(max_cps=1.0)
    assert model.problem_rows() == fresh() == [0, 1]


# --- Kuyruk ve düzenleyicide açık proje ---


def _queue(win, source, tmp_path):
    win.settings.output_dir = ""
    win.jobs.add(str(source), config.Settings(target_langs=["tr"], outputs=["srt"], download_dir=str(tmp_path)))
    win.show_queue()
    win.set_queue_running(True)
    assert win.worker.started[-1][0] == "run"


def test_queue_redoing_the_open_video_updates_the_editor(win, tmp_path):
    from otoaltyazi.ui.cue_table import COL_TEXT

    path, model = tmp_path / "a.altyazi.json", win.cue_model
    assert model.setData(model.index(0, COL_TEXT), "düzenleme")
    _queue(win, tmp_path / "a.mp4", tmp_path)
    assert Project.load(path).cues[0].text == "düzenleme" and not win.dirty  # işçi kopyasını saklayabilsin
    assert not model.setData(model.index(0, COL_TEXT), "kaybolacaktı") and not win.undo_action.isEnabled()
    _project(tmp_path / "a.mp4", "Yeni transkript.").save(path)  # işçinin yazdığı
    assert win.save_project() and Project.load(path).cues[0].text == "Yeni transkript."
    win.worker.running = False
    win._on_finished(True, {"project": str(path), "files": []}, "")
    assert [c.text for c in win.project.cues] == ["Yeni transkript."]
    assert not win.dirty and not model.locked and win.stack.currentWidget() is win.queue_page
    assert win.save_project() and Project.load(path).cues[0].text == "Yeni transkript."


def test_other_queue_jobs_leave_the_editor_free(win, tmp_path):
    from otoaltyazi.ui.cue_table import COL_TEXT

    _queue(win, tmp_path / "b.mp4", tmp_path)
    assert win.cue_model.setData(win.cue_model.index(0, COL_TEXT), "düzenleme") and win.dirty
    win.load_project(tmp_path / "b.altyazi.json")  # şu an işlenen video: açılır ama düzenlenemez
    assert win.cue_model.locked
    win.load_project(tmp_path / "a.altyazi.json")
    assert not win.cue_model.locked
    win.worker.running = False
    win._on_finished(False, {}, "hata")
    assert not win.cue_model.locked and win.project.cues[0].text == "a one."


def test_link_job_on_the_open_video_keeps_unsaved_edits(win, tmp_path):
    from otoaltyazi.ui.cue_table import COL_TEXT

    path = tmp_path / "a.altyazi.json"
    _queue(win, "https://example.com/a", tmp_path)  # hangi videoya ineceği baştan bilinmez: kilit yok
    assert win.cue_model.setData(win.cue_model.index(0, COL_TEXT), "düzenleme")
    _project(tmp_path / "a.mp4", "Yeni transkript.").save(path)
    win.worker.running = False
    win._on_finished(True, {"project": str(path), "files": []}, "")
    assert win.project.cues[0].text == "Yeni transkript." and not win.dirty
    assert Project.load(tmp_path / "a.onceki.altyazi.json").cues[0].text == "düzenleme"
    assert "Önceki proje saklandı" in win.log_view.toPlainText()


# --- Kapanışta ve linkle başlayan işte yarım video ---


def test_closing_during_export_leaves_no_partial_video(win, tmp_path):
    win.settings.output_dir = ""
    win.start_export()
    half, other = tmp_path / "a.tr.yakilmis.yarim.mp4", tmp_path / "b.tr.yakilmis.yarim.mp4"
    half.write_bytes(b"x"), other.write_bytes(b"x")
    win.close()
    assert win.worker.cancelled and not half.exists() and other.exists()


def test_closing_during_queue_resumes_job_and_cleans(win, tmp_path):
    import os
    import time

    old, new = tmp_path / "eski.yarim.mp4", tmp_path / "yeni.tr.yakilmis.yarim.mp4"
    old.write_bytes(b"x")
    os.utime(old, (time.time() - 600,) * 2)
    _queue(win, "https://example.com/v", tmp_path)
    new.write_bytes(b"x")
    win.close()
    assert old.exists() and not new.exists()  # yalnızca bu iş başladıktan sonra yazılan
    assert [j.status for j in jobs.JobQueue(win.jobs.path).jobs] == [jobs.PENDING]
