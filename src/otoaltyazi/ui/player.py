"""Video önizleme: QMediaPlayer + altyazı katmanı."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QRectF, QSizeF, Qt, QUrl, Signal
from PySide6.QtGui import QActionGroup, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QGraphicsVideoItem
from PySide6.QtWidgets import (
    QComboBox,
    QGraphicsItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .. import languages
from ..models import Project
from ..segment import wrap_lines
from . import icons, ui_state
from .cue_table import format_time

SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)


class SubtitleItem(QGraphicsItem):
    """Kenarlıklı, ortalanmış altyazı yazısı."""

    def __init__(self):
        super().__init__()
        self._text = ""
        self._rect = QRectF()
        self.setZValue(10)

    def set_text(self, text: str, rect: QRectF) -> None:
        if text == self._text and rect == self._rect:
            return
        self.prepareGeometryChange()
        self._text, self._rect = text, rect
        self.update()

    def boundingRect(self) -> QRectF:
        return self._rect

    def paint(self, painter: QPainter, option, widget=None) -> None:
        if not self._text or self._rect.isEmpty():
            return
        size = max(10.0, self._rect.height() * 0.055)
        font = QFont("Segoe UI", 1)
        font.setPixelSize(int(size))
        font.setBold(True)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        lines = self._text.split("\n")
        metrics = QFontMetricsF(font)
        line_h = metrics.height()
        bottom = self._rect.bottom() - self._rect.height() * 0.06
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.WindingFill)  # harf içinde üst üste binen çizgiler delik açmasın
        for i, line in enumerate(lines):
            width = metrics.horizontalAdvance(line)
            x = self._rect.center().x() - width / 2
            y = bottom - (len(lines) - 1 - i) * line_h - metrics.descent()
            path.addText(x, y, font, line)
        painter.setPen(QPen(QColor(0, 0, 0, 230), size * 0.12, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255))
        painter.drawPath(path)


class VideoView(QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QGraphicsScene(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setBackgroundBrush(QColor(16, 16, 16))
        self.setFrameShape(QGraphicsView.Shape.NoFrame)
        self.video_item = QGraphicsVideoItem()
        self.scene().addItem(self.video_item)
        self.subtitle = SubtitleItem()
        self.scene().addItem(self.subtitle)
        self.video_item.nativeSizeChanged.connect(lambda _s: self._fit())
        self._text = ""
        self._message = ""

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        w, h = max(1, self.viewport().width()), max(1, self.viewport().height())
        self.scene().setSceneRect(0, 0, w, h)
        self.video_item.setPos(0, 0)
        self.video_item.setSize(QSizeF(w, h))
        self._update_subtitle()

    def _video_rect(self) -> QRectF:
        rect = self.video_item.boundingRect()
        native = self.video_item.nativeSize()
        if native.isEmpty():
            return rect
        scaled = native.scaled(rect.size(), Qt.AspectRatioMode.KeepAspectRatio)
        x = rect.x() + (rect.width() - scaled.width()) / 2
        y = rect.y() + (rect.height() - scaled.height()) / 2
        return QRectF(x, y, scaled.width(), scaled.height())

    def set_subtitle(self, text: str) -> None:
        self._text = text
        self._update_subtitle()

    def _update_subtitle(self) -> None:
        self.subtitle.set_text(self._text, self._video_rect())

    def message(self) -> str:
        return self._message

    def set_message(self, text: str) -> None:
        """Görüntü yokken alanın ortasında nedenini söyler (boş: yazı yok)."""
        if text != self._message:
            self._message = text
            self.video_item.setVisible(not text)  # önceki videonun son karesi arkada kalmasın
            self.viewport().update()

    def drawForeground(self, painter: QPainter, rect) -> None:
        if self._message:
            painter.setPen(QColor(190, 194, 204))
            painter.drawText(self.sceneRect().adjusted(24, 24, -24, -24),
                             Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._message)


class LocateButton(QPushButton):
    """"Video bulunamadı" yazısının altındaki düğme; görüntü alanıyla birlikte ortalanır."""

    def __init__(self, view: VideoView):
        super().__init__("Videonun yerini göster…", view)
        self.setObjectName("Primary")
        self.hide()
        view.installEventFilter(self)

    def place(self) -> None:
        self.adjustSize()
        area = self.parentWidget().rect()
        self.move((area.width() - self.width()) // 2,
                  min(area.height() - self.height() - 8, area.center().y() + 46))

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.place()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.place()
        return super().eventFilter(obj, event)


class SeekSlider(QSlider):
    """İlerleme çubuğu (ms): tıklanan yere gider. Düz QSlider tıklamada yalnızca bir adım kayar."""

    HANDLE = 12  # temadaki tutamağın genişliği

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setSingleStep(1000)
        self.setPageStep(5000)

    def _value_at(self, x: float) -> int:
        return QStyle.sliderValueFromPosition(self.minimum(), self.maximum(), round(x - self.HANDLE / 2),
                                              max(1, self.width() - self.HANDLE))

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.maximum() <= self.minimum():
            event.ignore()
            return
        self.setSliderDown(True)
        self.setSliderPosition(self._value_at(event.position().x()))

    def mouseMoveEvent(self, event) -> None:
        if self.isSliderDown():
            self.setSliderPosition(self._value_at(event.position().x()))

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(False)


class Player(QWidget):
    position_changed = Signal(float)  # saniye
    failed = Signal(str)  # video önizlenemiyor (Qt'nin açıklaması)
    locate_requested = Signal()  # video bulunamadı: kullanıcı yeni yerini gösterecek

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project: Project | None = None
        self.subtitle_lang = ""  # "" = orijinal
        self.wrap: tuple[int, int] = (42, 2)
        self.speaker_style = "none"  # dışa aktarımdaki gibi konuşmacı işareti (subtitles.SPEAKER_STYLES)

        self.view = VideoView(self)
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setVideoOutput(self.view.video_item)

        self.play_btn = QPushButton(self)
        self.play_btn.setObjectName("PlayButton")
        self.play_btn.setFixedSize(46, 46)
        self.play_btn.setToolTip("Oynat / duraklat (Ctrl+Boşluk)")
        self.play_btn.setAccessibleName("Oynat")
        self.play_btn.clicked.connect(self.toggle)
        icons.set_icon(self.play_btn, "play", role="primary", size=18)
        self.back_btn = QToolButton(self)
        self.back_btn.setToolTip("5 saniye geri")
        self.back_btn.setAccessibleName("5 saniye geri")
        icons.set_icon(self.back_btn, "back5", size=20)
        self.back_btn.clicked.connect(lambda: self.skip(-5))
        self.fwd_btn = QToolButton(self)
        self.fwd_btn.setToolTip("5 saniye ileri")
        self.fwd_btn.setAccessibleName("5 saniye ileri")
        icons.set_icon(self.fwd_btn, "fwd5", size=20)
        self.fwd_btn.clicked.connect(lambda: self.skip(5))
        for button in (self.back_btn, self.fwd_btn):
            button.setFixedSize(38, 38)
        self.slider = SeekSlider(self)
        self.slider.setRange(0, 0)
        self.slider.setAccessibleName("Video konumu")
        # Sürükleme, tıklama, ok tuşları ve tekerlek; oynatırken çubuğun kendi ilerlemesi bu sinyali yaymaz.
        self.slider.actionTriggered.connect(lambda _action: self.seek(self.slider.sliderPosition() / 1000))
        self.slider.setObjectName("SeekBar")
        self.time_label = QLabel("00:00.000 / 00:00.000", self)
        self.time_label.setObjectName("TimeLabel")
        self.sub_combo = QComboBox(self)
        self.sub_combo.setToolTip("Önizlemede gösterilecek altyazı")
        self.sub_combo.setMinimumWidth(84)  # dar pencerede kısalabilir
        self.sub_combo.currentIndexChanged.connect(self._on_sub_changed)

        self._missing = False  # videonun dosyası yerinde yok
        self.locate_btn = LocateButton(self.view)
        self.locate_btn.clicked.connect(self.locate_requested)
        self.row = -1  # düzenleyicide seçili satır
        self._build_playback_tools()

        # Clipchamp tarzı: ince ilerleme çubuğu, altında solda süre, ortada oynatma, sağda altyazı seçimi
        controls = QGridLayout()
        controls.setContentsMargins(4, 0, 4, 0)
        left = QHBoxLayout()
        left.addWidget(self.time_label)
        left.addStretch(1)
        middle = QHBoxLayout()
        middle.setSpacing(10)
        middle.addWidget(self.back_btn)
        middle.addWidget(self.play_btn)
        middle.addWidget(self.fwd_btn)
        right = QHBoxLayout()
        right.addStretch(1)
        cc = QToolButton(self)  # yalnızca simge (temayla yeniden renklenir)
        cc.setObjectName("IconOnly")
        cc.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        cc.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        icons.set_icon(cc, "chat", role="muted", size=16)
        self._cc_label = cc
        right.addWidget(cc)
        right.addWidget(self.sub_combo)
        controls.addLayout(left, 0, 0)
        controls.addLayout(middle, 0, 1)
        controls.addLayout(right, 0, 2)
        controls.setColumnStretch(0, 1)
        controls.setColumnStretch(2, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.view, 1)
        seek_row = QHBoxLayout()
        seek_row.setSpacing(2)
        seek_row.addWidget(self.slider, 1)
        seek_row.addSpacing(6)
        for button in (self.loop_btn, self.speed_btn, self.volume_btn):
            seek_row.addWidget(button)
        layout.addLayout(seek_row)
        layout.addLayout(controls)

        self.player.positionChanged.connect(self._on_position)
        self.player.durationChanged.connect(self._on_duration)
        self.player.playbackStateChanged.connect(self._on_state)
        self.player.mediaStatusChanged.connect(self._on_status)
        self.player.errorOccurred.connect(self._on_error)
        self._fresh = False  # yeni yüklendi: hazır olunca ilk kare gösterilecek

    def _build_playback_tools(self) -> None:
        """İlerleme çubuğunun sağındaki düğmeler: satır tekrarı, hız ve ses düzeyi."""
        self.loop_btn = QToolButton(self)
        self.loop_btn.setCheckable(True)
        self.loop_btn.setToolTip("Seçili satırı tekrar tekrar çal (Ctrl+R)")
        self.loop_btn.setAccessibleName("Seçili satırı tekrarla")
        icons.set_icon(self.loop_btn, "repeat", size=16)
        self.loop_btn.toggled.connect(self._on_loop)

        self.speed_btn = QToolButton(self)
        self.speed_btn.setToolTip("Oynatma hızı")
        speeds = QMenu(self.speed_btn)
        self._speeds = QActionGroup(self)
        for rate in SPEEDS:
            action = speeds.addAction(f"{rate:g}×".replace(".", ","))
            action.setCheckable(True)
            action.setData(rate)
            self._speeds.addAction(action)
        self._speeds.triggered.connect(lambda action: self.set_speed(action.data()))
        self.speed_btn.setMenu(speeds)
        self.set_speed(1.0)

        self.volume_btn = QToolButton(self)
        self.volume_btn.setToolTip("Ses düzeyi")
        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setFixedWidth(140)
        self.volume_slider.setAccessibleName("Ses düzeyi")
        self.volume_label = QLabel()
        self.volume_label.setFixedWidth(self.volume_label.fontMetrics().horizontalAdvance("%100") + 8)
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(12, 6, 12, 6)
        row.addWidget(self.volume_slider)
        row.addWidget(self.volume_label)
        volume_menu = QMenu(self.volume_btn)
        holder = QWidgetAction(volume_menu)
        holder.setDefaultWidget(box)
        volume_menu.addAction(holder)
        self.mute_action = volume_menu.addAction("Sesi kapat")
        self.mute_action.setCheckable(True)
        volume_menu.aboutToHide.connect(self._save_volume)
        self.volume_btn.setMenu(volume_menu)
        saved = ui_state.get("ses", 100)
        self.volume_slider.setValue(saved if isinstance(saved, int) else 100)
        self.mute_action.setChecked(ui_state.get("sessiz", False) is True)
        self.volume_slider.valueChanged.connect(self._on_volume_moved)
        self.mute_action.toggled.connect(self._apply_volume)
        self._apply_volume()

        for button in (self.speed_btn, self.volume_btn):
            button.setObjectName("MenuTool")
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setAccessibleName(button.toolTip())
        for button, width in ((self.loop_btn, 30), (self.speed_btn, 46), (self.volume_btn, 30)):
            button.setFixedSize(width, 28)

    # --- Kaynak ve altyazılar ---

    def load(self, path: str | Path | None) -> None:
        self._fresh = self._missing = False
        self.player.stop()
        self.view.set_message("")
        self.view.set_subtitle("")
        if path and Path(path).is_file():
            self._fresh = True
            self.player.setSource(QUrl.fromLocalFile(str(path)))
            self._on_status(self.player.mediaStatus())  # aynı dosya yeniden açıldıysa Qt haber vermez
        else:
            self.player.setSource(QUrl())
            self._on_duration(0)
            if path:
                self._missing = True
                self.view.set_message(f"Video bulunamadı:\n{path}")
        self.locate_btn.setVisible(self._missing and self.project is not None)

    def set_project(self, project: Project | None) -> None:
        self.project = project
        self.locate_btn.setVisible(self._missing and project is not None)
        self.refresh_languages()
        self._update_subtitle(self.player.position() / 1000)

    def refresh_languages(self) -> None:
        current = self.subtitle_lang
        self.sub_combo.blockSignals(True)
        self.sub_combo.clear()
        self.sub_combo.addItem("Kapalı", None)
        if self.project is not None:
            self.sub_combo.addItem(f"Orijinal ({languages.name_of(self.project.language)})", "")
            for lang in self.project.translations:
                self.sub_combo.addItem(languages.name_of(lang), lang)
        idx = self.sub_combo.findData(current)
        self.sub_combo.setCurrentIndex(idx if idx >= 0 else min(1, self.sub_combo.count() - 1))
        self.sub_combo.blockSignals(False)
        self.subtitle_lang = self.sub_combo.currentData()

    def show_language(self, lang: str) -> None:
        idx = self.sub_combo.findData(lang)
        if idx >= 0:
            self.sub_combo.setCurrentIndex(idx)

    def _on_sub_changed(self) -> None:
        self.subtitle_lang = self.sub_combo.currentData()
        self._update_subtitle(self.player.position() / 1000)

    def _update_subtitle(self, seconds: float) -> None:
        text = ""
        if self.project is not None and self.subtitle_lang is not None and not self._missing:
            for i, cue in enumerate(self.project.cues):
                if cue.start <= seconds < cue.end:
                    if self.subtitle_lang == "":
                        text = cue.text
                        lang = self.project.language
                    else:
                        track = self.project.translations.get(self.subtitle_lang)
                        text = track.texts[i] if track and i < len(track.texts) else ""
                        lang = self.subtitle_lang
                    if text:
                        no_space = languages.is_no_space(lang)
                        width = 18 if no_space else self.wrap[0]
                        text = self._speaker_mark(i) + wrap_lines(text, width, self.wrap[1], no_space, lang)
                    break
        self.view.set_subtitle(text)

    def _speaker_mark(self, row: int) -> str:
        if self.project is None or self.speaker_style not in ("dash", "name"):
            return ""
        speaker = self.project.cues[row].speaker
        if speaker is None:
            return ""
        prev = next((c.speaker for c in reversed(self.project.cues[:row]) if c.speaker is not None), None)
        if prev is None:
            return f"{self.project.speaker_name(speaker)}: " if self.speaker_style == "name" else ""
        if prev == speaker:
            return ""
        return "- " if self.speaker_style == "dash" else f"{self.project.speaker_name(speaker)}: "

    def refresh_subtitle(self) -> None:
        self._update_subtitle(self.player.position() / 1000)

    # --- Satır tekrarı, hız, ses ---

    def set_row(self, row: int) -> None:
        """Düzenleyicide seçili satır (tekrar açıksa çalınacak satır)."""
        self.row = row

    def _loop_span(self) -> tuple[int, int] | None:
        """Tekrarlanan satır (ms); tekrar kapalıysa ya da satır seçili değilse None."""
        if not self.loop_btn.isChecked() or self.project is None or not 0 <= self.row < len(self.project.cues):
            return None
        cue = self.project.cues[self.row]
        return int(cue.start * 1000), int(cue.end * 1000)

    def _enter_loop(self) -> None:
        """Tekrar açıkken oynatma noktası satırın dışındaysa satırın başına gider."""
        span = self._loop_span()
        if span is not None and not span[0] <= self.player.position() < span[1]:
            self.seek(span[0] / 1000)

    def _on_loop(self, _on: bool) -> None:
        self._enter_loop()

    def set_speed(self, rate: float) -> None:
        self.player.setPlaybackRate(rate)
        self.speed_btn.setText(f"{rate:g}×".replace(".", ","))
        for action in self._speeds.actions():
            action.setChecked(action.data() == rate)

    def _on_volume_moved(self, _value: int) -> None:
        self.mute_action.setChecked(False)
        self._apply_volume()

    def _apply_volume(self, *_args) -> None:
        value, muted = self.volume_slider.value(), self.mute_action.isChecked()
        # Kulak sesi logaritmik duyar: çubuğun ortası "yarısı kadar ses" gibi gelsin.
        self.audio.setVolume(QAudio.convertVolume(value / 100, QAudio.VolumeScale.LogarithmicVolumeScale,
                                                  QAudio.VolumeScale.LinearVolumeScale))
        self.audio.setMuted(muted)
        self.volume_label.setText(f"%{value}")
        icons.set_icon(self.volume_btn, "mute" if muted or value == 0 else "volume", size=16)

    def _save_volume(self) -> None:
        ui_state.put("ses", self.volume_slider.value())
        ui_state.put("sessiz", self.mute_action.isChecked())

    # --- Oynatma ---

    def toggle(self) -> None:
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self._enter_loop()
            self.player.play()

    def skip(self, seconds: float) -> None:
        self.seek(max(0.0, self.player.position() / 1000 + seconds))

    def seek(self, seconds: float) -> None:
        if (self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
                and self.player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia):
            self.player.pause()  # sona gelip duran oynatıcı sarılan kareyi çizmez
        self.player.setPosition(int(seconds * 1000))

    def _show_time(self) -> None:
        self.time_label.setText(f"{format_time(self.player.position() / 1000)} / "
                                f"{format_time(self.player.duration() / 1000)}")

    def _on_duration(self, ms: int) -> None:
        self.slider.setRange(0, ms)
        self._show_time()

    def _on_status(self, status) -> None:
        if not self._fresh or status != QMediaPlayer.MediaStatus.LoadedMedia:
            return
        self._fresh = False
        if self.player.hasVideo():
            self.player.pause()  # durmuş oynatıcı kare çizmez; duraklatınca ilk kare görünür
        else:
            self.view.set_message("Bu dosyada yalnızca ses var.")

    def _on_position(self, ms: int) -> None:
        span = self._loop_span()
        if span is not None and ms >= span[1] and self.is_playing():
            self.player.setPosition(span[0])
            return
        if not self.slider.isSliderDown():
            self.slider.setValue(ms)
        self._show_time()
        self._update_subtitle(ms / 1000)
        self.position_changed.emit(ms / 1000)

    def _on_state(self, state) -> None:
        playing = state == QMediaPlayer.PlaybackState.PlayingState
        icons.set_icon(self.play_btn, "pause" if playing else "play", role="primary", size=18)
        self.play_btn.setAccessibleName("Duraklat" if playing else "Oynat")

    def _on_error(self, _error, message: str) -> None:
        self._fresh = False
        self.view.set_message("Bu dosya önizlenemiyor: bozuk olabilir ya da biçimi desteklenmiyor.")
        self.failed.emit(message)

    def is_playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
