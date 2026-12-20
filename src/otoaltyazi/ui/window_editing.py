"""Ana pencerenin parçası: Düzenleyici: seçili satır paneli, zaman çizelgesi, olası atlanmış konuşmalar, kısaltma, sahne hizalama, konuşmacılar, sözlük, satır işlemleri ve bul/değiştir.

MainWindow bu sınıftan türer; kullanılan arayüz alanları main_window.py'de kurulur.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QDialog, QMessageBox

from .. import config, languages
from ..models import Project
from ..pipeline import real_targets
from ..segment import SegmentRules, snap_to_shots
from .cue_table import COL_TEXT
from .glossary_dialog import GlossaryDialog
from .speakers import SpeakerNamesDialog
from .timeline import PeaksLoader


class EditingMixin:
    """Düzenleyici: seçili satır paneli, zaman çizelgesi, olası atlanmış konuşmalar, kısaltma, sahne hizalama, konuşmacılar, sözlük, satır işlemleri ve bul/değiştir."""

    # --- Seçili satırın ayrıntıları ---

    def _on_current_row(self, current, _previous=None) -> None:
        self.timeline.set_current_row(current.row())
        self.player.set_row(current.row())
        self._refresh_line_panel()

    def _refresh_line_panel(self) -> None:
        index = self.table.currentIndex()
        self.line_panel.show_details(self.cue_model.row_details(index.row()) if index.isValid() else None)

    def _step_line(self, row: int, retranslate: bool) -> bool:
        """Satırın cümlesini işçi süreçte yeniden çevirir ya da alternatiflerini getirir."""
        lang = self.cue_model.lang
        if self.project is None or not lang or self.worker.is_running():
            return False
        self._sync_settings()
        if not self._engine_ready():
            return False
        # Kaydedilmemiş düzenlemeler de dahil, projenin anlık kopyası işçiye verilir; proje dosyası değişmez.
        snapshot = config.cache_dir() / "satir-ceviri.altyazi.json"
        try:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(snapshot)
        except OSError as exc:
            QMessageBox.warning(self, "Kaydedilemedi", f"Geçici proje kopyası yazılamadı: {exc}")
            return False
        texts = [c.text for c in self.project.cues]
        self._line_request = {"row": row, "lang": lang, "retranslate": retranslate}

        def done(result: dict) -> None:
            self._line_request = None
            unit = [int(i) for i in result.get("unit", [row])]
            sources = {i: texts[i] for i in unit if i < len(texts)}
            options = result.get("options") or []
            if not retranslate:
                self.line_panel.show_alternatives(result, sources)
                return
            if not options:
                self.line_panel.set_busy(False, "Çeviri motoru sonuç döndürmedi.")
                return
            self._apply_line_option({"lang": result.get("lang", lang),
                                     "rows": {int(k): v for k, v in options[0]["rows"].items()},
                                     "texts": sources})

        label = "Satır yeniden çevriliyor" if retranslate else "Alternatif çeviriler hazırlanıyor"
        self.line_panel.set_busy(True, label + "…")
        args = ["alternatives", "--project", str(snapshot), "--row", str(row + 1), "--lang", lang,
                "--count", "1" if retranslate else "3"]
        started = self._start(args, done, label)
        self._update_actions()
        return started

    def _apply_line_option(self, choice: dict) -> None:
        if self.project is None:
            return
        texts = choice.get("texts", {})
        if any(i >= len(self.project.cues) or self.project.cues[i].text != t for i, t in texts.items()):
            self.line_panel.set_busy(False, "Satırlar bu arada değişti; çeviri uygulanmadı. Yeniden deneyin.")
            return
        rows = choice["rows"]
        if self.cue_model.apply_translation(choice["lang"], rows):
            span = sorted(rows)
            where = f"{span[0] + 1}" if len(span) == 1 else f"{span[0] + 1}–{span[-1] + 1}"
            self.line_panel.set_busy(False, f"Satır {where} güncellendi.")
            self.statusBar().showMessage(f"Satır {where} çevirisi güncellendi.", 4000)
        else:
            self.line_panel.set_busy(False, "Çeviri zaten aynı.")

    # --- Zaman çizelgesi ---

    def _load_waveform(self) -> None:
        """Videonun dalga formunu arka planda hazırlar (aynı video için bir kez)."""
        path = self.media_path
        if self._peaks_loader is not None and self._peaks_loader.media_path == path:
            return
        if self._peaks_loader is not None:
            old = self._peaks_loader
            old.requestInterruption()
            if old.isRunning():
                old.finished.connect(old.deleteLater)
            else:
                old.deleteLater()
            self._peaks_loader = None
        if not path or not Path(path).is_file():
            self.timeline.set_peaks(None)
            return
        self.timeline.set_peaks(None, "Dalga formu hazırlanıyor…")
        loader = PeaksLoader(path, self.settings.ffmpeg_path, self)
        loader.loaded.connect(self._on_peaks)
        loader.failed.connect(lambda p, _reason: p == self.media_path and self.timeline.set_peaks(
            None, "Dalga formu çıkarılamadı (ffmpeg gerekli)"))
        self._peaks_loader = loader
        loader.start()

    def _on_peaks(self, path: str, peaks) -> None:
        if path == self.media_path:
            self.timeline.set_peaks(peaks)

    def _on_timeline_cue(self, row: int) -> None:
        index = self.cue_model.index(row, COL_TEXT)
        self.table.setCurrentIndex(index)
        self.table.selectRow(row)
        self.table.scrollTo(index)

    def _on_timeline_timing(self, row: int, start: float, end: float) -> None:
        if self.worker.is_running():
            self.statusBar().showMessage("İş sürerken zamanlama değiştirilemez.", 3000)
            self.timeline.update()
            return
        if self.cue_model.set_times(row, start, end):
            self.statusBar().showMessage(f"Satır {row + 1}: {start:.2f} – {end:.2f} sn", 3000)

    def goto_problem(self, forward: bool = True) -> None:
        if self.project is not None and not self.table.goto_problem(forward):
            self.statusBar().showMessage("Kontrol edilecek satır yok.", 3000)

    # --- Olası atlanmış konuşma / aralığı yeniden çözme ---

    def goto_suspect(self, forward: bool = True) -> None:
        if self.project is None:
            return
        spans = self.project.open_suspects(likely_only=True)
        now = self.timeline.position
        if forward:
            target = next((s for s in spans if s[0] > now + 0.05), spans[0] if spans else None)
        else:
            target = next((s for s in reversed(spans) if s[0] < now - 0.05), spans[-1] if spans else None)
        if target is None:
            faint = len(self.project.open_suspects())
            message = "Olası atlanmış konuşma yok."
            if faint:
                message += (f" Soluk işaretli {faint} bölge büyük olasılıkla müzik, efekt ya da kahkaha; "
                            "zaman çizelgesinde dinleyebilirsiniz.")
            self.statusBar().showMessage(message, 6000)
            return
        start = max(0.0, target[0] - 0.5)
        self.player.seek(start)
        self.timeline.set_position(start)
        self.timeline.ensure_visible(start, margin=0.3)
        self.statusBar().showMessage(
            f"Olası atlanmış konuşma: {target[0]:.1f}–{target[1]:.1f} sn. Konuşma varsa sağ tık → "
            "Bu aralığı yeniden çöz.", 6000)

    def classify_suspects(self) -> None:
        """Projedeki olası atlanmış konuşma bölgelerini (yeniden) ses sınıflandırıcıyla puanlar."""
        if self.project is None or self.worker.is_running() or not self.project.suspects:
            return
        self._sync_settings()
        snapshot = config.cache_dir() / "siniflandir.altyazi.json"
        try:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(snapshot)
        except OSError as exc:
            QMessageBox.warning(self, "Kaydedilemedi", f"Geçici proje kopyası yazılamadı: {exc}")
            return
        project = self.project
        spans = list(project.suspects)

        def done(result: dict) -> None:
            if self.project is not project or list(project.suspects) != spans:
                return
            if not result.get("scored"):
                self.statusBar().showMessage("Bölgeler sınıflandırılamadı; ayrıntı günlükte.", 6000)
                return
            scores = [float(x) for x in result.get("scores") or []]

            def apply(target: Project) -> bool:
                if target.suspect_scores == scores:
                    return False
                target.suspect_scores = scores
                return True

            self.cue_model.edit_project("olası atlanmış konuşmaları sınıflandırma", apply)
            self._update_table_info()
            unlikely = int(result.get("unlikely", 0))
            message = (f"{len(spans)} olası atlanmış konuşmadan {unlikely} tanesi müzik, efekt ya da kahkaha "
                       "sayıldı; soluk gösterilir.")
            self._log(message)
            self.statusBar().showMessage(message, 8000)

        self._start(["suspects", "--project", str(snapshot), "--dry-run"], done,
                    "Olası atlanmış konuşmalar sınıflandırılıyor")
        self._update_actions()

    def retranscribe_range(self, start: float, end: float) -> None:
        if self.project is None or self.worker.is_running():
            return
        self._sync_settings()
        snapshot = config.cache_dir() / "aralik.altyazi.json"
        try:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(snapshot)
        except OSError as exc:
            QMessageBox.warning(self, "Kaydedilemedi", f"Geçici proje kopyası yazılamadı: {exc}")
            return
        rows = self.project.rows_in_range(start, end)
        texts = {i: self.project.cues[i].text for i in rows}

        def done(result: dict) -> None:
            if self.project is None:
                return
            if any(i >= len(self.project.cues) or self.project.cues[i].text != t for i, t in texts.items()) \
                    or self.project.rows_in_range(start, end) != rows:
                self.statusBar().showMessage("Satırlar bu arada değişti; sonuç uygulanmadı. Yeniden deneyin.", 6000)
                return
            new = result.get("cues") or []
            if not new:
                QMessageBox.information(self, "Konuşma bulunamadı",
                                        f"{start:.1f}–{end:.1f} sn aralığında ({result.get('model', '')}) "
                                        "konuşma çözülemedi; satırlar değiştirilmedi.")
                return
            first, count = self.cue_model.apply_retranscription(result)
            self.timeline.clear_selection()
            self.table.selectRow(first)
            message = (f"{len(rows)} satır yerine {count} satır ({result.get('model', '')}). Çevirileri "
                       "güncel değil olarak işaretlendi (Çevir). Geri almak için Ctrl+Z.")
            self._log(message)
            self.statusBar().showMessage(message, 8000)

        args = ["retranscribe", "--project", str(snapshot), "--start", f"{start:.3f}", "--end", f"{end:.3f}",
                "--dry-run"]
        self._start(args, done, f"Aralık yeniden çözülüyor ({start:.1f}–{end:.1f} sn)")
        self._update_actions()

    # --- Sahne geçişleri ---

    def shorten_translations(self) -> None:
        """Görüntülenen dildeki uzun çeviriler için kısaltma önerileri ister ve önizlemede gösterir."""
        lang = self.cue_model.lang
        if self.project is None or self.worker.is_running():
            return
        track = self.project.translations.get(lang) if lang else None
        if track is None or not any(t.strip() for t in track.texts):
            QMessageBox.information(self, "Çevirileri kısalt", "Görüntülenen dilde çeviri yok; önce çevirin "
                                    "ve tablonun üstünden çeviri dilini seçin.")
            return
        self._sync_settings()
        snapshot = config.cache_dir() / "kisaltma.altyazi.json"
        try:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(snapshot)
        except OSError as exc:
            QMessageBox.warning(self, "Kaydedilemedi", f"Geçici proje kopyası yazılamadı: {exc}")
            return
        args = ["shorten", "--project", str(snapshot), "--lang", lang]
        selected = self.table.selected_rows()
        if len(selected) > 1:
            args += ["--rows", ",".join(str(r + 1) for r in selected)]
        project = self.project

        def done(result: dict) -> None:
            if self.project is project:
                self._review_shortening(result)

        self._start(args, done, "Uzun çeviriler kısaltılıyor")
        self._update_actions()

    def _review_shortening(self, result: dict) -> None:
        from ..shorten import spread_text
        from .shorten_dialog import ShortenDialog

        assert self.project is not None
        dialog = ShortenDialog(result, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        lang = dialog.lang
        track = self.project.ensure_track(lang)
        no_space = languages.is_no_space(lang)
        rules = SegmentRules.from_settings(self.settings)
        rows: dict[int, str] = {}
        skipped = 0
        for item, text in dialog.chosen():
            unit = [int(i) for i in item["unit"]]
            # İş sürerken satır ya da çevirisi değiştiyse öneri eskimiştir.
            current = (" " if not no_space else "").join(track.texts[i].strip() for i in unit
                                                         if i < len(track.texts) and track.texts[i].strip())
            if any(i >= len(self.project.cues) for i in unit) or current != item["old"]:
                skipped += 1
                continue
            if text == item["new"]:
                rows.update({int(k): v for k, v in item["rows"].items()})
            else:
                rows.update(spread_text(self.project, unit, text, lang, rules))
        if rows and self.cue_model.apply_translation(lang, rows, "çevirileri kısaltma"):
            units = len(dialog.chosen()) - skipped
            message = f"{units} cümlenin çevirisi kısaltıldı. Geri almak için Ctrl+Z."
        else:
            message = "Çeviriler değişmedi."
        if skipped:
            message += f" {skipped} öneri, satırlar bu arada değiştiği için uygulanmadı."
        self._log(message)
        self.statusBar().showMessage(message, 8000)

    def snap_shots(self) -> None:
        """Satırları sahne geçişlerine hizalar; geçişler henüz aranmadıysa önce arar."""
        if self.project is None or self.worker.is_running():
            return
        self._sync_settings()
        if self.project.shot_changes:
            self._apply_shot_snap()
            return
        snapshot = config.cache_dir() / "sahne.altyazi.json"
        try:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            self.project.save(snapshot)
        except OSError as exc:
            QMessageBox.warning(self, "Kaydedilemedi", f"Geçici proje kopyası yazılamadı: {exc}")
            return
        project = self.project

        def done(result: dict) -> None:
            if self.project is not project:
                return
            project.shot_changes = [float(t) for t in result.get("shot_changes") or []]
            project.frame_rate = float(result.get("frame_rate") or 0.0)
            self.dirty = True
            self.timeline.update()
            self._apply_shot_snap()

        self._start(["shots", "--project", str(snapshot), "--dry-run"], done, "Sahne geçişleri aranıyor")
        self._update_actions()

    def _apply_shot_snap(self) -> None:
        assert self.project is not None
        if not self.project.shot_changes:
            self.statusBar().showMessage("Videoda sahne geçişi bulunamadı.", 6000)
            return
        rules = SegmentRules.from_settings(self.settings)
        changed = 0

        def apply(project: Project) -> bool:
            nonlocal changed
            changed = snap_to_shots(project.cues, project.shot_changes, rules, project.frame_rate)
            return changed > 0

        self.cue_model.edit_project("sahne geçişlerine hizalama", apply)
        cuts = len(self.project.shot_changes)
        if changed:
            message = f"{changed} satır sahne geçişlerine hizalandı ({cuts} geçiş). Geri almak için Ctrl+Z."
        else:
            message = f"Hizalanacak satır yok ({cuts} geçiş): satırlar geçişlerde ya da onlardan uzakta."
        self._log(message)
        self.statusBar().showMessage(message, 8000)

    # --- Konuşmacılar ---

    def _on_speaker_changed(self, row: int, speaker) -> None:
        if self.cue_model.set_speaker(row, speaker):
            self._refresh_line_panel()

    def _on_speaker_style_changed(self) -> None:
        self.settings.speaker_style = self.speaker_style_combo.currentData()
        self.player.speaker_style = self.settings.speaker_style
        self.player.refresh_subtitle()

    def label_speakers(self) -> None:
        if self.project is None or self.worker.is_running():
            return
        if any(c.speaker is not None for c in self.project.cues):
            answer = QMessageBox.question(
                self, "Konuşmacılar yeniden ayrılsın mı?",
                "Satırların konuşmacıları yeniden bulunacak; elle yaptığınız konuşmacı değişiklikleri kaybolur.")
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._run_queue([self._step_speakers])

    def _step_speakers(self) -> bool:
        if self.project is None:
            self._queue.clear()
            return False
        self._sync_settings()
        if not self.save_project():
            self._queue.clear()
            return False
        assert self.project_path is not None
        path = self.project_path

        def done(result: dict) -> None:
            self._take_job_result(path, "konuşmacı ayrımı")
            self._log(f"  {result.get('speakers', 0)} konuşmacı bulundu.")

        return self._start(["speakers", "--project", str(path)], done, "Konuşmacılar ayrılıyor", locks=True)

    def open_speaker_names(self) -> None:
        if self.project is None or self.worker.is_running():
            return
        dialog = SpeakerNamesDialog(self.project, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        names = dialog.names()

        def apply(project: Project) -> bool:
            if names == project.speaker_names:
                return False
            project.speaker_names = names
            return True

        if self.cue_model.edit_project("konuşmacı adları", apply):
            self._refresh_line_panel()

    def open_glossary(self) -> None:
        if self.project is None or self.worker.is_running():
            return
        self._sync_settings()
        targets: list[str] = []
        for lang in [*real_targets(self.project, self.settings), *self.project.translations, *self.project.glossary]:
            if lang not in targets and not languages.same_language(lang, self.project.language):
                targets.append(lang)
        if not targets:
            QMessageBox.information(self, "Proje sözlüğü", "Önce soldaki panelden bir hedef dil seçin.")
            return
        from ..glossary import load_shared

        dialog = GlossaryDialog(self.project.glossary, targets, self.project.language, self.cue_model.lang, self,
                                project=self.project, other=load_shared())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new = dialog.glossary()
        if new == self.project.glossary:
            return
        marked = 0

        def apply(project: Project) -> bool:
            nonlocal marked
            for lang, entries in new.items():
                old = project.glossary.get(lang, {})
                changed = [source for source, target in entries.items() if old.get(source) != target]
                marked += project.mark_terms_for_retranslation(lang, changed)
            project.glossary = new
            return True

        self.cue_model.edit_project("proje sözlüğü", apply)
        message = f"Sözlük güncellendi ({sum(len(e) for e in new.values())} terim)."
        if marked:
            message += f" Değişen terimleri içeren {marked} satır yeniden çevrilmek üzere işaretlendi (Çevir)."
        self._log(message)
        self.statusBar().showMessage(message, 8000)

    def open_shared_glossary(self) -> None:
        from ..glossary import load_shared, save_shared

        self._sync_settings()
        shared = load_shared()
        targets: list[str] = []
        for lang in [*self.settings.target_langs, *shared]:
            if lang not in targets:
                targets.append(lang)
        if not targets:
            QMessageBox.information(self, "Ortak sözlük", "Önce soldaki panelden bir hedef dil seçin.")
            return
        source = self.project.language if self.project is not None else ""
        dialog = GlossaryDialog(shared, targets, source, self.cue_model.lang, self, shared=True,
                                project=self.project, other=self.project.glossary if self.project else None)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        new = dialog.glossary()
        if new == shared:
            return
        try:
            save_shared(new)
        except OSError as exc:
            QMessageBox.warning(self, "Ortak sözlük kaydedilemedi", str(exc))
            return
        message = f"Ortak sözlük kaydedildi ({sum(len(e) for e in new.values())} terim); sonraki çevirilerde kullanılır."
        self._log(message)
        self.statusBar().showMessage(message, 8000)

    # ------------------------------------------------------------------ Satır düzenleme

    def delete_rows(self) -> None:
        rows = self.table.selected_rows()
        if rows:
            self.cue_model.delete_rows(rows)

    def merge_rows(self) -> None:
        rows = self.table.selected_rows()
        if rows:
            self.cue_model.merge_with_next(rows[0])
            self.table.selectRow(rows[0])

    def insert_row(self, at: float | None = None, end: float | None = None) -> None:
        """Verilen ana (verilmezse oynatma noktasına) boş satır ekler ve yazmaya açar."""
        if self.project is None:
            return
        if self.cue_model.locked:
            self._on_edit_blocked()
            return
        span = self.project.free_span(self.timeline.position if at is None else at, end)
        if span is None:
            self.statusBar().showMessage("Burada yeni satır için yer yok. Komşu satırın kenarını sürükleyip yer "
                                         "açın ya da başka bir yere gidin.", 6000)
            return
        if self.player.is_playing():
            self.player.toggle()
        row = self.cue_model.insert_row(*span)
        if row < 0:
            return
        if self.table.isRowHidden(row):  # süzgeç ya da arama yeni satırı gizlemesin
            self.list_search.clear()
            self.filter_buttons["all"].setChecked(True)
            self._apply_list_filter()
        self.timeline.clear_selection()
        self._on_timeline_cue(row)
        self.timeline.ensure_visible(span[0], margin=0.3)
        cue = self.project.cues[row]

        def write() -> None:  # liste yerleşimini bitirdikten sonra
            if self.project is not None and row < len(self.project.cues) and self.project.cues[row] is cue:
                self.table.edit(self.cue_model.index(row, COL_TEXT))

        QTimer.singleShot(0, self, write)
        self.statusBar().showMessage("Satır eklendi; metnini yazın. Geri almak için Ctrl+Z.", 6000)

    def shift_subtitles(self) -> None:
        """Altyazıların hepsini ya da seçili satırdan sonrasını ± saniye kaydırır."""
        from .shift_dialog import ShiftDialog

        if self.project is None or not self.project.cues:
            return
        if self.cue_model.locked:
            self._on_edit_blocked()
            return
        rows = self.table.selected_rows()
        dialog = ShiftDialog(self.project, rows[0] if rows else -1, self.timeline.position, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        first = dialog.first_row()
        done = self.cue_model.shift_times(dialog.delta(), first)
        if done:
            what = "Bütün satırlar" if first == 0 else f"{first + 1}. satır ve sonrası"
            amount = f"{abs(done):.2f}".replace(".", ",")
            self.statusBar().showMessage(f"{what} {amount} sn {'geciktirildi' if done > 0 else 'öne alındı'}. "
                                         "Geri almak için Ctrl+Z.", 6000)

    def split_row(self) -> None:
        """Seçili satırı (seçim yoksa oynatma noktasındakini) oynatma noktasından ya da ortasından böler."""
        if self.project is None:
            return
        at = self.timeline.position
        rows = self.table.selected_rows()
        row = rows[0] if rows else self.cue_model.row_at_time(at)
        if row < 0:
            self.statusBar().showMessage("Bölmek için bir satır seçin.", 4000)
            return
        self.split_at(row, at)

    def split_at(self, row: int, at: float) -> None:
        if self.project is None or not 0 <= row < len(self.project.cues):
            return
        if self.cue_model.locked:
            self._on_edit_blocked()
            return
        cue = self.project.cues[row]
        inside = cue.start < at < cue.end
        if not self.cue_model.split_row(row, at if inside else None):
            self.statusBar().showMessage(f"Satır {row + 1} bölünemiyor (tek kelime).", 4000)
            return
        self.table.selectRow(row)
        message = f"Satır {row + 1} {'oynatma noktasından' if inside else 'ortasından'} bölündü."
        if self.project.translations:
            message += " Çevirisi bölündü ve yeniden çevrilecek olarak işaretlendi (Çevir)."
        self.statusBar().showMessage(message + " Geri almak için Ctrl+Z.", 6000)

    def open_find(self, replace: bool) -> None:
        if self.project is None:
            return
        self.show_editor()
        self.find_bar.open_bar(replace)

    def find_step(self, forward: bool) -> None:
        if self.project is None:
            return
        self.show_editor()
        self.find_bar.step(forward)
