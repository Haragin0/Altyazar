"""Ana pencerenin parçası: İş adımları (indirme, transkript, çeviri, dışa aktarma), işçi sinyalleri ve iş kuyruğu.

MainWindow bu sınıftan türer; kullanılan arayüz alanları main_window.py'de kurulur.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from .. import config, recent
from ..download import is_url
from ..media import find_partials, remove_partials
from ..models import Project
from ..pipeline import backup_path, default_project_path, output_dir_for, real_targets
from ..translate.nllb import model_ready
from ..jobs import PENDING, RUNNING, Job, media_files_in
from . import motion, ui_state
from .window_project import VIDEO_FILTER

log = logging.getLogger(__name__)


STAGE_NAMES = {
    "download": "İndiriliyor",
    "transcribe": "Transkript çıkarılıyor",
    "translate": "Çevriliyor",
    "export": "Dışa aktarılıyor",
}


class JobsMixin:
    """İş adımları (indirme, transkript, çeviri, dışa aktarma), işçi sinyalleri ve iş kuyruğu."""

    # ------------------------------------------------------------------ İş adımları

    def _update_actions(self) -> None:
        busy = self.worker.is_running()
        has_media = bool(self.media_path)
        has_project = self.project is not None
        has_url = is_url(self.url_edit.text().strip())
        editable = has_project and not self.cue_model.locked
        self.transcribe_action.setEnabled(not busy and (has_media or has_url))
        self.translate_action.setEnabled(not busy and has_project)
        self.export_action.setEnabled(not busy and has_project)
        self.auto_action.setEnabled(not busy and (has_media or has_url))
        self.cancel_btn.setEnabled(busy)
        self.job_pill.setVisible(busy)
        self.table_info.setVisible(not busy and bool(self.table_info.text()))
        self.save_action.setEnabled(has_project)
        self.import_subs_action.setEnabled(not busy)
        self.delete_action.setEnabled(editable)
        self.merge_action.setEnabled(editable)
        self.split_action.setEnabled(editable)
        self.insert_action.setEnabled(editable)
        self.shift_action.setEnabled(editable and bool(self.project and self.project.cues))
        self.locate_action.setEnabled(editable and not busy)
        self.shots_action.setEnabled(not busy and has_project)
        self.shorten_action.setEnabled(not busy and has_project)
        self.next_problem_action.setEnabled(has_project)
        self.prev_problem_action.setEnabled(has_project)
        self.next_suspect_action.setEnabled(has_project)
        self.prev_suspect_action.setEnabled(has_project)
        self.classify_action.setEnabled(not busy and has_project and bool(self.project and self.project.suspects))
        self.timeline.retranscribe_enabled = not busy and has_project
        self.rail.glossary_btn.setEnabled(not busy and has_project)
        self.glossary_action.setEnabled(not busy and has_project)
        self.diarize_action.setEnabled(not busy and has_project)
        self.speaker_names_action.setEnabled(not busy and has_project)
        self.line_panel.set_busy(busy)
        self.burn_preview_btn.setEnabled(has_project)
        self.burn_preview_action.setEnabled(has_project)
        self._update_primary()

    def _run_queue(self, steps: list[Callable[[], bool]]) -> None:
        if self.worker.is_running():
            return
        self._queue = list(steps)
        self._next_step()

    def _next_step(self) -> None:
        while self._queue:
            step = self._queue.pop(0)
            if step():  # iş başlatıldıysa bitmesini bekle
                self._update_actions()
                return
        self._update_actions()
        self._pump_queue()  # düzenleyicinin işleri bitti: bekleyen kuyruk sürer

    def _editor_busy(self) -> bool:
        """Düzenleyicideki video için bir iş sürüyor mu (kuyruk işi sayılmaz; o açık projeye dokunmaz)."""
        return self.worker.is_running() and self._queue_job is None

    def _refuse_while_busy(self) -> bool:
        """Düzenleyicinin işi sürerken başka video açılamaz: sonuç yanlış projeye uygulanırdı. True: reddedildi."""
        if not self._editor_busy():
            return False
        QMessageBox.information(
            self, "İş sürüyor", "Düzenleyicideki videoda bir iş sürüyor. Başka bir video ya da proje açmak için "
                                "bitmesini bekleyin ya da işi iptal edin.")
        return True

    def _set_locked(self, locked: bool) -> None:
        if self.cue_model.locked != locked:
            self.cue_model.locked = locked
            self._update_undo_actions()

    def _on_edit_blocked(self) -> None:
        self.statusBar().showMessage("İş sürerken satırlar düzenlenemez; bitince ya da iptal edince "
                                     "düzenleyebilirsiniz.", 5000)

    def _start(self, args: list[str], on_result: Callable[[dict], None], label: str, locks: bool = False) -> bool:
        """locks: iş bitince satırlar işçinin yazdığı projeden alınacak; o zamana kadar düzenleme kapalı."""
        self._on_result = on_result
        self._set_locked(locks)
        self.progress.setRange(0, 0)
        self.stage_label.setText(label)
        self._log(f"▶ {label}")
        self.worker.start_cli(args)
        return True

    # --- Adım fonksiyonları (True = iş başladı) ---

    def _step_download(self) -> bool:
        url = self.url_edit.text().strip()
        if not is_url(url):
            if not self.media_path:
                QMessageBox.information(self, "Kaynak yok", "Önce bir video dosyası seçin ya da link yapıştırın.")
                self._queue.clear()
            return False
        if not self._confirm_discard():
            self._queue.clear()
            return False
        self._sync_settings()

        def done(result: dict) -> None:
            self.url_edit.clear()
            media = result.get("media")
            if media:
                self.set_media(media, offer_project=False)

        return self._start(["download", url], done, "İndiriliyor")

    def _step_transcribe(self) -> bool:
        if not self.media_path:
            self._queue.clear()
            return False
        if self.project is not None and self.dirty:
            answer = QMessageBox.question(
                self, "Transkript yeniden çıkarılsın mı?",
                "Yeni transkript, listedeki düzenlemelerin üzerine yazılacak. Devam edilsin mi?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self._queue.clear()
                return False
        self._sync_settings()
        path = default_project_path(self.media_path, self.settings)

        def done(result: dict) -> None:
            self.dirty = False
            self.load_project(Path(result.get("project", path)), ask=False)
            self._note_backup(result)

        args = ["transcribe", self.media_path, "--project", str(path)]
        same_media = self.project is not None and (
            Path(self.project.media_path).resolve() == Path(self.media_path).resolve())
        if same_media and (self.project.glossary or self.project.media_info):
            # Sözlük (kaydedilmemiş olsa bile) ve video bilgisi yeni transkripte taşınır.
            keep = config.cache_dir() / "onceki-proje.altyazi.json"
            try:
                Project(media_path=self.project.media_path, source_url=self.project.source_url,
                        language=self.project.language, media_info=self.project.media_info,
                        glossary=self.project.glossary).save(keep)
                args += ["--keep-from", str(keep)]
            except OSError as exc:
                self._log(f"Uyarı: sözlük yeni transkripte taşınamadı: {exc}")
        return self._start(args, done, "Transkript çıkarılıyor", locks=True)

    def _note_backup(self, result: dict) -> None:
        """Üzerine yazılan eski projenin kopyası alındıysa yerini söyler."""
        if result.get("backup"):
            message = f"Önceki proje saklandı: {result['backup']}"
            self._log(message)
            self.statusBar().showMessage(message, 10000)

    def _step_translate(self) -> bool:
        if self.project is None:
            self._queue.clear()
            return False
        self._sync_settings()
        if not real_targets(self.project, self.settings):
            self._log("Çeviri atlandı: hedef dil seçilmedi ya da kaynak dille aynı.")
            return False
        if not self._engine_ready():
            self._queue.clear()
            return False
        if not self.save_project():
            self._queue.clear()
            return False
        assert self.project_path is not None
        path = self.project_path
        first_target = real_targets(self.project, self.settings)[0]

        def done(_result: dict) -> None:
            self._take_job_result(path, "çeviri")
            self._set_combo(self.view_lang_combo, first_target)
            self.player.show_language(first_target)

        return self._start(["translate", "--project", str(path)], done, "Çevriliyor", locks=True)

    def _step_export(self) -> bool:
        if self.project is None:
            self._queue.clear()
            return False
        self._sync_settings()
        if not self.settings.outputs:
            QMessageBox.information(self, "Çıktı seçilmedi", "Soldaki panelden en az bir çıktı türü seçin.")
            self._queue.clear()
            return False
        if not self.save_project():
            self._queue.clear()
            return False
        assert self.project_path is not None

        def done(result: dict) -> None:
            files = result.get("files", [])
            self._last_outputs = files
            for f in files:
                self._log(f"  ✓ {f}")
            box = QMessageBox(self)
            box.setWindowTitle("Dışa aktarma tamamlandı")
            box.setIcon(QMessageBox.Icon.Information)
            box.setText(f"{len(files)} dosya oluşturuldu.")
            box.setDetailedText("\n".join(files))
            open_btn = box.addButton("Klasörü aç", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Ok)
            box.exec()
            if box.clickedButton() is open_btn:
                self.open_output_dir()

        return self._start(["export", "--project", str(self.project_path)], done, "Dışa aktarılıyor")

    def _engine_ready(self, settings: config.Settings | None = None) -> bool:
        """Çeviri motoru kullanılabilir mi (değilse hazırlamayı önerir). settings: kuyruk işininkiler."""
        settings = settings or self.settings
        engine = settings.engine
        if engine == "nllb":
            if model_ready(settings.resolved_models_dir() / settings.nllb_model):
                return True
            answer = QMessageBox.question(
                self, "Çeviri modeli hazır değil",
                "Çevrimdışı çeviri modeli henüz indirilmedi. Şimdi hazırlansın mı? (bir kerelik, birkaç GB)",
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.open_nllb_prepare()
            return False
        if engine == "llm":
            from ..translate.llm import model_ready as llm_ready

            if llm_ready(settings.resolved_models_dir(), settings.llm_model):
                return True
            answer = QMessageBox.question(
                self, "Yerel dil modeli hazır değil",
                "Yerel dil modeli henüz indirilmedi. Şimdi hazırlansın mı? (bir kerelik, ~5,5 GB)",
            )
            if answer == QMessageBox.StandardButton.Yes:
                self.open_llm_prepare()
            return False
        if config.get_deepl_key():
            return True
        QMessageBox.information(self, "DeepL anahtarı gerekli",
                                "DeepL ile çeviri için Ayarlar → Çeviri bölümüne API anahtarınızı girin.")
        self.open_settings()
        return bool(config.get_deepl_key())

    # --- Düğmeler ---

    def download_url(self) -> None:
        self._run_queue([self._step_download])

    def start_transcribe(self) -> None:
        steps = []
        if is_url(self.url_edit.text().strip()):
            steps.append(self._step_download)
        steps.append(self._step_transcribe)
        self._run_queue(steps)

    def start_translate(self) -> None:
        self._run_queue([self._step_translate])

    def start_export(self) -> None:
        self._run_queue([self._step_export])

    def start_all(self) -> None:
        steps: list[Callable[[], bool]] = []
        if is_url(self.url_edit.text().strip()):
            steps.append(self._step_download)
            steps.append(self._step_transcribe)
        elif self.project is None:
            steps.append(self._step_transcribe)
        steps += [self._step_translate, self._step_export]
        self._run_queue(steps)

    def cancel_job(self) -> None:
        self._queue.clear()
        if self._queue_job is not None:
            self.jobs.running = False  # kuyruk işi iptal edilince kuyruk da duraklar
        self.worker.cancel()

    # --- İşçi sinyalleri ---

    def _on_progress(self, stage: str, value: float, message: str) -> None:
        if self._queue_job is not None:
            self._queue_job.set_stage(stage, value, message)
            self.queue_page.update_job(self._queue_job)
        label = STAGE_NAMES.get(stage, stage)
        if self._queue_job is not None:
            label = f"Kuyruk: {self._queue_job.name} · {label}"
        if value < 0:
            self.progress.setRange(0, 0)
        else:
            self.progress.setRange(0, 1000)
            self.progress.setValue(int(value * 1000))
            label += f" %{value * 100:.0f}"
        self.stage_label.setText(label)
        if message:
            self.statusBar().showMessage(message)

    @staticmethod
    def _partials_of(source: str, settings: config.Settings, since: float = 0.0) -> dict:
        """Kaynağın yarım video dosyalarını bulan/silen işlevlere verilecekler.

        Linkten başlayan işte indirilen videonun adı bilinmez: işin başından (since) beri yazılanlara bakılır.
        """
        if is_url(source):
            return {"folder": output_dir_for(settings.resolved_download_dir() / "video", settings), "since": since}
        return {"folder": output_dir_for(source, settings), "stem": Path(source).stem}

    def _clean_partials(self, source: str, settings: config.Settings, since: float = 0.0) -> int:
        """İptal edilen dışa aktarmadan kalan yarım video dosyasını siler (yalnızca .yarim.mp4/.mkv)."""
        if not source or self.worker.is_running():
            return 0
        return remove_partials(**self._partials_of(source, settings, since))

    def _clean_after_cancel(self, source: str, settings: config.Settings, since: float = 0.0) -> None:
        for delay in (500, 4000):  # ffmpeg dosyayı hemen bırakmayabilir
            QTimer.singleShot(delay, self, lambda: self._clean_partials(source, settings, since))

    def _stop_job_for_exit(self) -> None:
        """Uygulama kapanırken süren işi durdurur ve yarım video dosyasını siler (zamanlayıcılar artık çalışmaz).

        Kuyruk işinin durumu değiştirilmez: sonraki açılışta yeniden "bekliyor" olur.
        """
        job = self._queue_job
        source, settings = (job.source, job.settings_obj()) if job is not None else (self.media_path, self.settings)
        self._queue.clear()
        self.worker.stop()
        if not source:
            return
        wanted = self._partials_of(source, settings, self._queue_started)
        for _ in range(10):  # ffmpeg dosyayı hemen bırakmayabilir
            if not find_partials(**wanted):
                return
            remove_partials(**wanted)
            time.sleep(0.2)

    def _on_finished(self, ok: bool, result: dict, error: str) -> None:
        if self._queue_job is not None:  # kuyruk işi: hata kutusu yok, sıradakine geçilir
            self._finish_queue_job(ok, result, error)
            self._update_actions()
            QTimer.singleShot(0, self._pump_queue)
            return
        self.progress.setRange(0, 1000)
        self._set_locked(False)
        callback, self._on_result = self._on_result, None
        if ok:
            self.progress.setValue(1000)
            self.stage_label.setText("Tamamlandı")
            self.statusBar().clearMessage()
            if callback:
                try:
                    callback(result)
                except Exception as exc:  # arayüz geri çağrısı hatası işi bozmasın
                    log.exception("Sonuç işlenemedi")
                    self._log(f"Sonuç işlenemedi: {exc}")
            QTimer.singleShot(0, self._next_step)
        else:
            self.progress.setValue(0)
            self._queue.clear()
            if self._line_request is not None:
                self._line_request = None
                self.line_panel.set_busy(False, "İptal edildi." if self.worker.cancelled else "Çeviri alınamadı.")
            self.stage_label.setText("İptal edildi" if self.worker.cancelled else "Hata")
            self._log(f"✗ {error}")
            if self.worker.cancelled:
                self._clean_after_cancel(self.media_path, config.Settings.from_dict(self.settings.to_dict()))
            if not self.worker.cancelled:
                QMessageBox.warning(self, "İşlem başarısız", error)
            QTimer.singleShot(0, self._pump_queue)
        self._update_actions()

    def _log(self, text: str) -> None:
        self.log_view.appendPlainText(text)

    # ------------------------------------------------------------------ İş kuyruğu

    def show_queue(self) -> None:
        self.queue_page.refresh()
        motion.fade_to(self.stack, self.queue_page)

    def _update_queue_button(self) -> None:
        c = self.jobs.counts()
        waiting = c["bekliyor"] + c["calisiyor"]
        self.home.queue_btn.setText(f"İş kuyruğu ({waiting})" if waiting else "İş kuyruğu")

    def add_to_queue(self, sources: list[str]) -> int:
        """Kaynakları, şu anki ayarların kopyasıyla kuyruğa ekler ve kuyruk sayfasını gösterir."""
        self._sync_settings()
        added = sum(1 for s in sources if self.jobs.add(s, self.settings) is not None)
        skipped = len(sources) - added
        note = f"Kuyruğa {added} iş eklendi."
        if skipped:
            note += f" {skipped} tanesi zaten kuyrukta bekliyordu."
        self.statusBar().showMessage(note, 5000)
        self._log(note)
        self._update_queue_button()
        self.show_queue()
        self._warn_same_outputs()
        return added

    def _warn_same_outputs(self) -> None:
        """Aynı klasöre aynı adla çıktı yazacak videolar (a.mp4 ve a.mkv gibi) birbirinin üzerine yazar."""
        groups: dict[str, list[str]] = {}
        for job in self.jobs.jobs:
            if job.status in (PENDING, RUNNING) and not is_url(job.source):
                target = str(default_project_path(job.source, job.settings_obj())).lower()
                groups.setdefault(target, []).append(job.source)
        clashes = [sources for sources in groups.values() if len(sources) > 1]
        if not clashes or clashes == self._warned_clashes:
            return
        self._warned_clashes = clashes
        listing = "\n\n".join("\n".join(sources) for sources in clashes[:5])
        QMessageBox.warning(
            self, "Aynı adlı videolar",
            "Bu videoların çıktıları aynı klasöre aynı adla yazılır; sonra işlenen öncekinin altyazılarının "
            f"üzerine yazar:\n\n{listing}\n\nBirini kuyruktan çıkarın, adını değiştirin ya da farklı bir çıktı "
            "klasörüyle ekleyin.")

    def _offer_queue(self, kind: str, value: str, run_all: bool) -> None:
        """İş sürerken ana ekrandan başlatılan video: "Yalnızca aç" beklemeli, Başlat kuyruğa ekler."""
        if not run_all:
            QMessageBox.information(self, "İş sürüyor", "Şu anda bir iş sürüyor; bitince yeniden deneyin.")
            return
        name = value if kind == "url" else Path(value).name
        answer = QMessageBox.question(
            self, "İş sürüyor", f"Şu anda bir iş sürüyor. “{name}” iş kuyruğuna eklensin mi?\n\n"
                                "Süren iş bitince, şimdiki ayarlarla işlenir.")
        if answer != QMessageBox.StandardButton.Yes:
            return  # video ana ekranda bekler
        self.home.close_new()
        self.home.clear_pending()
        waiting = self.jobs.next_pending() is not None
        added = self.add_to_queue([value])
        if added and not waiting and not self.jobs.running and self._queue_engines_ready():
            self.jobs.running = True  # kuyrukta duraklatılmış başka iş yok: süren iş bitince kendiliğinden başlar
            self._queue_ran = 0
            self.queue_page.refresh()

    def _queue_engines_ready(self) -> bool:
        """Bekleyen işlerin kullanacağı çeviri motorları hazır mı (çevirisiz işler motor istemez)."""
        seen = set()
        for job in self.jobs.jobs:
            settings = job.settings_obj()
            key = (settings.engine, settings.nllb_model, settings.llm_model)
            if job.status != PENDING or not settings.target_langs or key in seen:
                continue
            seen.add(key)
            if not self._engine_ready(settings):
                return False
        return True

    def _queue_add_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Kuyruğa eklenecek dosyalar",
                                                ui_state.start_dir("video"), VIDEO_FILTER)
        if paths:
            ui_state.remember_dir("video", paths[0])
            self.add_to_queue(paths)

    def _queue_add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Kuyruğa eklenecek klasör",
                                                  ui_state.start_dir("video"))
        if not folder:
            return
        ui_state.remember_dir("video", folder)
        files = media_files_in(folder)
        if files:
            self.add_to_queue(files)
        else:
            QMessageBox.information(self, "Klasör boş", "Bu klasörde video ya da ses dosyası bulunamadı.")

    def set_queue_running(self, running: bool) -> None:
        if running and not self._queue_engines_ready():
            return
        self.jobs.running = running
        if running:
            self._queue_ran = 0
            self._pump_queue()
        else:
            self.statusBar().showMessage("Kuyruk duraklatıldı; çalışan iş bitince yenisi başlamayacak.", 5000)
        self.queue_page.refresh()

    def _queue_cancel_current(self) -> None:
        if self._queue_job is not None:
            self.jobs.running = False  # iptal kuyruğu da duraklatır
            self.worker.cancel()

    def _pump_queue(self) -> None:
        """Kuyruk çalışıyorsa ve işçi boşsa sıradaki işi başlatır."""
        if not self.jobs.running or self.worker.is_running() or self._queue:
            return
        job = self.jobs.next_pending()
        if job is None:
            self.jobs.running = False
            if self._queue_ran:
                c = self.jobs.counts()
                note = f"Kuyruk tamamlandı: {c['bitti']} iş bitti"
                note += f", {c['hata']} iş hatalı." if c["hata"] else "."
                self._log(note)
                self.statusBar().showMessage(note, 10000)
                QApplication.alert(self)  # görev çubuğunda dikkat çek
            self.queue_page.refresh()
            self._update_queue_button()
            return
        if self._claims_open_project(job):
            # Düzenleyicide açık proje yeniden işlenecek: düzenlemeler önce dosyaya yazılır (işçi kopyasını
            # saklar), iş bitene kadar satırlar kilitlenir ve sonunda yeni hâli açılır.
            if self.dirty:
                self.save_project(quiet=True)
            self._set_locked(True)
            self.statusBar().showMessage("Düzenleyicideki video kuyrukta yeniden işleniyor; bitince yeni hâli "
                                         "açılacak.", 8000)
        args = self.jobs.start_job(job, config.cache_dir() / "kuyruk")
        self._queue_job = job
        self._queue_started = time.time()
        self._on_result = None
        self.progress.setRange(0, 0)
        self.stage_label.setText(f"Kuyruk: {job.name}")
        self._log(f"▶ Kuyruk: {job.name} ({job.summary()})")
        self.worker.start_cli(args)
        self.queue_page.refresh()
        self._update_queue_button()
        self._update_actions()

    def _claims_open_project(self, job: Job | None) -> bool:
        """Kuyruk işi, düzenleyicide açık olan proje dosyasını yeniden yazacak mı?"""
        if job is None or self.project is None or self.project_path is None or is_url(job.source):
            return False
        return default_project_path(job.source, job.settings_obj()).resolve() == self.project_path.resolve()

    def _reload_if_open(self, path: str) -> None:
        """Kuyruğun yeniden yazdığı proje düzenleyicide açıksa yeni hâlini açar; yoksa sonraki kaydetme onu ezerdi."""
        if (not path or self.project is None or self.project_path is None
                or Path(path).resolve() != self.project_path.resolve()):
            return
        if self.dirty:  # ör. aynı linkin yeniden işlenmesi: baştan bilinemediği için kilitlenmemişti
            copy = backup_path(self.project_path)
            try:
                self.project.save(copy)
            except OSError as exc:
                self._log(f"Kaydedilmemiş düzenlemeler saklanamadı ({copy}): {exc}")
                return
            self._note_backup({"backup": str(copy)})
        self.load_project(Path(path), ask=False, show=False)
        self._log("Düzenleyicide açık olan proje kuyrukta yeniden işlendi; yeni hâli açıldı.")

    def _finish_queue_job(self, ok: bool, result: dict, error: str) -> None:
        job, self._queue_job = self._queue_job, None
        assert job is not None
        self._set_locked(False)
        self.jobs.finish_job(job, ok, result, error, cancelled=self.worker.cancelled)
        self._queue_ran += 1
        self.progress.setRange(0, 1000)
        self.progress.setValue(1000 if ok else 0)
        self.stage_label.setText("Tamamlandı" if ok else ("İptal edildi" if self.worker.cancelled else "Hata"))
        self._log(f"  {'✓' if ok else '✗'} {job.name}" + ("" if ok else f": {error}"))
        if ok and job.project:
            recent.remember(job.project, result.get("media") or ("" if is_url(job.source) else job.source))
        if ok:
            self._note_backup(result)
            self._reload_if_open(job.project)
        elif self.worker.cancelled:
            self._clean_after_cancel(job.source, job.settings_obj(), self._queue_started)
        self.queue_page.refresh()
        self._update_queue_button()
