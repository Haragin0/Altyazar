"""Birebir yakma önizlemesi: dışa aktarmayla aynı ASS dosyası ve ffmpeg 'ass' filtresiyle tek kare."""

from __future__ import annotations

import copy
import logging
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
)

from .. import config, languages, media
from ..models import Project
from .cue_table import format_time

log = logging.getLogger(__name__)


class PreviewJob(QThread):
    """Tek bir kareyi arka planda üretir."""

    rendered = Signal(int, str)  # istek no, PNG yolu
    failed = Signal(int, str)

    def __init__(self, request: int, project: Project, settings: config.Settings, lang: str, seconds: float,
                 output: Path, info: media.MediaInfo, paths: media.FFmpegPaths, parent=None):
        super().__init__(parent)
        self.request = request
        self.args = (project, settings, lang, seconds, output)
        self.info, self.paths = info, paths

    def run(self) -> None:
        from ..pipeline import burn_preview

        try:
            path = burn_preview(*self.args, info=self.info, paths=self.paths)
            self.rendered.emit(self.request, str(path))
        except Exception as exc:  # ffmpeg ya da dosya hatası pencerede gösterilir
            log.warning("Yakma önizlemesi üretilemedi: %s", exc)
            self.failed.emit(self.request, str(exc))


class ScaledImage(QLabel):
    """Pencere boyutuna oranını koruyarak sığan görüntü."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap: QPixmap | None = None
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("background: black; color: gray;")

    def set_image(self, pixmap: QPixmap | None) -> None:
        self._pixmap = pixmap
        self._rescale()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            self.setPixmap(QPixmap())
            return
        self.setPixmap(self._pixmap.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))


class BurnPreviewDialog(QDialog):
    """Ana pencerenin yakma stili denetimlerini kullanır; değişiklikler ana panele ve ayarlara yazılır."""

    def __init__(self, window, info: media.MediaInfo, paths: media.FFmpegPaths, seconds: float):
        super().__init__(window)
        self.window_ = window
        self.info, self.paths = info, paths
        self.setWindowTitle("Yakma önizlemesi")
        self.resize(1000, 720)
        self._request = 0
        self._job: PreviewJob | None = None
        self._pending = False
        self._out_dir = config.cache_dir() / "onizleme"
        self.last_image = ""

        layout = QVBoxLayout(self)
        self.image = ScaledImage()
        self.image.setText("Kare hazırlanıyor…")
        layout.addWidget(self.image, 1)

        nav = QHBoxLayout()
        self.prev_btn = QPushButton("◀ Önceki satır")
        self.prev_btn.clicked.connect(lambda: self._jump(-1))
        self.next_btn = QPushButton("Sonraki satır ▶")
        self.next_btn.clicked.connect(lambda: self._jump(1))
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, max(1, int((info.duration or self._project().cues[-1].end) * 10)))
        self.slider.valueChanged.connect(self._on_slider)
        self.slider.sliderReleased.connect(self.render)
        self.time_label = QLabel("")
        self.time_label.setMinimumWidth(80)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.slider, 1)
        nav.addWidget(self.time_label)
        nav.addWidget(self.next_btn)
        layout.addLayout(nav)

        style = QHBoxLayout()
        style.addWidget(QLabel("Dil:"))
        self.lang_combo = QComboBox()
        project = self._project()
        for code in project.translations:
            if any(t.strip() for t in project.translations[code].texts):
                self.lang_combo.addItem(languages.name_of(code), code)
        self.lang_combo.addItem(f"{languages.name_of(project.language)} (orijinal)", project.language)
        style.addWidget(self.lang_combo)
        style.addSpacing(12)
        style.addWidget(QLabel("Konum:"))
        self.pos_combo = self._mirror_combo(window.burn_pos)
        style.addWidget(self.pos_combo)
        style.addWidget(QLabel("Renk:"))
        self.color_combo = self._mirror_combo(window.burn_color)
        style.addWidget(self.color_combo)
        style.addWidget(QLabel("Boyut:"))
        self.scale_spin = QDoubleSpinBox()
        self.scale_spin.setRange(window.burn_scale.minimum(), window.burn_scale.maximum())
        self.scale_spin.setSingleStep(0.1)
        self.scale_spin.setDecimals(1)
        self.scale_spin.setSuffix(" ×")
        self.scale_spin.setValue(window.burn_scale.value())
        style.addWidget(self.scale_spin)
        self.box_check = QCheckBox("Koyu kutu")
        self.box_check.setChecked(window.burn_bg.isChecked())
        style.addWidget(self.box_check)
        self.highlight_check = QCheckBox("Kelime vurgusu")
        self.highlight_check.setToolTip(window.burn_highlight.toolTip())
        self.highlight_check.setChecked(window.burn_highlight.isChecked())
        style.addWidget(self.highlight_check)
        self.bilingual_check = QCheckBox("Çift dilli")
        self.bilingual_check.setToolTip(window.bilingual_check.toolTip())
        self.bilingual_check.setChecked(window.bilingual_check.isChecked())
        style.addWidget(self.bilingual_check)
        style.addStretch(1)
        layout.addLayout(style)
        self._choose_language()

        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.status.setProperty("muted", True)
        layout.addWidget(self.status)
        buttons = QDialogButtonBox()
        buttons.addButton("Kapat", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.lang_combo.currentIndexChanged.connect(lambda _i: self.render())
        for combo in (self.pos_combo, self.color_combo):
            combo.currentIndexChanged.connect(self._style_changed)
        self.scale_spin.valueChanged.connect(self._style_changed)
        self.box_check.toggled.connect(self._style_changed)
        self.highlight_check.toggled.connect(self._style_changed)
        self.bilingual_check.toggled.connect(self._style_changed)

        self.slider.blockSignals(True)
        self.slider.setValue(int(round(seconds * 10)))
        self.slider.blockSignals(False)
        self._update_time_label()
        self.render()

    # --- Yardımcılar ---

    def _project(self) -> Project:
        return self.window_.project

    @staticmethod
    def _mirror_combo(source: QComboBox) -> QComboBox:
        combo = QComboBox()
        for i in range(source.count()):
            combo.addItem(source.itemText(i), source.itemData(i))
        combo.setCurrentIndex(source.currentIndex())
        return combo

    def _choose_language(self) -> None:
        """Varsayılan: yakılacak ilk dil, yoksa ilk hedef dil (dışa aktarmadaki seçimle aynı)."""
        settings = self.window_.settings
        for code in [*settings.hard_langs, *settings.target_langs]:
            info = languages.get(code)
            idx = self.lang_combo.findData(info.code if info else code)
            if idx >= 0:
                self.lang_combo.setCurrentIndex(idx)
                return

    def seconds(self) -> float:
        return self.slider.value() / 10

    def _update_time_label(self) -> None:
        self.time_label.setText(format_time(self.seconds()))

    def _on_slider(self, _value: int) -> None:
        self._update_time_label()
        if not self.slider.isSliderDown():
            self.render()

    def _jump(self, direction: int) -> None:
        """Önceki/sonraki satırın ortasına gider."""
        now = self.seconds()
        mids = [(c.start + c.end) / 2 for c in self._project().cues if c.text.strip()]
        if direction > 0:
            target = next((m for m in mids if m > now + 0.05), None)
        else:
            target = next((m for m in reversed(mids) if m < now - 0.05), None)
        if target is not None:
            self.slider.setValue(int(round(target * 10)))

    def _style_changed(self, *_args) -> None:
        """Stil ana paneldeki denetimlere yazılır; böylece dışa aktarma aynı stili kullanır."""
        w = self.window_
        w.burn_pos.setCurrentIndex(self.pos_combo.currentIndex())
        w.burn_color.setCurrentIndex(self.color_combo.currentIndex())
        w.burn_scale.setValue(self.scale_spin.value())
        w.burn_bg.setChecked(self.box_check.isChecked())
        w.burn_highlight.setChecked(self.highlight_check.isChecked())
        w.bilingual_check.setChecked(self.bilingual_check.isChecked())
        self.render()

    # --- Üretim ---

    def render(self) -> None:
        """Son isteği üretir; üretim sürerken gelen istekler tek bir bekleyen isteğe katlanır."""
        if self._job is not None and self._job.isRunning():
            self._pending = True
            return
        self._pending = False
        w = self.window_
        w._sync_settings()
        self._request += 1
        self._out_dir.mkdir(parents=True, exist_ok=True)
        output = self._out_dir / f"kare{self._request % 2}.png"
        job = PreviewJob(self._request, copy.deepcopy(self._project()), copy.deepcopy(w.settings),
                         self.lang_combo.currentData(), self.seconds(), output, self.info, self.paths, self)
        job.rendered.connect(self._on_rendered)
        job.failed.connect(self._on_failed)
        job.finished.connect(self._on_job_finished)
        self._job = job
        self.status.setText("Kare hazırlanıyor…")
        job.start()

    def _on_rendered(self, request: int, path: str) -> None:
        self.last_image = path
        self.image.set_image(QPixmap(path))
        info = self.info
        self.status.setText(
            f"Video {info.width}×{info.height} · {format_time(self.seconds())}. Kare, dışa aktarmadaki "
            "ASS dosyası ve ffmpeg filtresiyle üretildi: yakılmış videoda aynen böyle görünür. "
            "Stil değişiklikleri ana paneldeki yakma ayarlarına da yazılır.")

    def _on_failed(self, _request: int, error: str) -> None:
        self.image.set_image(None)
        self.image.setText("Önizleme üretilemedi")
        self.status.setText(error)

    def _on_job_finished(self) -> None:
        job, self._job = self._job, None
        if job is not None:
            job.deleteLater()
        if self._pending:
            self.render()

    def done(self, result: int) -> None:
        if self._job is not None and self._job.isRunning():
            self._job.wait(5000)
        super().done(result)
