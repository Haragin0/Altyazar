"""Ayarlar penceresi, sistem kontrolü ve hazırlık (NLLB, yerel dil modeli, GPU) pencereleri."""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from .. import config
from ..translate.nllb import NLLB_MODELS, folder_for, model_ready, size_of
from .worker import Worker

log = logging.getLogger(__name__)


def llm_choices(settings: config.Settings) -> list[tuple[str, bool, str]]:
    """(dosya adı, hazır mı, etiket): bilinen modeller ve models\\llm içine konmuş diğer GGUF dosyaları."""
    from ..translate.llm import LLM_MODELS, model_ready as llm_ready

    models_dir = settings.resolved_models_dir()
    names = list(LLM_MODELS)
    folder = models_dir / "llm"
    if folder.is_dir():
        names += sorted(p.name for p in folder.glob("*.gguf") if p.name not in LLM_MODELS)
    if settings.llm_model not in names:
        names.append(settings.llm_model)
    out = []
    for name in names:
        info = LLM_MODELS.get(name)
        label = name.removesuffix(".gguf") + (f" — {info.note}" if info else "")
        out.append((name, llm_ready(models_dir, name), label))
    return out


def _path_row(edit: QLineEdit, parent: QWidget, title: str, placeholder: str, file_mode: bool = False) -> QWidget:
    box = QWidget(parent)
    layout = QHBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    edit.setPlaceholderText(placeholder)
    btn = QPushButton("Seç…", box)

    def choose() -> None:
        if file_mode:
            path, _ = QFileDialog.getOpenFileName(parent, title, edit.text(), "ffmpeg (ffmpeg.exe);;Tümü (*)")
            if path:
                from pathlib import Path

                edit.setText(str(Path(path).parent))
        else:
            path = QFileDialog.getExistingDirectory(parent, title, edit.text())
            if path:
                edit.setText(path)

    btn.clicked.connect(choose)
    layout.addWidget(edit, 1)
    layout.addWidget(btn)
    return box


