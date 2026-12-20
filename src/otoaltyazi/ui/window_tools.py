"""Ana pencerenin parçası: Araçlar ve Yardım menüleri: ayarlar, tema, kurulum sihirbazı, yakma önizlemesi, hazırlık pencereleri.

MainWindow bu sınıftan türer; kullanılan arayüz alanları main_window.py'de kurulur.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox

from .. import APP_DISPLAY_NAME, __version__, config
from ..pipeline import default_project_path
from .theme import THEMES, apply_theme
from .settings_dialog import (DoctorDialog, GpuPrepareDialog, LlmPrepareDialog, NllbPrepareDialog, SettingsDialog, YtdlpUpdateDialog)


class ToolsMixin:
    """Araçlar ve Yardım menüleri: ayarlar, tema, kurulum sihirbazı, yakma önizlemesi, hazırlık pencereleri."""

    # ------------------------------------------------------------------ Menü işlemleri

    def open_settings(self) -> None:
        self._sync_settings()
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            try:
                config.save_settings(self.settings)
            except OSError as exc:
                QMessageBox.warning(self, "Ayarlar kaydedilemedi", str(exc))
            self.worker.keep_alive = self.settings.warm_worker
            self.apply_autosave_settings()
            if not self.settings.warm_worker:
                self._release_models()
            self._apply_rules()
            self._update_engine_note()
            self.player.refresh_subtitle()
            self._refresh_home()

    def set_theme(self, mode: str) -> None:
        if mode not in THEMES:
            mode = "system"
        self.settings.theme = mode
        if mode in getattr(self, "theme_actions", {}):
            self.theme_actions[mode].setChecked(True)
        apply_theme(mode)
        try:
            config.save_settings(self.settings)
        except OSError as exc:
            self._log(f"Ayarlar kaydedilemedi: {exc}")

    def open_setup_wizard(self) -> None:
        """Karşılama ekranını pencerenin içinde açar; son adımda onaylanırsa seçimler ayarlara uygulanır."""
        from .setup_wizard import SetupWizard

        if getattr(self, "setup_wizard", None) is not None:
            return
        self._sync_settings()
        wizard = self.setup_wizard = SetupWizard(self.settings, self)

        def finish(accepted: bool) -> None:
            self.setup_wizard = None
            if accepted:
                self.apply_wizard_result(wizard.result_settings(), wizard.deepl_key())
            wizard.deleteLater()

        wizard.accepted.connect(lambda: finish(True))
        wizard.skipped.connect(lambda: finish(False))
        wizard.open()

    def apply_wizard_result(self, settings: config.Settings, deepl_key: str = "") -> None:
        if deepl_key:
            try:
                config.set_deepl_key(deepl_key)
            except Exception as exc:  # keyring yoksa ortam değişkeni önerilir
                QMessageBox.warning(self, "DeepL anahtarı kaydedilemedi",
                                    f"{exc}\n\nAnahtarı DEEPL_AUTH_KEY ortam değişkeniyle de verebilirsiniz.")
        self.settings = settings
        self.worker.keep_alive = settings.warm_worker
        self._release_models()  # model ya da cihaz değişmiş olabilir
        try:
            config.save_settings(self.settings)
        except OSError as exc:
            self._log(f"Ayarlar kaydedilemedi: {exc}")
        self._load_settings_into_panel()
        self._refresh_home()
        self.statusBar().showMessage("Kurulum tamamlandı; ayarlar kaydedildi.", 5000)

    def open_burn_preview(self) -> None:
        if self.project is None or not self.project.cues:
            QMessageBox.information(self, "Önizleme", "Önce transkript çıkarın ya da bir proje açın.")
            return
        from .. import media
        from .burn_preview import BurnPreviewDialog

        self._sync_settings()
        try:
            paths = media.find_ffmpeg(self.settings.ffmpeg_path)
            info = media.probe(self.project.media_path)
        except (media.MediaError, OSError) as exc:
            QMessageBox.warning(self, "Önizleme açılamadı", str(exc))
            return
        if not info.has_video:
            QMessageBox.information(self, "Önizleme", "Bu dosyada görüntü yok; yakılmış altyazı için video gerekli.")
            return
        # Başlangıç anı: seçili satırın ortası, yoksa oynatıcının konumu
        index = self.table.currentIndex()
        if index.isValid():
            cue = self.project.cues[index.row()]
            seconds = (cue.start + cue.end) / 2
        else:
            seconds = self.player.player.position() / 1000
        self.player.player.pause()
        BurnPreviewDialog(self, info, paths, seconds).exec()

    def _release_models(self) -> None:
        """Kalıcı işçiyi kapatır: GPU belleği ve model dosyaları (ör. hazırlık betikleri için) serbest kalır."""
        if not self.worker.is_running():
            self.worker.shutdown_server()

    def open_doctor(self) -> None:
        self._sync_settings()
        self._release_models()  # GPU denemesi belleği paylaşmasın
        DoctorDialog(self).exec()

    def open_llm_prepare(self) -> None:
        self._sync_settings()
        self._release_models()  # llama-server ve model dosyası açıkken değiştirilemez
        LlmPrepareDialog(self.settings, self).exec()
        self.settings = config.load_settings()
        self._update_engine_note()

    def open_ytdlp_update(self) -> None:
        if self.worker.is_running():  # süren indirme yt-dlp dosyaları değişirken bozulabilir
            QMessageBox.information(self, "yt-dlp'yi güncelle", "Süren iş bitince yeniden deneyin.")
            return
        self._release_models()
        YtdlpUpdateDialog(self.settings, self).exec()

    def open_gpu_prepare(self) -> None:
        self._release_models()  # yüklü CUDA kütüphaneleri değiştirilemez
        GpuPrepareDialog(self.settings, self).exec()

    def open_nllb_prepare(self) -> None:
        self._sync_settings()
        self._release_models()
        NllbPrepareDialog(self.settings, self).exec()
        self.settings = config.load_settings()
        self._update_engine_note()

    def open_output_dir(self) -> None:
        if self._last_outputs:
            folder = Path(self._last_outputs[0]).parent
        elif self.media_path:
            self._sync_settings()
            folder = default_project_path(self.media_path, self.settings).parent
        else:
            return
        self._open_path(folder)

    @staticmethod
    def _open_path(path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def show_about(self) -> None:
        QMessageBox.about(
            self, f"{APP_DISPLAY_NAME} hakkında",
            f"<b>{APP_DISPLAY_NAME}</b> {__version__}<br><br>"
            "Videolardan otomatik transkript ve çok dilli altyazı.<br><br>"
            "Konuşma tanıma: faster-whisper (OpenAI Whisper)<br>"
            "Çevrimdışı çeviri: Meta NLLB-200 (CC-BY-NC 4.0, ticari olmayan kullanım)<br>"
            "Çevrimiçi çeviri: DeepL API<br>"
            "Video işlemleri: FFmpeg · Link indirme: yt-dlp",
        )
