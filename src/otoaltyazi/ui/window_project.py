"""Ana pencerenin parçası: Kaynak ve proje: video/proje açma, altyazı içe aktarma, kaydetme, otomatik kaydetme ve kurtarma, geri alma.

MainWindow bu sınıftan türer; kullanılan arayüz alanları main_window.py'de kurulur.
"""

from __future__ import annotations

from pathlib import Path
import logging

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox

from .. import APP_DISPLAY_NAME, languages, recent, recovery
from ..importsub import SUBTITLE_FILTER, SubtitleImportError
from ..models import PROJECT_SUFFIX, Project
from ..pipeline import default_project_path
from . import ui_state

log = logging.getLogger(__name__)


VIDEO_FILTER = (
    "Video ve ses (*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.wmv *.flv *.ts *.mpg *.mpeg "
    "*.mp3 *.wav *.m4a *.aac *.flac *.ogg *.opus);;Tüm dosyalar (*)"
)


class ProjectMixin:
    """Kaynak ve proje: video/proje açma, altyazı içe aktarma, kaydetme, otomatik kaydetme ve kurtarma, geri alma."""

    # ------------------------------------------------------------------ Kaynak / proje

    def open_media_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Video ya da ses dosyası seç", ui_state.start_dir("video"),
                                              VIDEO_FILTER)
        if path:
            ui_state.remember_dir("video", path)
            if self.stack.currentWidget() is self.home:  # ana ekranda Başlat'a kadar bekler
                self.home.set_pending("file", path)
            else:
                self.set_media(path)

    def open_project_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Proje aç", ui_state.start_dir("proje"),
                                              f"Altyazı projesi (*{PROJECT_SUFFIX})")
        if path:
            ui_state.remember_dir("proje", path)
            self.load_project(Path(path))

    def import_subtitles_dialog(self) -> None:
        """Altyazı dosyası seçtirir (video açık değilse önce videoyu) ve projeye aktarır."""
        if self.worker.is_running():
            return
        if not self.media_path:
            QMessageBox.information(self, "Önce video", "Altyazının ait olduğu videoyu seçin; ardından altyazı "
                                                       "dosyasını seçeceksiniz.")
            path, _ = QFileDialog.getOpenFileName(self, "Video ya da ses dosyası seç",
                                                  ui_state.start_dir("video"), VIDEO_FILTER)
            if not path:
                return
            ui_state.remember_dir("video", path)
            self.set_media(path)
            if not self.media_path:  # kaydedilmemiş değişiklikler yüzünden vazgeçildi
                return
        start = str(Path(self.media_path).parent)
        path, _ = QFileDialog.getOpenFileName(self, "Altyazı dosyası seç", start, SUBTITLE_FILTER)
        if path:
            self.import_subtitles(Path(path))

    def _ask_subtitle_language(self, name: str, count: int, guess: str | None) -> str | None:
        options = languages.source_languages()
        labels = [f"{lang.name} ({lang.code})" for lang in options]
        default = guess or (self.project.language if self.project else "") or self.settings.source_lang
        current = next((i for i, lang in enumerate(options) if languages.same_language(lang.code, default)), 0)
        note = "dosya adından ya da yazıdan tahmin edildi" if guess else "tahmin edilemedi, lütfen seçin"
        label, ok = QInputDialog.getItem(self, "Altyazının dili", f"{name}: {count} satır.\nAltyazının dili "
                                         f"({note}):", labels, current, False)
        if not ok:
            return None
        lang = options[labels.index(label)]
        return lang.whisper or lang.code

    def import_subtitles(self, path: Path) -> bool:
        """Altyazı dosyasının satırlarını açık videonun projesi yapar (transkriptin yerine)."""
        from ..importsub import guess_language, project_from_subtitles, read_cues

        if not self.media_path or self.worker.is_running():
            return False
        try:
            cues = read_cues(path)
        except SubtitleImportError as exc:
            QMessageBox.warning(self, "Altyazı okunamadı", str(exc))
            return False
        if not cues:
            QMessageBox.warning(self, "Altyazı boş", f"{path.name} içinde konuşma satırı bulunamadı.")
            return False
        lang = self._ask_subtitle_language(path.name, len(cues), guess_language(path, cues))
        if not lang:
            return False
        same = self.project is not None and Path(self.project.media_path).resolve() == Path(self.media_path).resolve()
        try:
            new = project_from_subtitles(self.media_path, path, lang, self.project if same else None)
        except SubtitleImportError as exc:
            QMessageBox.warning(self, "Altyazı okunamadı", str(exc))
            return False
        message = f"{path.name}: {len(new.cues)} satır ({languages.name_of(lang)}) içe aktarıldı."
        if same and languages.same_language(self.project.language, lang):
            # Aynı dil: satırlar değişir, çeviriler (eski satırlara göreydi) ve işaretler bırakılır; Ctrl+Z geri alır.
            new.speaker_names = []
            if not self.cue_model.replace_contents(new, "altyazı dosyasını içe aktarma"):
                return False
            self.project.whisper_model = new.whisper_model
            self.dirty = True
            self._refresh_view_langs()
            self._update_actions()
            self._update_table_info()
            self.timeline.set_project(self.project)
        else:
            if same and self.project.cues:
                answer = QMessageBox.question(
                    self, "Satırlar değiştirilsin mi?",
                    f"Projedeki {len(self.project.cues)} satır ve çevirileri, altyazı dosyasındaki satırlarla "
                    "değiştirilecek. Dil değiştiği için bu adım geri alınamaz. Devam edilsin mi?")
                if answer != QMessageBox.StandardButton.Yes:
                    return False
            elif not self._confirm_discard():
                return False
            self._sync_settings()
            self.project = new
            self.project_path = default_project_path(self.media_path, self.settings)
            self.dirty = True
            self._show_project()
        self._log(message + " Kaydetmek için Ctrl+S; çevirmek için Çevir.")
        self.statusBar().showMessage(message, 8000)
        self._update_title()
        return True

    def set_media(self, path: str, offer_project: bool = True, auto_run: bool = False) -> None:
        """Videoyu açar; auto_run ise (proje açılmadıysa) tüm adımları başlatır."""
        if self._refuse_while_busy() or not self._confirm_discard():
            return
        self.show_editor()
        self.media_path = str(Path(path).resolve())
        self.project = None
        self.project_path = None
        self.dirty = False
        self.source_label.setText(Path(path).name)
        self.source_label.setToolTip(self.media_path)
        self.player.load(self.media_path)
        self._show_project()
        if offer_project:
            self._sync_settings()
            existing = default_project_path(self.media_path, self.settings)
            if existing.is_file():
                answer = QMessageBox.question(
                    self, "Önceki çalışma bulundu",
                    f"Bu video için kaydedilmiş bir proje var:\n{existing}\n\nAçılsın mı? "
                    "(Hayır derseniz transkript yeniden çıkarılabilir.)",
                )
                if answer == QMessageBox.StandardButton.Yes:
                    self.load_project(existing, ask=False)
        self._update_actions()
        if auto_run and self.project is None:
            self.start_all()

    def load_project(self, path: Path, ask: bool = True, show: bool = True) -> None:
        """show=False: proje düzenleyicide açılır ama o anki sayfadan (ör. kuyruk) ayrılmaz."""
        if ask and (self._refuse_while_busy() or not self._confirm_discard()):
            return
        try:
            project = Project.load(path)
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Proje açılamadı", f"{path}\n\n{exc}")
            return
        self._set_project(project, Path(path), dirty=False, show=show)
        recent.remember(path, project.media_path)
        item = recovery.find(path, project.media_path)
        if item is not None:
            if item.is_stale():
                item.discard()
            else:
                self.ask_recovery(item)

    def _set_project(self, project: Project, path: Path | None, dirty: bool, show: bool = True) -> None:
        moved = self._moved_next_to(project, path)
        if moved:
            self._log(f"Video projeyle birlikte taşınmış; yeni yerinde bulundu: {moved}")
            project.media_path = moved
        if self.media_path != str(Path(project.media_path).resolve()):
            self.media_path = project.media_path
            self.source_label.setText(Path(project.media_path).name)
            self.source_label.setToolTip(project.media_path)
            self.player.load(project.media_path)
            if not Path(project.media_path).is_file():
                self._log(f"Uyarı: projenin videosu bulunamadı: {project.media_path}")
        self.project = project
        self.project_path = path
        self.dirty = dirty
        self._autosaved = ""
        if show:
            self.show_editor()
        self._show_project()
        if moved:
            self._changed_outside_history()

    # --- Taşınmış video ---

    @staticmethod
    def _moved_next_to(project: Project, path: Path | None) -> str:
        """Video kayıtlı yerinde yok ama projeyle aynı klasördeyse (birlikte taşınmışlar) yeni yolu, yoksa ""."""
        if path is None or not project.media_path or Path(project.media_path).is_file():
            return ""
        near = Path(path).resolve().parent / Path(project.media_path).name
        return str(near) if near.is_file() else ""

    def locate_media(self) -> None:
        """Taşınan ya da adı değişen videonun yeni yerini sorar; altyazılar olduğu gibi kalır."""
        if self.project is None or self._refuse_while_busy():
            return
        if self.cue_model.locked:
            self._on_edit_blocked()
            return
        old = Path(self.media_path)
        path, _ = QFileDialog.getOpenFileName(self, f"Videonun yerini göster: {old.name}",
                                              str(old.parent) if old.parent.is_dir() else ui_state.start_dir("video"),
                                              VIDEO_FILTER)
        if path:
            ui_state.remember_dir("video", path)
            self.relink_media(path)

    def relink_media(self, path: str) -> bool:
        """Açık projeyi başka bir video dosyasına bağlar; süresi farklıysa önce sorar."""
        from ..media import MediaError, probe

        if self.project is None:
            return False
        path = str(Path(path).resolve())
        try:
            length = probe(path).duration
        except MediaError as exc:
            QMessageBox.warning(self, "Video açılamadı", str(exc))
            return False
        gap = length - self.project.duration
        if self.project.duration and length and abs(gap) > 2:
            answer = QMessageBox.question(
                self, "Süresi farklı",
                f"{Path(path).name}, projedeki videodan {abs(gap):.0f} sn {'uzun' if gap > 0 else 'kısa'}. "
                "Başka bir video olabilir; altyazılar sese uymayabilir. Yine de kullanılsın mı?")
            if answer != QMessageBox.StandardButton.Yes:
                return False
        self.project.media_path = self.media_path = path
        if length:
            self.project.duration = length
        self.source_label.setText(Path(path).name)
        self.source_label.setToolTip(path)
        self.player.load(path)
        self._load_waveform()
        self._changed_outside_history()
        self._update_actions()
        self._log(f"Projenin videosu değiştirildi: {path}")
        self.statusBar().showMessage("Proje bu videoya bağlandı. Kaydetmek için Ctrl+S.", 6000)
        return True

    def _changed_outside_history(self) -> None:
        """Geri alma geçmişinde olmayan değişiklik: geri alınarak "değişmemiş" hâle dönülemesin."""
        self.cue_model.undo_stack.resetClean()
        self.dirty = True
        self._update_title()

    # --- Otomatik kaydetme ve kurtarma ---

    def apply_autosave_settings(self) -> None:
        minutes = max(0, int(self.settings.autosave_minutes))
        if minutes:
            self._autosave_timer.start(minutes * 60_000)
        else:
            self._autosave_timer.stop()

    def autosave(self) -> bool:
        """Kaydedilmemiş değişiklik varsa kurtarma kopyası alır (ayara göre projeyi kaydeder)."""
        if self.project is None or not self.dirty:
            return False
        if self.settings.autosave_project and self.project_path is not None:
            return self.save_project(quiet=True)
        try:
            content = self.project.to_dict()
            text = repr(content)
            if text == self._autosaved:
                return False
            recovery.write(self.project, self.project_path)
        except (OSError, ValueError) as exc:
            log.warning("Kurtarma kopyası yazılamadı: %s", exc)
            return False
        self._autosaved = text
        self._autosave_key = (self.project_path, self.project.media_path)
        self.statusBar().showMessage("Kurtarma kopyası alındı (kaydetmek için Ctrl+S)", 3000)
        return True

    def _drop_recovery(self) -> None:
        """Değişiklikler kaydedildi ya da bilerek atıldı: kurtarma kopyası artık gereksiz."""
        keys = {self._autosave_key} if self._autosave_key else set()
        if self.project is not None:
            keys.add((self.project_path, self.project.media_path))
        for project_path, media_path in keys:
            recovery.remove(project_path, media_path)
            if project_path is not None:
                recovery.remove(None, media_path)  # kaydedilmeden önce alınmış kopya
        self._autosaved = ""
        self._autosave_key = None

    def offer_recovery(self) -> None:
        """Açılışta: düzgün kapanmamış bir oturumdan kalan kurtarma kopyası varsa geri yüklemeyi önerir."""
        items = recovery.pending()
        if items:
            self.ask_recovery(items[0], len(items) - 1)

    def ask_recovery(self, item: recovery.Recovery, others: int = 0) -> bool:
        when = item.saved_at.strftime("%d.%m.%Y %H:%M")
        text = (f"“{item.name}” için {when} tarihinde alınmış bir kurtarma kopyası var ({item.lines} satır). "
                "Uygulama düzgün kapanmadığı için bu değişiklikler kaydedilmemiş olabilir.\n\n"
                "Geri yüklerseniz kopya düzenleyicide açılır; kaydetmek için Ctrl+S.")
        if others:
            text += f"\n\nBaşka {others} kurtarma kopyası daha var; o projeler açılınca sorulur."
        box = QMessageBox(QMessageBox.Icon.Question, "Kaydedilmemiş çalışma bulundu", text, parent=self)
        restore = box.addButton("Geri yükle", QMessageBox.ButtonRole.AcceptRole)
        delete = box.addButton("Kopyayı sil", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Sonra", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(restore)
        box.exec()
        clicked = box.clickedButton()
        if clicked is delete:
            item.discard()
            return False
        if clicked is not restore or self._refuse_while_busy():
            return False
        try:
            project = item.load()
        except (OSError, ValueError, KeyError) as exc:
            QMessageBox.warning(self, "Kurtarma kopyası açılamadı", f"{item.path}\n\n{exc}")
            return False
        same = (self.project is not None and self.project_path is not None and item.project_path
                and Path(item.project_path).resolve() == self.project_path.resolve())
        if not same and not self._confirm_discard():
            return False
        self._set_project(project, Path(item.project_path) if item.project_path else None, dirty=True)
        self._update_title()
        message = f"Kurtarma kopyası geri yüklendi ({when}). Kaydetmek için Ctrl+S."
        self._log(message)
        self.statusBar().showMessage(message, 8000)
        return True

    def _show_project(self) -> None:
        self._swapping_project = True  # geçmişin sıfırlanması yeni projeyi "kaydedilmiş" yapmasın
        try:
            self.cue_model.set_project(self.project)  # geri alma geçmişi de sıfırlanır
        finally:
            self._swapping_project = False
        if self._queue_job is not None:
            self._set_locked(self._claims_open_project(self._queue_job))
        self.player.set_project(self.project)
        self.timeline.set_project(self.project)
        self._load_waveform()
        self._refresh_view_langs()
        self._update_title()
        self._update_engine_note()
        self._update_actions()
        self._update_table_info()

    def _update_table_info(self) -> None:
        """Başlıktaki proje bilgisi ve durum etiketi, süzgeç sayaçları ve ana düğme."""
        self._refresh_line_panel()
        busy = self.worker.is_running()
        if self.project is None:
            self.project_info.setText("")
            self.table_info.setText("")
            self.table_info.setToolTip("")
            self.table_info.hide()
            for key, label in (("all", "Tümü"), ("check", "Kontrol"), ("untranslated", "Çevrilmemiş")):
                self.filter_buttons[key].setText(label)
            self.filter_buttons["untranslated"].hide()
            self._update_primary()
            return
        cues = len(self.project.cues)
        info = f" · {cues} satır · {languages.name_of(self.project.language)}"
        if self.cue_model.lang:
            info += f" → {languages.name_of(self.cue_model.lang)}"
        self.project_info.setText(info)
        problems = self.cue_model.problem_rows()
        self.timeline.set_marked_rows(problems)
        count = len(problems)
        parts = [f"{count} satır kontrol bekliyor"] if count else []
        suspects = self.project.open_suspects()
        likely = set(self.project.open_suspects(likely_only=True))
        self.timeline.set_suspects(suspects, [s for s in suspects if s not in likely])
        if likely:
            parts.append(f"{len(likely)} olası atlanmış konuşma")
        self.table_info.setText(" · ".join(parts))
        self.table_info.setVisible(bool(parts) and not busy)
        untranslated = sum(1 for row in range(cues) if self.table.is_untranslated(row))
        self.filter_buttons["all"].setText(f"Tümü {cues}")
        self.filter_buttons["check"].setText(f"Kontrol {count}")
        self.filter_buttons["untranslated"].setText(f"Çevrilmemiş {untranslated}")
        self.filter_buttons["untranslated"].setVisible(bool(self.cue_model.lang))
        self._update_primary()
        self.table_info.setToolTip(
            "Tıklayınca sıradaki kontrol bekleyen satıra gider (F8; atlanmış konuşmalar için Ctrl+F8).\n\n"
            "Kontrol bekleyen satırlar: okuma hızı ya da satır kurallarını aşanlar, Whisper'ın emin olmadığı "
            "kelimeleri içerenler (kırmızı, altı çizili), şüpheli çeviriler (çevrilmemiş, tekrar eden, "
            "uzunluğu tuhaf ya da sözlük terimi kullanılmamış) ve orijinali değiştiği için yeniden çevrilecekler. "
            "F8 sonrakine, Shift+F8 öncekine gider.\n\nOlası atlanmış konuşma: konuşma ya da konuşma kadar "
            "yüksek ses olup hiç kelime çıkmamış bölgeler (zaman çizelgesinde turuncu kesikli). Ses "
            "sınıflandırıcının müzik, efekt ya da kahkaha saydıkları soluk noktalı çizilir ve sayılmaz. Ctrl+F8 ile "
            "gezin, dinleyin; konuşma varsa sağ tık → 'Bu aralığı yeniden çöz'. Shift ile sürükleyerek "
            "istediğiniz aralığı da seçip yeniden çözebilirsiniz.")

    # --- Geri al / yinele ---

    def undo(self) -> None:
        stack = self.cue_model.undo_stack
        if stack.canUndo() and not self.cue_model.locked:
            text = stack.undoText()
            stack.undo()
            self.statusBar().showMessage(f"Geri alındı: {text}", 4000)

    def redo(self) -> None:
        stack = self.cue_model.undo_stack
        if stack.canRedo() and not self.cue_model.locked:
            text = stack.redoText()
            stack.redo()
            self.statusBar().showMessage(f"Yinelendi: {text}", 4000)

    def _update_undo_actions(self, *_args) -> None:
        stack = self.cue_model.undo_stack
        free = not self.cue_model.locked
        self.undo_action.setEnabled(free and stack.canUndo())
        self.undo_action.setText(f"Geri al: {stack.undoText()}" if stack.canUndo() else "Geri al")
        self.redo_action.setEnabled(free and stack.canRedo())
        self.redo_action.setText(f"Yinele: {stack.redoText()}" if stack.canRedo() else "Yinele")

    def _on_clean_changed(self, clean: bool) -> None:
        """Geri alınarak kaydedilmiş hâle dönülünce proje değişmemiş sayılır."""
        if self._swapping_project:
            return
        self.dirty = not clean
        if clean:
            self._drop_recovery()
        self._update_title()

    def _on_restored(self, row: int) -> None:
        """Geri alma / yineleme ya da işçi sonucu tüm projeyi değiştirdi: görünümleri yenile."""
        self._refresh_view_langs()  # bir çeviri izi eklenmiş ya da kaldırılmış olabilir
        self.player.refresh_languages()
        if 0 <= row < self.cue_model.rowCount():
            self._on_timeline_cue(row)
        self._refresh_line_panel()

    def _take_job_result(self, path: Path, label: str) -> None:
        """İşçinin yazdığı projeyi açık projeye geri alınabilir bir adım olarak uygular.

        Proje başka bir dosyaysa ya da okunamıyorsa düz açılır (geçmiş sıfırlanır).
        """
        try:
            new = Project.load(path)
        except (OSError, ValueError, KeyError):
            self.load_project(path, ask=False)
            return
        same = (self.project is not None and self.project_path is not None
                and self.project_path.resolve() == Path(path).resolve()
                and Path(new.media_path).resolve() == Path(self.project.media_path).resolve())
        if not same:
            self.load_project(path, ask=False)
            return
        self.cue_model.replace_contents(new, label)
        self.cue_model.undo_stack.setClean()  # dosyadaki hâl budur
        self.dirty = False
        recent.remember(path, new.media_path)
        self._update_title()
        self._update_actions()

    def save_project(self, quiet: bool = False) -> bool:
        """quiet: otomatik kaydetme; hata kutu yerine durum çubuğunda ve günlükte gösterilir."""
        if self.project is None:
            return True
        if self._claims_open_project(self._queue_job):  # satırlar kilitli: kaydedilecek yenilik yok, dosya işçinin
            self.statusBar().showMessage("Bu video kuyrukta yeniden işleniyor; bitince yeni hâli açılacak.", 5000)
            return True
        if self.project_path is None:
            self._sync_settings()
            self.project_path = default_project_path(self.project.media_path, self.settings)
        try:
            self.project_path.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(self.project_path)
        except OSError as exc:
            if quiet:
                self._log(f"Otomatik kaydetme başarısız: {self.project_path}: {exc}")
                self.statusBar().showMessage("Otomatik kaydetme başarısız; ayrıntı günlükte (Ctrl+L)", 8000)
            else:
                QMessageBox.warning(self, "Kaydedilemedi", f"{self.project_path}\n\n{exc}")
            return False
        self._drop_recovery()
        self.dirty = False
        self.cue_model.undo_stack.setClean()  # geri alınarak buraya dönülünce değişmemiş sayılır
        recent.remember(self.project_path, self.project.media_path)
        self._update_title()
        self.statusBar().showMessage(f"Kaydedildi: {self.project_path}", 4000)
        return True

    def _confirm_discard(self) -> bool:
        if not self.dirty or self.project is None:
            return True
        box = QMessageBox(QMessageBox.Icon.Question, "Kaydedilmemiş değişiklikler",
                          "Altyazılarda kaydedilmemiş değişiklikler var. Kaydedilsin mi?",
                          QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                          | QMessageBox.StandardButton.Cancel, self)
        box.button(QMessageBox.StandardButton.Discard).setText("Kaydetme")
        box.setDefaultButton(QMessageBox.StandardButton.Save)
        answer = box.exec()
        if answer == QMessageBox.StandardButton.Save:
            return self.save_project()
        if answer == QMessageBox.StandardButton.Discard:
            self._drop_recovery()
            return True
        return False

    def _update_title(self) -> None:
        name = Path(self.media_path).name if self.media_path else ""
        star = " *" if self.dirty else ""
        self.setWindowTitle(f"{name}{star} — {APP_DISPLAY_NAME}" if name else APP_DISPLAY_NAME)
        title = Path(self.media_path).stem if self.media_path else "Yeni proje"
        self.project_title.setText(title + star)