class SettingsDialog(QDialog):
    def __init__(self, settings: config.Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ayarlar")
        self.setMinimumWidth(560)
        self.settings = settings
        self._key_changed = False

        tabs = QTabWidget(self)

        # --- Çeviri ---
        tr_tab = QWidget()
        tr_form = QFormLayout(tr_tab)
        self.nllb_combo = QComboBox()
        for name in NLLB_MODELS:
            ready = model_ready(settings.resolved_models_dir() / name)
            label = f"NLLB {size_of(name)}" + ("" if ready else " (hazır değil)")
            self.nllb_combo.addItem(label, name)
        self.nllb_combo.setCurrentIndex(max(0, self.nllb_combo.findData(settings.nllb_model)))
        tr_form.addRow("Çevrimdışı model:", self.nllb_combo)
        self.llm_combo = QComboBox()
        for name, ready, label in llm_choices(settings):
            self.llm_combo.addItem(label + ("" if ready else " (hazır değil)"), name)
        self.llm_combo.setCurrentIndex(max(0, self.llm_combo.findData(settings.llm_model)))
        tr_form.addRow("Yerel dil modeli:", self.llm_combo)
        llm_note = QLabel("Hazır olmayan modeli indirmek için: llama.cpp ~377 MB + model ~5 GB. "
                          "Ekran kartında ~6–8 GB bellek kullanır.")
        llm_note.setWordWrap(True)
        llm_note.setProperty("muted", True)
        llm_prepare = QPushButton("Hazırla…")
        llm_prepare.clicked.connect(self._prepare_llm)
        llm_row = QHBoxLayout()
        llm_row.addWidget(llm_note, 1)
        llm_row.addWidget(llm_prepare)
        tr_form.addRow(llm_row)

        deepl_box = QGroupBox("DeepL")
        deepl_form = QFormLayout(deepl_box)
        self.key_edit = QLineEdit()
        self.key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        has_key = bool(config.get_deepl_key())
        self.key_edit.setPlaceholderText("Kayıtlı anahtar var (değiştirmek için yazın)" if has_key
                                         else "DeepL API anahtarı (…:fx)")
        self.key_edit.textEdited.connect(self._on_key_edited)
        key_row = QWidget()
        key_layout = QHBoxLayout(key_row)
        key_layout.setContentsMargins(0, 0, 0, 0)
        key_layout.addWidget(self.key_edit, 1)
        self.delete_key_btn = QPushButton("Sil")
        self.delete_key_btn.setEnabled(has_key)
        self.delete_key_btn.clicked.connect(self._delete_key)
        self.test_key_btn = QPushButton("Dene")
        self.test_key_btn.clicked.connect(self._test_key)
        key_layout.addWidget(self.test_key_btn)
        key_layout.addWidget(self.delete_key_btn)
        deepl_form.addRow("API anahtarı:", key_row)
        note = QLabel("Anahtar Windows Kimlik Bilgisi Yöneticisi'nde saklanır; ayar dosyasına yazılmaz. "
                      "Ücretsiz anahtar: deepl.com/pro-api (ayda 500.000 karakter).")
        note.setWordWrap(True)
        note.setProperty("muted", True)
        deepl_form.addRow(note)
        self.formality_combo = QComboBox()
        for value, label in (("default", "Varsayılan"), ("more", "Resmi (siz)"), ("less", "Samimi (sen)")):
            self.formality_combo.addItem(label, value)
        self.formality_combo.setCurrentIndex(max(0, self.formality_combo.findData(settings.deepl_formality)))
        deepl_form.addRow("Hitap:", self.formality_combo)
        self.deepl_model_combo = QComboBox()
        self.deepl_model_combo.addItem("Yeni nesil, daha kaliteli (dil desteklemiyorsa klasik)",
                                       "prefer_quality_optimized")
        self.deepl_model_combo.addItem("Klasik, daha hızlı", "latency_optimized")
        self.deepl_model_combo.setCurrentIndex(max(0, self.deepl_model_combo.findData(settings.deepl_model)))
        deepl_form.addRow("Model:", self.deepl_model_combo)
        self.instructions_edit = QPlainTextEdit(settings.deepl_instructions)
        self.instructions_edit.setPlaceholderText(
            "Satır başına bir talimat (en çok 10), ör.:\nKısa ve doğal konuşma dili kullan.\n"
            "Ürün adlarını çevirme.")
        self.instructions_edit.setFixedHeight(self.fontMetrics().lineSpacing() * 5)
        self.instructions_edit.setToolTip("Yalnızca yeni nesil DeepL modeli kullanır; klasik model yok sayar.")
        deepl_form.addRow("Ek talimatlar:", self.instructions_edit)
        tr_form.addRow(deepl_box)
        tabs.addTab(tr_tab, "Çeviri")

        # --- Transkript ---
        tx_tab = QWidget()
        tx_form = QFormLayout(tx_tab)
        self.device_combo = QComboBox()
        for value, label in (("auto", "Otomatik (GPU varsa GPU)"), ("cuda", "GPU (CUDA)"), ("cpu", "İşlemci (CPU)")):
            self.device_combo.addItem(label, value)
        self.device_combo.setCurrentIndex(max(0, self.device_combo.findData(settings.device)))
        tx_form.addRow("Donanım:", self.device_combo)
        self.warm_check = QCheckBox("Satır işlemlerinde modeli bellekte tut")
        self.warm_check.setToolTip(
            "Alternatifler, Yeniden çevir ve Bu aralığı yeniden çöz, modeli ilk kullanımda yükler ve "
            "bellekte tutar; sonraki istekler yükleme beklemez. Model 10 dakika kullanılmazsa ya da "
            "transkript, çeviri, dışa aktarma başlarken bırakılır. Ekran kartı belleği azsa kapatın.")
        self.warm_check.setChecked(settings.warm_worker)
        tx_form.addRow(self.warm_check)
        self.batched_check = QCheckBox("Toplu çözümleme (GPU'da 2–3 kat hızlı; turbo modelde kullanılmaz)")
        self.batched_check.setChecked(settings.whisper_batched)
        tx_form.addRow(self.batched_check)
        self.snap_check = QCheckBox("Kelime zamanlarını konuşmanın başlayıp bittiği anlara hizala")
        self.snap_check.setToolTip("Altyazıların konuşmadan önce görünmesini ve erken kaybolmasını önler.")
        self.snap_check.setChecked(settings.snap_to_speech)
        tx_form.addRow(self.snap_check)
        self.shots_check = QCheckBox("Altyazıları sahne geçişlerine hizala")
        self.shots_check.setToolTip(
            "Geçişten birkaç kare önce ya da sonra başlayan/biten altyazı göz kırpması gibi görünür. "
            "Geçişler transkriptle aynı anda aranır; yakınındaki giriş geçişe, çıkış geçişten 2 kare "
            "önceye çekilir. Konuşma kesilmez.")
        self.shots_check.setChecked(settings.snap_to_shots)
        tx_form.addRow(self.shots_check)
        self.classify_check = QCheckBox("Olası atlanmış konuşmaları ses sınıflandırıcıyla ayıkla")
        self.classify_check.setToolTip(
            "Kelime çıkmamış yüksek sesli bölgeleri konuşma, müzik, efekt ve kahkaha diye sınıflandırır. "
            "Konuşma sayılmayanlar silinmez; zaman çizelgesinde soluk görünür, Ctrl+F8 onları atlar. "
            "Model ilk kullanımda indirilir (~46 MB).")
        self.classify_check.setChecked(settings.classify_suspects)
        tx_form.addRow(self.classify_check)
        self.level_check = QCheckBox("Kısık konuşmayı yükselt")
        self.level_check.setToolTip(
            "−35 dBFS'ten kısık konuşma bölgeleri çözümlemeden önce yükseltilir; normal düzeydeki ses "
            "değişmez. Whisper çok kısık konuşmanın yarısına yakınını atlayabiliyor.")
        self.level_check.setChecked(settings.level_quiet_speech)
        tx_form.addRow(self.level_check)
        self.media_info_check = QCheckBox("Linkten inen videonun başlık ve etiketlerini kullan")
        self.media_info_check.setToolTip(
            "Başlık ve etiketlerdeki özel isimler konuşma tanımaya ipucu olarak verilir; DeepL'e ise "
            "çeviri bağlamı olarak gönderilir (bağlam ücretlendirilmez).")
        self.media_info_check.setChecked(settings.use_media_info)
        tx_form.addRow(self.media_info_check)
        self.existing_subs_check = QCheckBox("Linkteki videonun hazır altyazısını kullan")
        self.existing_subs_check.setToolTip(
            "Video, kendi dilinde insan yapımı bir altyazıyla yayınlanmışsa (ör. YouTube'da yükleyicinin "
            "eklediği) indirirken onu da alır ve konuşma tanıma yerine onu kullanır. Otomatik altyazılar "
            "alınmaz. Kapalıysa her zaman transkript çıkarılır.")
        self.existing_subs_check.setChecked(settings.use_existing_subs)
        tx_form.addRow(self.existing_subs_check)
        tabs.addTab(tx_tab, "Transkript")

        # --- Altyazı kuralları ---
        rules_tab = QWidget()
        rules_form = QFormLayout(rules_tab)
        self.line_chars = QSpinBox()
        self.line_chars.setRange(20, 80)
        self.line_chars.setValue(settings.max_line_chars)
        rules_form.addRow("Satır başına en fazla karakter:", self.line_chars)
        self.max_lines = QSpinBox()
        self.max_lines.setRange(1, 3)
        self.max_lines.setValue(settings.max_lines)
        rules_form.addRow("En fazla satır:", self.max_lines)
        self.max_dur = QDoubleSpinBox()
        self.max_dur.setRange(2.0, 15.0)
        self.max_dur.setSingleStep(0.5)
        self.max_dur.setSuffix(" sn")
        self.max_dur.setValue(settings.max_cue_duration)
        rules_form.addRow("En uzun görünme süresi:", self.max_dur)
        self.min_dur = QDoubleSpinBox()
        self.min_dur.setRange(0.3, 3.0)
        self.min_dur.setSingleStep(0.1)
        self.min_dur.setSuffix(" sn")
        self.min_dur.setValue(settings.min_cue_duration)
        rules_form.addRow("En kısa görünme süresi:", self.min_dur)
        self.max_cps = QDoubleSpinBox()
        self.max_cps.setRange(10.0, 40.0)
        self.max_cps.setSuffix(" krk/sn")
        self.max_cps.setValue(settings.max_cps)
        rules_form.addRow("Okuma hızı uyarısı:", self.max_cps)
        rules_note = QLabel("Satır bölme kuralları yeni transkriptlerde uygulanır; satır sarma ise dışa "
                            "aktarırken her zaman uygulanır.")
        rules_note.setWordWrap(True)
        rules_note.setProperty("muted", True)
        rules_form.addRow(rules_note)
        tabs.addTab(rules_tab, "Altyazı kuralları")

        # --- Çıktılar ---
        out_tab = QWidget()
        out_form = QFormLayout(out_tab)
        self.include_source = QCheckBox("Kaynak dildeki altyazıyı da ekle (dosya ve gömülü iz)")
        self.include_source.setChecked(settings.include_source_subs)
        out_form.addRow(self.include_source)
        self.container_combo = QComboBox()
        self.container_combo.addItem("Otomatik (MP4 girişte MP4, diğerlerinde MKV)", "auto")
        self.container_combo.addItem("Her zaman MKV", "mkv")
        self.container_combo.setCurrentIndex(max(0, self.container_combo.findData(settings.soft_container)))
        out_form.addRow("Gömülü altyazı kabı:", self.container_combo)
        self.quality_combo = QComboBox()
        for value, label in (("best", "En iyi"), ("1080", "En fazla 1080p"), ("720", "En fazla 720p"),
                             ("480", "En fazla 480p")):
            self.quality_combo.addItem(label, value)
        self.quality_combo.setCurrentIndex(max(0, self.quality_combo.findData(settings.download_quality)))
        out_form.addRow("Link indirme kalitesi:", self.quality_combo)
        tabs.addTab(out_tab, "Çıktılar")

        # --- Klasörler ---
        dir_tab = QWidget()
        dir_form = QFormLayout(dir_tab)
        self.models_edit = QLineEdit(settings.models_dir)
        dir_form.addRow("Model klasörü:", _path_row(self.models_edit, self, "Model klasörü",
                                                   str(config.default_models_dir())))
        self.download_edit = QLineEdit(settings.download_dir)
        dir_form.addRow("İndirme klasörü:", _path_row(self.download_edit, self, "İndirme klasörü",
                                                     str(config.default_download_dir())))
        self.ffmpeg_edit = QLineEdit(settings.ffmpeg_path)
        dir_form.addRow("ffmpeg klasörü:", _path_row(self.ffmpeg_edit, self, "ffmpeg.exe",
                                                    "Boşsa otomatik bulunur", file_mode=True))
        self.autosave_spin = QSpinBox()
        self.autosave_spin.setRange(0, 60)
        self.autosave_spin.setSuffix(" dk")
        self.autosave_spin.setSpecialValueText("Kapalı")
        self.autosave_spin.setValue(settings.autosave_minutes)
        self.autosave_spin.setToolTip(
            "Kaydedilmemiş değişiklikler bu aralıkla bir kurtarma kopyasına yazılır; proje dosyasına dokunulmaz. "
            "Uygulama düzgün kapanmazsa sonraki açılışta geri yüklenmesi önerilir.")
        dir_form.addRow("Otomatik kaydetme:", self.autosave_spin)
        self.autosave_project_check = QCheckBox("Kurtarma kopyası yerine projenin kendisini kaydet")
        self.autosave_project_check.setToolTip(
            "Açıksa aynı aralıkla proje dosyası (Ctrl+S gibi) kaydedilir. Kapalıyken değişiklikleri kaydetmeden "
            "bırakma seçeneğiniz korunur.")
        self.autosave_project_check.setChecked(settings.autosave_project)
        dir_form.addRow(self.autosave_project_check)
        tabs.addTab(dir_tab, "Klasörler ve kaydetme")

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)

    def _prepare_llm(self) -> None:
        dialog = LlmPrepareDialog(self.settings, self)
        dialog.exec()
        if dialog.succeeded:
            _refill_llm_combo(self.llm_combo, self.settings, self.settings.llm_model)

    def _on_key_edited(self, _text: str) -> None:
        self._key_changed = True

    def _delete_key(self) -> None:
        try:
            config.set_deepl_key(None)
        except Exception as exc:
            QMessageBox.warning(self, "DeepL", f"Anahtar silinemedi: {exc}")
            return
        self.key_edit.clear()
        self.key_edit.setPlaceholderText("DeepL API anahtarı (…:fx)")
        self.delete_key_btn.setEnabled(False)
        self._key_changed = False

    def _test_key(self) -> None:
        key = self.key_edit.text().strip() or config.get_deepl_key()
        if not key:
            QMessageBox.information(self, "DeepL", "Önce bir API anahtarı girin.")
            return
        from ..translate.base import TranslationError
        from ..translate.deepl_engine import DeepLTranslator

        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            usage = DeepLTranslator(key).usage()
        except TranslationError as exc:
            QMessageBox.warning(self, "DeepL", str(exc))
            return
        finally:
            self.unsetCursor()
        if usage:
            used, limit = usage
            text = f"Anahtar çalışıyor. Bu ay kullanılan: {used:,} / {limit:,} karakter.".replace(",", ".")
        else:
            text = "Anahtar çalışıyor."
        QMessageBox.information(self, "DeepL", text)

    def accept(self) -> None:
        if self._key_changed:
            try:
                config.set_deepl_key(self.key_edit.text().strip() or None)
            except Exception as exc:
                QMessageBox.warning(self, "DeepL", f"Anahtar kaydedilemedi: {exc}")
                return
        s = self.settings
        s.nllb_model = self.nllb_combo.currentData()
        s.llm_model = self.llm_combo.currentData()
        s.deepl_formality = self.formality_combo.currentData()
        s.deepl_model = self.deepl_model_combo.currentData()
        s.deepl_instructions = self.instructions_edit.toPlainText().strip()
        s.device = self.device_combo.currentData()
        s.warm_worker = self.warm_check.isChecked()
        s.autosave_minutes = self.autosave_spin.value()
        s.autosave_project = self.autosave_project_check.isChecked()
        s.whisper_batched = self.batched_check.isChecked()
        s.snap_to_speech = self.snap_check.isChecked()
        s.snap_to_shots = self.shots_check.isChecked()
        s.classify_suspects = self.classify_check.isChecked()
        s.level_quiet_speech = self.level_check.isChecked()
        s.use_media_info = self.media_info_check.isChecked()
        s.use_existing_subs = self.existing_subs_check.isChecked()
        s.max_line_chars = self.line_chars.value()
        s.max_lines = self.max_lines.value()
        s.max_cue_duration = self.max_dur.value()
        s.min_cue_duration = self.min_dur.value()
        s.max_cps = self.max_cps.value()
        s.include_source_subs = self.include_source.isChecked()
        s.soft_container = self.container_combo.currentData()
        s.download_quality = self.quality_combo.currentData()
        s.models_dir = self.models_edit.text().strip()
        s.download_dir = self.download_edit.text().strip()
        s.ffmpeg_path = self.ffmpeg_edit.text().strip()
        super().accept()


STATUS_LABEL = {"ok": ("✓", QColor(46, 125, 50)), "warn": ("!", QColor(239, 108, 0)), "fail": ("✗", QColor(198, 40, 40))}


def _refill_llm_combo(combo: QComboBox, settings: config.Settings, current: str) -> None:
    combo.clear()
    for name, ready, label in llm_choices(settings):
        combo.addItem(label + ("" if ready else " (hazır değil)"), name)
    combo.setCurrentIndex(max(0, combo.findData(current)))


class DoctorPanel(QWidget):
    """Sistem kontrolünü işçi sürecinde çalıştırıp sonuçları tabloda gösterir."""

    started = Signal()
    checked = Signal(list)  # kontrol sonuçları (dict listesi)

    def __init__(self, parent=None, autostart: bool = True):
        super().__init__(parent)
        self.checks: list[dict] = []
        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["", "Bileşen", "Durum / Öneri"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.status = QLabel("Kontrol ediliyor… (GPU denemesi birkaç saniye sürebilir)")
        self.rerun_btn = QPushButton("Yeniden kontrol et")
        self.rerun_btn.clicked.connect(self.run)
        self.gpu_btn = QPushButton("GPU desteğini kur…")
        self.gpu_btn.setToolTip("NVIDIA ekran kartı için CUDA kütüphanelerini indirir (~600 MB).")
        self.gpu_btn.clicked.connect(self._install_gpu)
        self.gpu_btn.setVisible(False)
        self.ytdlp_btn = QPushButton("yt-dlp'yi güncelle…")
        self.ytdlp_btn.setToolTip("Linkten indirmeyi yapan yt-dlp'nin yeni sürümünü kurar (~3 MB).")
        self.ytdlp_btn.clicked.connect(self._update_ytdlp)
        self.ytdlp_btn.setVisible(False)
        self.status.setWordWrap(True)
        self.bottom = QHBoxLayout()
        self.bottom.addWidget(self.status, 1)
        self.bottom.addWidget(self.gpu_btn)
        self.bottom.addWidget(self.ytdlp_btn)
        self.bottom.addWidget(self.rerun_btn)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)
        layout.addLayout(self.bottom)
        self.worker = Worker(self)
        self.worker.finished.connect(self._on_finished)
        if autostart:
            self.run()

    def stop(self) -> None:
        self.worker.cancel()

    def run(self) -> None:
        if self.worker.is_running():
            return
        self.table.setRowCount(0)
        self.status.setText("Kontrol ediliyor… (GPU denemesi birkaç saniye sürebilir)")
        self.rerun_btn.setEnabled(False)
        self.started.emit()
        self.worker.start_cli(["doctor"])

    def _on_finished(self, ok: bool, result: dict, error: str) -> None:
        self.rerun_btn.setEnabled(True)
        if not ok:
            self.status.setText(f"Kontrol tamamlanamadı: {error}")
            return
        checks = result.get("checks", [])
        self.checks = checks
        self.gpu_btn.setVisible(any(c.get("action") == "gpu" for c in checks))
        self.ytdlp_btn.setVisible(any(c.get("action") == "ytdlp" for c in checks))
        self.table.setRowCount(len(checks))
        bold = QFont()
        bold.setBold(True)
        for row, check in enumerate(checks):
            symbol, color = STATUS_LABEL.get(check.get("status"), ("?", QColor("gray")))
            if self.palette().color(self.palette().ColorRole.Base).lightness() < 128:
                color = color.lighter(160)  # koyu zeminde koyu yeşil/kırmızı okunmuyor
            icon = QTableWidgetItem(symbol)
            icon.setForeground(color)
            icon.setFont(bold)
            icon.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table.setItem(row, 0, icon)
            self.table.setItem(row, 1, QTableWidgetItem(check.get("name", "")))
            text = check.get("detail", "")
            if check.get("hint"):
                text += "\n→ " + check["hint"]
            self.table.setItem(row, 2, QTableWidgetItem(text))
        fails = sum(1 for c in checks if c.get("status") == "fail")
        warns = sum(1 for c in checks if c.get("status") == "warn")
        if fails:
            self.status.setText(f"{fails} sorun, {warns} uyarı bulundu.")
        elif warns:
            self.status.setText(f"Sorun yok; {warns} uyarı var.")
        else:
            self.status.setText("Her şey hazır.")
        self.checked.emit(checks)

    def _install_gpu(self) -> None:
        dialog = GpuPrepareDialog(config.load_settings(), self)
        dialog.exec()
        if dialog.succeeded:
            self.run()

    def _update_ytdlp(self) -> None:
        dialog = YtdlpUpdateDialog(config.load_settings(), self)
        dialog.exec()
        if dialog.succeeded:
            self.run()


class DoctorDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Sistem Kontrolü")
        self.resize(820, 420)
        self.panel = DoctorPanel(self)
        close_btn = QPushButton("Kapat")
        close_btn.clicked.connect(self.close)
        self.panel.bottom.addWidget(close_btn)
        layout = QVBoxLayout(self)
        layout.addWidget(self.panel)

    def reject(self) -> None:  # Esc, çarpı ve Kapat hep buradan geçer
        self.panel.stop()
        super().reject()


class ScriptDialog(QDialog):
    """Bir hazırlık betiğini (scripts/*.py) işçi süreçte çalıştırıp çıktısını gösterir."""

    script_name = ""
    title = ""
    info_text = ""

    def __init__(self, settings: config.Settings, parent=None, options: list[tuple[str, str]] | None = None,
                 current: str = ""):
        super().__init__(parent)
        self.setWindowTitle(self.title)
        self.resize(760, 440)
        self.settings = settings
        self.succeeded = False
        info = QLabel(self.info_text)
        info.setWordWrap(True)
        self.option_combo = QComboBox()
        for label, data in options or []:
            self.option_combo.addItem(label, data)
        self.option_combo.setVisible(bool(options))
        if current:
            self.option_combo.setCurrentIndex(max(0, self.option_combo.findData(current)))
        self.start_btn = QPushButton("Başlat")
        self.start_btn.clicked.connect(self.start)
        self.cancel_btn = QPushButton("İptal")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(lambda: self.worker.cancel())
        top = QHBoxLayout()
        top.addWidget(self.option_combo, 1)
        if not options:
            top.addStretch(1)
        top.addWidget(self.start_btn)
        top.addWidget(self.cancel_btn)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(2000)
        layout = QVBoxLayout(self)
        layout.addWidget(info)
        layout.addLayout(top)
        layout.addWidget(self.output, 1)
        self.worker = Worker(self)
        self.worker.log_line.connect(self.output.appendPlainText)
        self.worker.finished.connect(self._on_finished)

    def script_args(self) -> list[str]:
        """Betiğe verilecek ek argümanlar."""
        return []

    def on_success(self) -> None:
        """Betik başarıyla bittiğinde ayarları günceller."""

    def start(self) -> None:
        script = config.script_path(self.script_name)
        if not script.is_file():
            QMessageBox.warning(self, self.title, f"Betik bulunamadı: {script}")
            return
        self.output.clear()
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.worker.start_script([str(script), *self.script_args()])

    def _models_dir_args(self) -> list[str]:
        return ["--models-dir", self.settings.models_dir] if self.settings.models_dir else []

    def _on_finished(self, ok: bool, _result: dict, error: str) -> None:
        self.start_btn.setEnabled(True)
        self.cancel_btn.setEnabled(False)
        if ok:
            self.succeeded = True
            self.on_success()
            self.output.appendPlainText("\n✓ Hazır.")
        else:
            self.output.appendPlainText(f"\n✗ {error}")

    def reject(self) -> None:  # Esc de çarpı da buradan geçer
        if self.worker.is_running():
            answer = QMessageBox.question(self, self.title, "Hazırlık sürüyor. İptal edilsin mi?")
            if answer != QMessageBox.StandardButton.Yes:
                return
            self.worker.cancel()
        super().reject()


class NllbPrepareDialog(ScriptDialog):
    """scripts/nllb_donustur.py: NLLB modelini indirip CTranslate2 biçimine dönüştürür."""

    script_name = "nllb_donustur.py"
    title = "NLLB çeviri modelini hazırla"
    info_text = (
        "Çevrimdışı çeviri modeli bir kez indirilip dönüştürülür. 1.3B modeli için yaklaşık 5,5 GB "
        "indirilir, sonuç ~1,4 GB yer kaplar. 3.3B için ~17,5 GB indirilir (sonuç ~3,4 GB; "
        "dönüştürürken ~20 GB bellek gerekir). 600M en hafifidir (~2,5 GB indirme). "
        "NLLB-200'ün lisansı ticari olmayan kullanım içindir (CC-BY-NC 4.0)."
    )

    def __init__(self, settings: config.Settings, parent=None):
        options = [
            ("NLLB 1.3B (önerilen)", "1.3B"),
            ("NLLB 3.3B (en büyük; ölçümde 1.3B'den belirgin iyi değil)", "3.3B"),
            ("NLLB 600M (daha hafif)", "600M"),
        ]
        super().__init__(settings, parent, options, size_of(settings.nllb_model))
        self.model_combo = self.option_combo

    def script_args(self) -> list[str]:
        return ["--model", self.option_combo.currentData(), *self._models_dir_args()]

    def on_success(self) -> None:
        self.settings.nllb_model = folder_for(self.option_combo.currentData())
        config.save_settings(self.settings)


class LlmPrepareDialog(ScriptDialog):
    """scripts/llm_hazirla.py: llama.cpp sunucusunu ve seçilen GGUF modelini indirir."""

    script_name = "llm_hazirla.py"
    title = "Yerel dil modelini hazırla"
    info_text = (
        "Çeviri için yerel büyük dil modeli bir kez indirilir: llama.cpp (~377 MB, NVIDIA ekran kartı için) "
        "ve seçilen model (~5 GB). Çeviri sırasında ekran kartında ~6–8 GB bellek kullanır. "
        "Önerilen Hy-MT3 modeli çeviriye özeldir ve ölçümlerde NLLB'den belirgin daha iyidir."
    )

    def __init__(self, settings: config.Settings, parent=None):
        from ..translate.llm import DEFAULT_MODEL, LLM_MODELS

        options = []
        for name, info in LLM_MODELS.items():
            mark = " (önerilen)" if name == DEFAULT_MODEL else ""
            options.append((f"{name.removesuffix('.gguf')} — {info.size}, {info.license}{mark}", name))
        current = settings.llm_model if settings.llm_model in LLM_MODELS else DEFAULT_MODEL
        super().__init__(settings, parent, options, current)

    def script_args(self) -> list[str]:
        return ["--model", self.option_combo.currentData(), *self._models_dir_args()]

    def on_success(self) -> None:
        # Betik seçimi ayar dosyasına yazar (motor NLLB ise yerel dil modeline geçer); bellekteki kopyayı eşitle.
        saved = config.load_settings()
        self.settings.llm_model = saved.llm_model
        self.settings.engine = saved.engine


class YtdlpUpdateDialog(ScriptDialog):
    """otoaltyazi.ytdlp_update: linkten indirmeyi yapan yt-dlp'yi pip ile günceller."""

    title = "yt-dlp'yi güncelle"
    info_text = (
        "Linkten video indirmeyi yt-dlp yapar. YouTube gibi siteler değiştikçe eski sürümler indiremez hâle "
        "gelir; yeni sürüm genellikle birkaç gün içinde çıkar. Güncelleme PyPI'den indirilir (~3 MB) ve "
        "uygulamayı yeniden başlatmadan sonraki indirmede kullanılır."
    )

    def start(self) -> None:
        self.output.clear()
        self.start_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.worker.start_script(["-m", "otoaltyazi.ytdlp_update"])


class GpuPrepareDialog(ScriptDialog):
    """scripts/gpu_hazirla.py: CUDA kütüphanelerini (cuBLAS, cudart) kurar."""

    script_name = "gpu_hazirla.py"
    title = "GPU desteğini kur"
    info_text = (
        "NVIDIA ekran kartında çalışmak için CUDA kütüphaneleri (cuBLAS) bir kez indirilir: "
        "~600 MB indirme, ~925 MB yer. Transkript ekran kartında işlemciye göre 10–30 kat hızlı çıkar. "
        "Kurulumdan sonra uygulamayı yeniden başlatmanız gerekmez."
    )
