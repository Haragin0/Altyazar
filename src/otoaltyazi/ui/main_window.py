"""Ana pencere: önizleme, altyazı listesi, zaman çizelgesi, iş ayarları ve iş adımları."""

from __future__ import annotations

from pathlib import Path
from typing import Callable
import logging
import os

from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtGui import QAction, QActionGroup, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QSpinBox, QScrollArea, QSplitter, QStackedWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from .. import APP_DISPLAY_NAME, config, languages, profiles, whisper_models
from ..download import is_url
from ..importsub import is_subtitle_file
from ..models import PROJECT_SUFFIX, Project
from ..pipeline import real_targets
from ..segment import SegmentRules
from ..subtitles import SPEAKER_STYLES
from ..translate.nllb import model_ready
from .cue_list import CueListView
from .cue_table import CueTableModel
from . import icons, motion, ui_state
from .find_bar import FindBar
from .nav_rail import NavRail
from ..jobs import Job, JobQueue
from .controls import SettingsGroup, SwitchRow
from .home import HomePage
from .home import outputs_for as home_outputs_for
from .queue_page import QueuePage, sources_from_mime
from .theme import THEMES, apply_theme, watch_theme
from .player import Player
from .line_panel import LinePanel
from .sheet import Sheet
from .timeline import PeaksLoader, TimelinePanel
from .worker import Worker
from .window_editing import EditingMixin
from .window_jobs import JobsMixin
from .window_project import ProjectMixin
from .window_tools import ToolsMixin

log = logging.getLogger(__name__)

WHISPER_CHOICES = [
    ("large-v3", "large-v3 (en doğru — önerilen)"),
    ("large-v3-turbo", "large-v3-turbo (daha az GPU belleği; GPU yoksa önerilen)"),
    ("medium", "medium (orta)"),
    ("small", "small (hızlı, daha az doğru)"),
]


class MainWindow(ProjectMixin, EditingMixin, JobsMixin, ToolsMixin, QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = config.load_settings()
        watch_theme()
        self.media_path: str | None = None
        self.project: Project | None = None
        self.project_path: Path | None = None
        self.dirty = False
        self._swapping_project = False
        self._queue: list[Callable[[], bool]] = []
        self._on_result: Callable[[dict], None] | None = None
        self._last_outputs: list[str] = []
        self._autosaved = ""  # son kurtarma kopyasının içeriği (aynıysa yeniden yazılmaz)
        self._autosave_key: tuple[Path | None, str] | None = None  # son kopyanın (proje yolu, video)
        self._autosave_timer = QTimer(self)
        self._autosave_timer.timeout.connect(self.autosave)

        self.setWindowTitle(APP_DISPLAY_NAME)
        self.setAcceptDrops(True)
        self.resize(1400, 900)

        self.worker = Worker(self, keep_alive=self.settings.warm_worker)
        self.worker.progress.connect(self._on_progress)
        self.worker.log_line.connect(self._log)
        self.worker.finished.connect(self._on_finished)

        self._build_ui()
        self._build_menus()
        self._fill_timeline_tools()
        self._load_settings_into_panel()
        self._update_actions()
        self._restore_geometry()
        self.show_home()

    # ------------------------------------------------------------------ Arayüz

    def _build_ui(self) -> None:
        central = QWidget(self)
        root = QVBoxLayout(central)
        root.setContentsMargins(24, 16, 24, 18)
        root.setSpacing(14)

        # Üst çubuk: proje adı ve bilgisi | iş durumu, kontrol durumu, iş ayarları, diğer komutlar, ana adım
        header = QHBoxLayout()
        header.setSpacing(10)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        self.project_title = QLabel("Yeni proje")
        self.project_title.setObjectName("PageTitle")
        info_row = QHBoxLayout()
        info_row.setSpacing(0)
        self.source_label = QLabel("Bir video ya da ses dosyasını pencereye sürükleyin.")
        self.source_label.setProperty("muted", True)
        self.source_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.project_info = QLabel("")
        self.project_info.setProperty("muted", True)
        info_row.addWidget(self.source_label)
        info_row.addWidget(self.project_info)
        info_row.addStretch(1)
        title_box.addWidget(self.project_title)
        title_box.addLayout(info_row)
        header.addLayout(title_box, 1)

        self.job_pill = QFrame()
        self.job_pill.setObjectName("JobPill")
        job = QHBoxLayout(self.job_pill)
        job.setContentsMargins(14, 5, 6, 5)
        job.setSpacing(10)
        self.stage_label = QLabel("")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(150)
        self.cancel_btn = QPushButton("İptal")
        self.cancel_btn.setProperty("mini", True)
        icons.set_icon(self.cancel_btn, "x", size=14)
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_job)
        job.addWidget(self.stage_label)
        job.addWidget(self.progress)
        job.addWidget(self.cancel_btn)
        self.job_pill.hide()
        header.addWidget(self.job_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self.table_info = QPushButton("")
        self.table_info.setObjectName("StatusPill")
        self.table_info.setCursor(Qt.CursorShape.PointingHandCursor)
        icons.set_icon(self.table_info, "dot", role="warn", size=10)
        self.table_info.clicked.connect(self._on_status_pill)
        self.table_info.hide()
        header.addWidget(self.table_info, 0, Qt.AlignmentFlag.AlignVCenter)

        self.more_btn = QToolButton()
        self.more_btn.setObjectName("Outline")
        self.more_btn.setFixedSize(38, 38)
        self.more_btn.setToolTip("Diğer komutlar: dosya, düzen, araçlar, görünüm")
        self.more_btn.setAccessibleName("Diğer komutlar")
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        icons.set_icon(self.more_btn, "more", size=18)
        header.addWidget(self.more_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        # Ana adım: projenin durumuna göre transkript, çeviri ya da dışa aktarma; ok diğer adımları açar.
        self.transcribe_action = QAction("Transkript çıkar", self)
        self.transcribe_action.setToolTip("Konuşmayı yazıya döker")
        self.transcribe_action.triggered.connect(self.start_transcribe)
        self.translate_action = QAction("Çevir", self)
        self.translate_action.setToolTip("Seçili hedef dillere çevirir")
        self.translate_action.triggered.connect(self.start_translate)
        self.export_action = QAction("Dışa aktar", self)
        self.export_action.setToolTip("Seçili çıktıları yazar")
        self.export_action.triggered.connect(self.start_export)
        self.auto_action = QAction("Hepsini otomatik yap", self)
        self.auto_action.setToolTip("Transkript, çeviri ve dışa aktarmayı sırayla yapar")
        self.auto_action.triggered.connect(self.start_all)
        self.steps_menu = QMenu(self)
        self.steps_menu.setToolTipsVisible(True)
        for action in (self.transcribe_action, self.translate_action, self.export_action):
            self.steps_menu.addAction(action)
        self.steps_menu.addSeparator()
        self.steps_menu.addAction(self.auto_action)
        primary_box = QWidget()
        primary = QHBoxLayout(primary_box)
        primary.setContentsMargins(0, 0, 0, 0)
        primary.setSpacing(0)
        self._primary = "open"
        self.primary_btn = QPushButton("Video aç…")
        self.primary_btn.setObjectName("Primary")
        self.primary_btn.setProperty("split", True)
        self.primary_btn.clicked.connect(self._run_primary)
        self.primary_menu_btn = QToolButton()
        self.primary_menu_btn.setObjectName("PrimaryMenu")
        self.primary_menu_btn.setToolTip("Diğer adımlar")
        self.primary_menu_btn.setAccessibleName("Diğer adımlar")
        self.primary_menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.primary_menu_btn.setMenu(self.steps_menu)
        self.primary_menu_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        icons.set_icon(self.primary_menu_btn, "chevron", role="primary", size=14)
        primary.addWidget(self.primary_btn)
        primary.addWidget(self.primary_menu_btn)
        header.addWidget(primary_box, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(header)

        # Gövde: (video | altyazı listesi) / zaman çizelgesi
        body = QSplitter(Qt.Orientation.Vertical)
        body.setChildrenCollapsible(False)
        top = QSplitter(Qt.Orientation.Horizontal)
        top.setChildrenCollapsible(False)
        video_card = QFrame()
        video_card.setObjectName("VideoCard")
        video_layout = QVBoxLayout(video_card)
        video_layout.setContentsMargins(14, 14, 14, 10)
        self.player = Player()
        self.player.failed.connect(lambda why: self._log(f"Önizleme açılamadı: {self.media_path}: {why}"))
        self.player.locate_requested.connect(self.locate_media)
        video_layout.addWidget(self.player)

        list_card = QFrame()
        list_card.setObjectName("Card")
        list_card.setMinimumWidth(306)  # seçili satırın düğmeleri okunabilsin; pencere yarım ekrana (960) sığsın
        list_layout = QVBoxLayout(list_card)
        list_layout.setContentsMargins(10, 12, 10, 6)
        list_layout.setSpacing(8)
        search_row = QHBoxLayout()
        search_row.setContentsMargins(4, 0, 4, 0)
        self.list_search = QLineEdit()
        self.list_search.setPlaceholderText("Altyazılarda ara")
        self.list_search.setClearButtonEnabled(True)
        self.list_search.setToolTip("Yazdığınızı içeren satırları gösterir. Bul ve değiştir için Ctrl+F / Ctrl+H.")
        self.list_search.textChanged.connect(lambda _t: self._apply_list_filter())
        search_row.addWidget(self.list_search, 1)
        self.view_lang_combo = QComboBox()
        self.view_lang_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.view_lang_combo.setToolTip("Listede ve zaman çizelgesinde gösterilen çeviri")
        self.view_lang_combo.currentIndexChanged.connect(self._on_view_lang_changed)
        search_row.addWidget(self.view_lang_combo)
        list_layout.addLayout(search_row)
        chips = QHBoxLayout()
        chips.setContentsMargins(4, 0, 4, 0)
        chips.setSpacing(6)
        self.filter_group = QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons: dict[str, QPushButton] = {}
        for key, label, tip in (("all", "Tümü", "Bütün satırlar"),
                                ("check", "Kontrol", "Kontrol bekleyen satırlar (F8 ile sırayla gezilir)"),
                                ("untranslated", "Çevrilmemiş", "Seçili dilde çevirisi boş olan satırlar")):
            btn = QPushButton(label)
            btn.setObjectName("Chip")
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False: self._apply_list_filter())
            self.filter_group.addButton(btn)
            self.filter_buttons[key] = btn
            chips.addWidget(btn)
        self.filter_buttons["all"].setChecked(True)
        chips.addStretch(1)
        list_layout.addLayout(chips)

        self.cue_model = CueTableModel(self)
        self.cue_model.edited.connect(self._on_edited)
        self.cue_model.restored.connect(self._on_restored)
        self.cue_model.blocked.connect(self._on_edit_blocked)
        stack = self.cue_model.undo_stack
        stack.cleanChanged.connect(self._on_clean_changed)
        for signal in (stack.canUndoChanged, stack.canRedoChanged, stack.undoTextChanged, stack.redoTextChanged):
            signal.connect(self._update_undo_actions)
        self.table = CueListView(self.cue_model)
        self.table.seek_requested.connect(self.player.seek)
        self.player.position_changed.connect(self._on_player_position)
        self.find_bar = FindBar(self.table)
        self.find_bar.seek_requested.connect(self.player.seek)
        list_layout.addWidget(self.find_bar)
        list_layout.addWidget(self.table, 1)
        self.line_panel = LinePanel()
        self.line_panel.retranslate_requested.connect(lambda row: self._step_line(row, retranslate=True))
        self.line_panel.alternatives_requested.connect(lambda row: self._step_line(row, retranslate=False))
        self.line_panel.split_requested.connect(lambda _row: self.split_row())
        self.line_panel.option_chosen.connect(self._apply_line_option)
        self.line_panel.speaker_changed.connect(self._on_speaker_changed)
        self._line_request: dict | None = None
        self.table.set_detail(self.line_panel)  # seçili satırın altında açılır
        # Clipchamp düzeni: solda altyazı listesi, ortada önizleme, sağda araç şeridi
        top.addWidget(list_card)
        top.addWidget(video_card)
        top.setStretchFactor(0, 2)
        top.setStretchFactor(1, 3)
        top.setSizes([480, 820])
        upper = QWidget()
        upper_row = QHBoxLayout(upper)
        upper_row.setContentsMargins(0, 0, 0, 0)
        upper_row.setSpacing(12)
        upper_row.addWidget(top, 1)
        upper_row.addWidget(self._build_prop_rail())
        body.addWidget(upper)

        timeline_card = QFrame()
        timeline_card.setObjectName("Card")
        timeline_layout = QVBoxLayout(timeline_card)
        timeline_layout.setContentsMargins(10, 8, 10, 6)
        self.timeline_panel = TimelinePanel()
        self.timeline = self.timeline_panel.timeline
        timeline_layout.addWidget(self.timeline_panel)
        body.addWidget(timeline_card)
        body.setStretchFactor(0, 1)
        body.setStretchFactor(1, 0)
        body.setSizes([640, 200])
        self._peaks_loader: PeaksLoader | None = None
        self.timeline.seek_requested.connect(self.player.seek)
        self.timeline.cue_selected.connect(self._on_timeline_cue)
        self.timeline.timing_changed.connect(self._on_timeline_timing)
        self.timeline.retranscribe_requested.connect(self.retranscribe_range)
        self.timeline.split_requested.connect(self.split_at)
        self.timeline.insert_requested.connect(self.insert_row)
        self.player.player.durationChanged.connect(lambda ms: self.timeline.set_duration(ms / 1000))
        self.table.selectionModel().currentRowChanged.connect(self._on_current_row)
        root.addWidget(body, 1)

        # Görünmeyen yardımcılar: indirilecek link (ana ekrandan ya da bırakılan link) ve günlük penceresi
        self.url_edit = QLineEdit(central)
        self.url_edit.hide()
        self.url_edit.textChanged.connect(lambda _t: self._update_actions())
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        self.log_dialog = QDialog(self)
        self.log_dialog.setWindowTitle("Günlük")
        self.log_dialog.resize(780, 480)
        log_layout = QVBoxLayout(self.log_dialog)
        log_layout.addWidget(self.log_view)

        # İş ayarları: sağdan açılan sayfa (tanıma, çeviri, çıktılar)
        self.side_panel = self._build_panel()
        self.settings_sheet = Sheet(central, "İş ayarları", "Transkript, çeviri ve dışa aktarma bu seçimlerle çalışır.")
        self.settings_sheet.set_content(self.side_panel)
        self.settings_sheet.closed.connect(self._on_job_settings_closed)

        self.home = HomePage()
        self.home.open_file_requested.connect(self.open_media_dialog)
        self.home.open_project_requested.connect(self.open_project_dialog)
        self.home.mime_dropped.connect(lambda mime: self._handle_mime(mime, from_home=True))
        self.home.url_submitted.connect(lambda url: self.home.set_pending("url", url))
        self.home.start_requested.connect(lambda: self._start_pending(run_all=True))
        self.home.open_in_editor_requested.connect(lambda: self._start_pending(run_all=False))
        self.home.project_chosen.connect(lambda p: self.load_project(Path(p)))
        self.home.profile_chosen.connect(self.apply_profile)
        self.home.current_settings = self._synced_settings
        self.home.langs_chosen.connect(self._on_home_langs)
        self.home.output_chosen.connect(self._on_home_output)
        self.home.bilingual_chosen.connect(self._on_home_bilingual)
        self.home.advanced_toggled.connect(self._on_home_advanced)
        self.home.set_advanced_widget(self.side_panel)  # ana ekranda "Gelişmiş ayarlar"ın içinde durur
        # Gelişmiş ayarlarda yapılan değişiklikler kartlara yansısın (olaylar birleştirilir)
        self._home_follow = QTimer(self)
        self._home_follow.setSingleShot(True)
        self._home_follow.setInterval(0)
        self._home_follow.timeout.connect(self._follow_panel_on_home)
        for box in list(self.out_checks.values()) + [self.bilingual_check]:
            box.toggled.connect(self._home_follow.start)
        self.lang_list.itemChanged.connect(self._home_follow.start)
        self.engine_combo.currentIndexChanged.connect(self._home_follow.start)
        self.home.editor_requested.connect(self.show_editor)
        self.editor = central
        self.jobs = JobQueue()
        self._queue_job: Job | None = None
        self._warned_clashes: list[list[str]] = []  # son uyarılan aynı adlı videolar
        self._queue_ran = 0  # bu çalıştırmada biten iş sayısı (bitiş bildirimi için)
        self._queue_started = 0.0  # süren kuyruk işinin başlangıcı (yarım dosyaları tanımak için)
        self.queue_page = QueuePage(self.jobs)
        self.queue_page.add_files_requested.connect(self._queue_add_files)
        self.queue_page.add_folder_requested.connect(self._queue_add_folder)
        self.queue_page.sources_added.connect(self.add_to_queue)
        self.queue_page.run_toggled.connect(self.set_queue_running)
        self.queue_page.cancel_current_requested.connect(self._queue_cancel_current)
        self.queue_page.project_open_requested.connect(lambda p: self.load_project(Path(p)))
        self.queue_page.back_requested.connect(self.show_home)
        self.home.queue_requested.connect(self.show_queue)
        self.stack = QStackedWidget()
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.editor)
        self.stack.addWidget(self.queue_page)
        self.stack.currentChanged.connect(self._on_page_changed)

        # Sol şerit + sayfalar
        self.rail = NavRail()
        self.rail.page_requested.connect(self._go_page)
        self.rail.glossary_requested.connect(self.open_glossary)
        self.rail.settings_requested.connect(self.open_settings)
        shell = QWidget(self)
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        shell_layout.addWidget(self.rail)
        shell_layout.addWidget(self.stack, 1)
        self.setCentralWidget(shell)
        self._on_page_changed(self.stack.currentIndex())  # açılışta sinyal gelmez
        self.statusBar()
        QShortcut(QKeySequence("Ctrl+Space"), self, activated=self.player.toggle)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self.player.loop_btn.click)

    def _build_prop_rail(self) -> QFrame:
        """Sağdaki araç şeridi (Clipchamp'in özellik şeridi gibi): simge ve altında kısa ad."""
        rail = QFrame()
        rail.setObjectName("PropRail")
        rail.setFixedWidth(78)
        layout = QVBoxLayout(rail)
        layout.setContentsMargins(6, 10, 6, 10)
        layout.setSpacing(6)

        def tool(text: str, icon: str, tip: str, slot) -> QToolButton:
            button = QToolButton()
            button.setObjectName("PropButton")
            button.setText(text)
            button.setToolTip(tip)
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setFixedSize(64, 62)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            icons.set_icon(button, icon, size=20)
            button.clicked.connect(slot)
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignHCenter)
            return button

        self.job_settings_btn = tool("Ayarlar", "sliders", "İş ayarları: tanıma, çeviri ve çıktılar",
                                     self.open_job_settings)
        self.style_btn = tool("Stil", "palette", "Yakılmış altyazının görünüşünü önizle (Ctrl+P)",
                              self.open_burn_preview)
        self.find_btn = tool("Bul", "search", "Bul ve değiştir (Ctrl+F / Ctrl+H)", lambda: self.open_find(False))
        layout.addStretch(1)
        self.log_btn = tool("Günlük", "log", "İşlerin ayrıntılı günlüğü (Ctrl+L)", self.show_log)
        return rail

    def _fill_timeline_tools(self) -> None:
        """Zaman çizelgesinin üst araç çubuğu: geri al, yinele, böl, birleştir, sil."""
        for action, icon in ((self.undo_action, "undo"), (self.redo_action, "redo"), (None, ""),
                             (self.insert_action, "addline"), (self.split_action, "scissors"), (self.merge_action, "merge"),
                             (self.delete_action, "trash")):
            if action is None:
                self.timeline_panel.add_separator()
            else:
                self.timeline_panel.add_tool(action, icon)

    def _build_panel(self) -> QTabWidget:
        """İş ayarları: Tanıma, Çeviri ve Çıktılar sekmeleri; her sekmede uygulamanın kart dilinde ayar grupları.

        Ana ekranda "Gelişmiş ayarlar"ın, düzenleyicide "İş ayarları" sayfasının içinde gösterilir.
        """
        # --- Tanıma
        self.source_combo = QComboBox()
        self.source_combo.addItem("Otomatik algıla", "auto")
        for lang in languages.source_languages():
            self.source_combo.addItem(lang.name, lang.whisper)
        self.source_combo.currentIndexChanged.connect(
            lambda *_: hasattr(self, "engine_note") and self._update_engine_note())
        self.whisper_combo = QComboBox()
        for value, label in WHISPER_CHOICES:
            self.whisper_combo.addItem(label, value)
        # Dile özel modeller: video o dildeyse ana modelin yerine kendiliğinden kullanılır
        self.lang_model_checks: dict[str, SwitchRow] = {}
        for info in whisper_models.LANGUAGE_MODELS:
            switch = SwitchRow(info.title, info.subtitle)
            switch.setToolTip(info.tooltip)
            self.lang_model_checks[info.language] = switch
        self.hotwords_edit = QLineEdit()
        self.hotwords_edit.setPlaceholderText("ör. Atatürk, Kubernetes, Ayşegül")
        self.hotwords_edit.setToolTip("Doğru yazılmasını istediğiniz özel isim ve terimler")
        self.diarize_check = SwitchRow("Konuşmacıları ayır", "Konuşan değişince yeni satır başlar")
        self.diarize_check.setToolTip(
            "Kimin konuştuğunu bulur; konuşmacı değişince yeni satır başlar ve altyazıda tire ya da ad\n"
            "gösterilebilir. İşlemcide çalışır (1 saatlik videoda ~5–6 dk); ilk kullanımda ~36 MB\n"
            "model indirilir.")
        self.num_speakers_spin = QSpinBox()
        self.num_speakers_spin.setRange(0, 20)
        self.num_speakers_spin.setSpecialValueText("Otomatik")
        self.num_speakers_spin.setSuffix(" kişi")
        self.num_speakers_spin.setToolTip("Konuşmacı sayısını biliyorsanız girin; sonuç daha isabetli olur.")
        self.diarize_check.toggled.connect(self.num_speakers_spin.setEnabled)

        speech = SettingsGroup("Konuşma tanıma", "wave")
        speech.add_row("Videonun dili", self.source_combo, "Bilmiyorsanız otomatik algılansın")
        speech.add_row("Model", self.whisper_combo, "Büyük model daha doğru, daha yavaş")
        speech.add_row("Özel terimler", self.hotwords_edit, "Virgülle ayırın", stretch_control=True)
        special = SettingsGroup("Dile özel modeller", "globe")
        special.add_widget(self._note_label("Video bu dillerdeyse ana modelin yerine kullanılır; "
                                            "diğer dillerde ana model çalışır."), (10, 0, 10, 4))
        for switch in self.lang_model_checks.values():
            special.add_widget(switch)
        speakers = SettingsGroup("Konuşmacılar", "chat")
        speakers.add_widget(self.diarize_check)
        speakers.add_row("Konuşmacı sayısı", self.num_speakers_spin, "Biliyorsanız sonuç daha isabetli olur")
        tx = self._panel_page(speech, special, speakers)

        # --- Çeviri
        self.engine_combo = QComboBox()
        self.engine_combo.addItem("Çevrimdışı (NLLB, ücretsiz)", "nllb")
        self.engine_combo.addItem("DeepL (internet, API anahtarı)", "deepl")
        self.engine_combo.addItem("Yerel dil modeli (çevrimdışı, GPU)", "llm")
        self.engine_combo.currentIndexChanged.connect(self._on_engine_changed)
        self.engine_note = QLabel("")
        self.engine_note.setWordWrap(True)
        self.engine_note.setProperty("muted", True)
        self.engine_note.setProperty("small", True)
        self.lang_search = QLineEdit()
        self.lang_search.setPlaceholderText("Hedef dil ara…")
        self.lang_search.setClearButtonEnabled(True)
        self.lang_search.textChanged.connect(self._filter_langs)
        self.lang_list = QListWidget()
        self.lang_list.setObjectName("LangList")
        self.lang_list.setMinimumHeight(240)
        self.lang_list.itemChanged.connect(self._on_lang_item_changed)
        self.selected_label = QLabel("")
        self.selected_label.setWordWrap(True)

        engine = SettingsGroup("Çeviri motoru", "translate")
        engine.add_row("Motor", self.engine_combo, "Kalite, hız ve gizlilik farklıdır")
        engine.add_widget(self.engine_note, (10, 0, 10, 4))
        targets = SettingsGroup("Hedef diller", "globe")
        target_box = QWidget()
        target_layout = QVBoxLayout(target_box)
        target_layout.setContentsMargins(0, 0, 0, 0)
        target_layout.setSpacing(8)
        target_layout.addWidget(self.lang_search)
        target_layout.addWidget(self.lang_list)
        target_layout.addWidget(self.selected_label)
        targets.add_widget(target_box, (10, 4, 10, 6))
        tl = self._panel_page(engine, targets)

        # --- Çıktılar
        self.out_checks: dict[str, SwitchRow] = {}
        files = SettingsGroup("Altyazı dosyaları", "file")
        video = SettingsGroup("Videoya ekle", "film")
        for key, label, sub, tip, group in (
            ("srt", "Altyazı dosyası", ".srt · her oynatıcıda açılır",
             "Videonun yanına video.tr.srt olarak yazılır", files),
            ("vtt", "Web altyazısı", ".vtt · tarayıcı oynatıcıları için", "Tarayıcı oynatıcıları için", files),
            ("ass", "Stilli altyazı", ".ass · yakma stiliyle ayrı dosya",
             "Yakma stiliyle (font, boyut, konum, renk, kelime vurgusu) ayrı dosya; "
             "mpv ve VLC gibi oynatıcılar videoyu yeniden kodlamadan böyle gösterir", files),
            ("soft", "Videoya gömülü", "Açılıp kapatılabilir · yeniden kodlamaz",
             "Yeniden kodlamadan altyazı izi eklenir (MP4/MKV)", video),
            ("hard", "Videoya yakılmış", "Her zaman görünür · yeniden kodlar",
             "Yazı görüntüye işlenir; video yeniden kodlanır", video),
        ):
            box = SwitchRow(label, sub)
            box.setToolTip(tip)
            box.toggled.connect(self._on_outputs_changed)
            self.out_checks[key] = box
            group.add_widget(box)
        self.bilingual_check = SwitchRow("Çift dilli", "Üstte orijinal, altta çeviri")
        self.bilingual_check.setToolTip(
            "Hedef dillerin altyazısı orijinal metinle birlikte yazılır: .srt/.vtt'de orijinal italik, "
            ".ass'te ve yakılmış videoda daha küçük ve açık mavi. Dosya adları video.tr+en.srt gibi olur.\n"
            "Dil öğrenenler için kullanışlıdır; satır başına yazı iki katına çıktığı için okuma zorlaşır.")
        self.bilingual_check.toggled.connect(self._on_outputs_changed)
        self.speaker_style_combo = QComboBox()
        for value, label in SPEAKER_STYLES.items():
            self.speaker_style_combo.addItem(label, value)
        self.speaker_style_combo.setToolTip("Konuşmacı ayrımı yapılmış projelerde, konuşan değiştiğinde\n"
                                            "altyazının başına ne konacağı.")
        self.speaker_style_combo.currentIndexChanged.connect(lambda _i: self._on_speaker_style_changed())
        text_group = SettingsGroup("Metin", "chat")
        text_group.add_widget(self.bilingual_check)
        text_group.add_row("Konuşmacı işareti", self.speaker_style_combo, "Konuşan değişince satır başına")

        self.burn_pos = QComboBox()
        self.burn_pos.addItem("Alt", "bottom")
        self.burn_pos.addItem("Alt, yükseltilmiş (dikey video)", "raised")
        self.burn_pos.addItem("Üst", "top")
        self.burn_color = QComboBox()
        self.burn_color.addItem("Beyaz", "white")
        self.burn_color.addItem("Sarı", "yellow")
        self.burn_scale = QDoubleSpinBox()
        self.burn_scale.setRange(0.5, 2.0)
        self.burn_scale.setSingleStep(0.1)
        self.burn_scale.setDecimals(1)
        self.burn_scale.setSuffix(" ×")
        self.burn_bg = SwitchRow("Koyu kutu", "Yazının arkasına yarı saydam zemin")
        self.burn_highlight = SwitchRow("Konuşulan kelimeyi vurgula", "Shorts ve Reels'teki gibi")
        self.burn_highlight.setToolTip(
            "O an söylenen kelime başka renkte görünür (Shorts ve Reels'teki gibi). Orijinal dilde kelime "
            "zamanları kullanılır; çeviride kelime zamanı olmadığı için vurgu, satırın konuşma süresine "
            "kelime uzunluklarına göre yayılır ve yaklaşıktır.")
        self.hard_langs_edit = QLineEdit()
        self.hard_langs_edit.setPlaceholderText("ör. tr,en")
        self.burn_preview_btn = QPushButton("Önizle…")
        icons.set_icon(self.burn_preview_btn, "eye")
        self.burn_preview_btn.setToolTip("Yakılmış altyazının videoda nasıl görüneceğini, dışa aktarmayla aynı "
                                         "yöntemle üretilen bir karede gösterir (Ctrl+P)")
        self.burn_preview_btn.clicked.connect(self.open_burn_preview)
        self.burn_box = SettingsGroup("Yakma ve .ass stili", "palette")
        self.burn_box.add_row("Konum", self.burn_pos)
        self.burn_box.add_row("Renk", self.burn_color)
        self.burn_box.add_row("Boyut", self.burn_scale)
        self.burn_box.add_widget(self.burn_bg)
        self.burn_box.add_widget(self.burn_highlight)
        self.burn_box.add_row("Yakılacak diller", self.hard_langs_edit, "Boşsa ilk hedef dil")
        self.burn_box.add_row("Görünüşü dene", self.burn_preview_btn, "Videodan bir karede gösterir")

        self.out_dir_edit = QLineEdit()
        self.out_dir_edit.setPlaceholderText("Videonun klasörü")
        dir_btn = QPushButton("Seç…")
        icons.set_icon(dir_btn, "folder")
        dir_btn.clicked.connect(self._choose_out_dir)
        dir_box = QWidget()
        dir_row = QHBoxLayout(dir_box)
        dir_row.setContentsMargins(0, 0, 0, 0)
        dir_row.addWidget(self.out_dir_edit, 1)
        dir_row.addWidget(dir_btn)
        place = SettingsGroup("Kayıt yeri", "folder")
        place.add_row("Klasör", dir_box, "Boşsa videonun yanına yazılır", stretch_control=True)
        out = self._panel_page(files, video, text_group, self.burn_box, place)

        tabs = QTabWidget()
        tabs.setObjectName("SheetTabs")
        tabs.setDocumentMode(True)
        tabs.tabBar().setDrawBase(False)  # sekmelerin üstüne çizgi çekmesin
        for page, name in ((tx, "Tanıma"), (tl, "Çeviri"), (out, "Çıktılar")):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.Shape.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            scroll.setWidget(page)
            tabs.addTab(scroll, name)

        # Uzun seçenekli açılır kutular sayfayı genişletmesin.
        for combo in tabs.findChildren(QComboBox):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            combo.setMinimumContentsLength(8)
        return tabs

    @staticmethod
    def _note_label(text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setProperty("muted", True)
        label.setProperty("small", True)
        return label

    @staticmethod
    def _panel_page(*groups: QWidget) -> QWidget:
        page = QWidget()
        page.setObjectName("PanelBody")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 16, 6, 8)
        layout.setSpacing(12)
        for group in groups:
            layout.addWidget(group)
        layout.addStretch(1)
        return page

    def _build_menus(self) -> None:
        bar = self.menuBar()
        file_menu = bar.addMenu("&Dosya")
        self._add_action(file_menu, "Ana ekran", self.show_home, "Ctrl+Shift+H")
        self._add_action(file_menu, "Düzenleyici", self.show_editor, "Ctrl+Shift+E")
        self._add_action(file_menu, "İş kuyruğu", self.show_queue, "Ctrl+Shift+K")
        file_menu.addSeparator()
        self.open_media_action = self._add_action(file_menu, "Video aç…", self.open_media_dialog, "Ctrl+O")
        self.open_project_action = self._add_action(file_menu, "Proje aç…", self.open_project_dialog, "Ctrl+Shift+O")
        self.save_action = self._add_action(file_menu, "Projeyi kaydet", self.save_project, "Ctrl+S")
        self.import_subs_action = self._add_action(file_menu, "Altyazı dosyasını içe aktar…",
                                                   self.import_subtitles_dialog, "Ctrl+I")
        self.import_subs_action.setToolTip("Hazır bir .srt, .vtt ya da .ass dosyasını transkript yerine kullanır; "
                                           "ardından çevirip dışa aktarabilir ya da yakabilirsiniz")
        self.locate_action = self._add_action(file_menu, "Videonun yerini göster…", self.locate_media)
        self.locate_action.setToolTip("Video taşındıysa ya da adı değiştiyse projeyi yeni dosyaya bağlar")
        file_menu.addSeparator()
        self._add_action(file_menu, "Çıktı klasörünü aç", self.open_output_dir)
        file_menu.addSeparator()
        self._add_action(file_menu, "Çıkış", self.close, "Ctrl+Q")

        edit_menu = bar.addMenu("Dü&zen")
        self.undo_action = self._add_action(edit_menu, "Geri al", self.undo, "Ctrl+Z")
        self.redo_action = self._add_action(edit_menu, "Yinele", self.redo, "Ctrl+Y")
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self._update_undo_actions()
        edit_menu.addSeparator()
        self._add_action(edit_menu, "Bul…", lambda: self.open_find(False), "Ctrl+F")
        self.replace_action = self._add_action(edit_menu, "Bul ve değiştir…", lambda: self.open_find(True), "Ctrl+H")
        self._add_action(edit_menu, "Sonrakini bul", lambda: self.find_step(True), "F3")
        self._add_action(edit_menu, "Öncekini bul", lambda: self.find_step(False), "Shift+F3")
        edit_menu.addSeparator()
        self.delete_action = self._add_action(edit_menu, "Seçili satırları sil", self.delete_rows, "Ctrl+Delete")
        self.merge_action = self._add_action(edit_menu, "Sonraki satırla birleştir", self.merge_rows, "Ctrl+M")
        self.split_action = self._add_action(edit_menu, "Satırı böl", self.split_row, "Ctrl+B")
        self.split_action.setToolTip("Oynatma noktası satırın içindeyse oradan, değilse ortasından böler")
        self.insert_action = self._add_action(edit_menu, "Buraya satır ekle", lambda: self.insert_row(), "Ctrl+N")
        self.insert_action.setToolTip("Oynatma noktasına boş bir altyazı satırı ekler ve yazmaya açar")
        self.shift_action = self._add_action(edit_menu, "Altyazıları kaydır…", self.shift_subtitles, "Ctrl+T")
        self.shift_action.setToolTip("Bütün altyazıları ya da seçili satırdan sonrasını ± saniye kaydırır")
        self.shorten_action = self._add_action(edit_menu, "Uzun çevirileri kısalt…", self.shorten_translations)
        self.shorten_action.setToolTip("Okuma hızını ya da satır sınırını aşan çevirileri yerel dil modeliyle "
                                       "kısaltır; birden çok satır seçiliyse yalnızca onları. Uygulamadan önce "
                                       "önizleme gösterilir.")
        self.shots_action = self._add_action(edit_menu, "Sahne geçişlerine hizala", self.snap_shots)
        self.shots_action.setToolTip("Geçişin birkaç kare önünde ya da ardında başlayan ve biten satırları "
                                     "geçişe hizalar (gerekirse geçişleri önce arar)")
        edit_menu.addSeparator()
        self.next_problem_action = self._add_action(
            edit_menu, "Sonraki kontrol edilecek satır", lambda: self.goto_problem(True), "F8")
        self.prev_problem_action = self._add_action(
            edit_menu, "Önceki kontrol edilecek satır", lambda: self.goto_problem(False), "Shift+F8")
        self.next_suspect_action = self._add_action(
            edit_menu, "Sonraki olası atlanmış konuşma", lambda: self.goto_suspect(True), "Ctrl+F8")
        self.prev_suspect_action = self._add_action(
            edit_menu, "Önceki olası atlanmış konuşma", lambda: self.goto_suspect(False), "Ctrl+Shift+F8")
        self.classify_action = self._add_action(edit_menu, "Olası atlanmış konuşmaları sınıflandır",
                                                self.classify_suspects)
        self.classify_action.setToolTip("İşaretli bölgeleri ses sınıflandırıcıyla puanlar; müzik, efekt ve "
                                        "kahkaha sayılanlar soluk görünür ve Ctrl+F8 onları atlar")
        edit_menu.addSeparator()
        self.glossary_action = self._add_action(edit_menu, "Proje sözlüğü…", self.open_glossary)
        self._add_action(edit_menu, "Ortak sözlük…", self.open_shared_glossary)
        edit_menu.addSeparator()
        self.diarize_action = self._add_action(edit_menu, "Konuşmacıları ayır", self.label_speakers)
        self.diarize_action.setToolTip("Satırları bölmeden, her satıra konuşanı atar")
        self.speaker_names_action = self._add_action(edit_menu, "Konuşmacı adları…", self.open_speaker_names)

        tools = bar.addMenu("&Araçlar")
        self.burn_preview_action = self._add_action(tools, "Yakma önizlemesi…", self.open_burn_preview, "Ctrl+P")
        tools.addSeparator()
        self._add_action(tools, "Ayarlar…", self.open_settings, "Ctrl+,")
        self._add_action(tools, "Sistem kontrolü…", self.open_doctor)
        self._add_action(tools, "Yerel dil modelini hazırla…", self.open_llm_prepare)
        self._add_action(tools, "NLLB çeviri modelini hazırla…", self.open_nllb_prepare)
        self._add_action(tools, "GPU desteğini kur…", self.open_gpu_prepare)
        self._add_action(tools, "yt-dlp'yi güncelle…", self.open_ytdlp_update)
        tools.addSeparator()
        self._add_action(tools, "Günlük klasörünü aç", lambda: self._open_path(config.log_dir()))

        view_menu = bar.addMenu("&Görünüm")
        theme_menu = view_menu.addMenu("Tema")
        group = QActionGroup(self)
        group.setExclusive(True)
        self.theme_actions: dict[str, QAction] = {}
        for key, label in THEMES.items():
            action = QAction(label, self, checkable=True)
            action.setChecked(key == self.settings.theme)
            action.triggered.connect(lambda _checked=False, k=key: self.set_theme(k))
            group.addAction(action)
            theme_menu.addAction(action)
            self.theme_actions[key] = action

        view_menu.addSeparator()
        self.log_action = self._add_action(view_menu, "Günlük", self.show_log, "Ctrl+L")
        self.log_action.setToolTip("Çalışan işlerin ayrıntılı çıktısı")

        help_menu = bar.addMenu("&Yardım")
        self._add_action(help_menu, "Kurulum sihirbazı…", self.open_setup_wizard)
        self._add_action(help_menu, "Hakkında", self.show_about)

        # Menü çubuğu yerine başlıktaki ⋯ düğmesi: sık kullanılanlar üstte, sonra bütün menüler.
        self.more_menu = QMenu(self)
        self.more_menu.setToolTipsVisible(True)
        for action in (self.open_media_action, self.open_project_action, self.save_action):
            self.more_menu.addAction(action)
        self.more_menu.addSeparator()
        self.more_menu.addAction(self.replace_action)
        self.more_menu.addAction(self.glossary_action)
        self.more_menu.addAction(self.log_action)
        self.more_menu.addSeparator()
        menus = (file_menu, edit_menu, tools, view_menu, help_menu)
        for menu in menus:
            self.more_menu.addMenu(menu)
        self.more_btn.setMenu(self.more_menu)
        bar.setVisible(False)
        for menu in menus:  # menü çubuğu gizliyken kısayollar pencereye eklenen eylemlerle çalışır
            self._add_window_actions(menu)

    def _add_window_actions(self, menu: QMenu) -> None:
        for action in menu.actions():
            if action.menu() is not None:
                self._add_window_actions(action.menu())
            elif not action.isSeparator() and not action.shortcut().isEmpty():
                self.addAction(action)

    def _add_action(self, menu, text: str, slot, shortcut: str | None = None) -> QAction:
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)
        menu.addAction(action)
        return action

    # ------------------------------------------------------------------ Ayarlar <-> panel

    def _load_settings_into_panel(self) -> None:
        s = self.settings
        self._set_combo(self.source_combo, s.source_lang)
        self._set_combo(self.whisper_combo, s.whisper_model)
        if self.whisper_combo.findData(s.whisper_model) < 0:
            self.whisper_combo.addItem(s.whisper_model, s.whisper_model)
            self._set_combo(self.whisper_combo, s.whisper_model)
        chosen = s.language_models or {}
        for lang, switch in self.lang_model_checks.items():
            switch.setChecked(bool(chosen.get(lang)))
        self.hotwords_edit.setText(s.hotwords)
        self.diarize_check.setChecked(s.diarize)
        self.num_speakers_spin.setValue(s.num_speakers)
        self.num_speakers_spin.setEnabled(s.diarize)
        self.speaker_style_combo.blockSignals(True)
        self._set_combo(self.speaker_style_combo, s.speaker_style)
        self.speaker_style_combo.blockSignals(False)
        self.player.speaker_style = s.speaker_style
        self.engine_combo.blockSignals(True)
        self._set_combo(self.engine_combo, s.engine)
        self.engine_combo.blockSignals(False)
        self._fill_lang_list(s.target_langs)
        for key, box in self.out_checks.items():
            box.blockSignals(True)
            box.setChecked(key in s.outputs)
            box.blockSignals(False)
        self._set_combo(self.burn_pos, s.burn_position)
        self._set_combo(self.burn_color, s.burn_color)
        self.burn_scale.setValue(s.burn_font_scale)
        self.burn_bg.setChecked(s.burn_box)
        self.burn_highlight.setChecked(s.burn_highlight)
        self.bilingual_check.setChecked(s.bilingual)
        self.hard_langs_edit.setText(",".join(s.hard_langs))
        self.out_dir_edit.setText(str(s.resolved_output_dir()))
        self._on_outputs_changed()
        self._update_engine_note()
        self._apply_rules()

    @staticmethod
    def _set_combo(combo: QComboBox, value) -> None:
        idx = combo.findData(value)
        if idx >= 0:
            combo.setCurrentIndex(idx)

    def _sync_settings(self) -> None:
        """Paneldeki seçimleri ayarlara yazar ve kaydeder (işçi süreci bu dosyayı okur)."""
        s = self.settings
        s.source_lang = self.source_combo.currentData()
        s.whisper_model = self.whisper_combo.currentData()
        models = dict(s.language_models or {})
        for info in whisper_models.LANGUAGE_MODELS:
            if self.lang_model_checks[info.language].isChecked():
                models[info.language] = models.get(info.language) or info.model
            else:
                models.pop(info.language, None)
        s.language_models = models
        s.hotwords = self.hotwords_edit.text().strip()
        s.diarize = self.diarize_check.isChecked()
        s.num_speakers = self.num_speakers_spin.value()
        s.speaker_style = self.speaker_style_combo.currentData()
        s.engine = self.engine_combo.currentData()
        s.target_langs = self.checked_langs()
        s.outputs = [k for k, box in self.out_checks.items() if box.isChecked()]
        s.burn_position = self.burn_pos.currentData()
        s.burn_color = self.burn_color.currentData()
        s.burn_font_scale = round(self.burn_scale.value(), 2)
        s.burn_box = self.burn_bg.isChecked()
        s.burn_highlight = self.burn_highlight.isChecked()
        s.bilingual = self.bilingual_check.isChecked()
        hard = []
        for code in self.hard_langs_edit.text().replace(";", ",").split(","):
            lang = languages.get(code.strip())
            if lang:
                hard.append(lang.code)
        s.hard_langs = hard
        s.output_dir = self.out_dir_edit.text().strip()
        try:
            config.save_settings(s)
        except OSError as exc:
            self._log(f"Ayarlar kaydedilemedi: {exc}")

    def _apply_rules(self) -> None:
        rules = SegmentRules.from_settings(self.settings)
        self.cue_model.set_rules(rules)
        self.player.wrap = (self.settings.max_line_chars, self.settings.max_lines)
        self._update_table_info()

    # --- Hedef dil listesi ---

    def _fill_lang_list(self, checked: list[str]) -> None:
        engine = self.engine_combo.currentData()
        wanted = set(checked)
        self.lang_list.blockSignals(True)
        self.lang_list.clear()
        langs = languages.target_languages(engine)
        # Seçili diller başta, sonra alfabetik.
        langs = sorted(langs, key=lambda lang: (lang.code not in wanted, lang.name))
        for lang in langs:
            item = QListWidgetItem(lang.name)
            item.setData(Qt.ItemDataRole.UserRole, lang.code)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if lang.code in wanted else Qt.CheckState.Unchecked)
            self.lang_list.addItem(item)
        self.lang_list.blockSignals(False)
        missing = [c for c in checked if c not in {lang.code for lang in langs}]
        if missing:
            names = ", ".join(languages.name_of(c) for c in missing)
            self._log(f"Bu motor şu dilleri desteklemiyor, seçimden çıkarıldı: {names}")
        self._filter_langs(self.lang_search.text())
        self._update_selected_label()

    def checked_langs(self) -> list[str]:
        out = []
        for i in range(self.lang_list.count()):
            item = self.lang_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(item.data(Qt.ItemDataRole.UserRole))
        # Önceki sıra korunur (ilk hedef dil = varsayılan iz / yakılan dil).
        previous = [c for c in self.settings.target_langs if c in out]
        return previous + [c for c in out if c not in previous]

    def _filter_langs(self, text: str) -> None:
        needle = text.strip().casefold()
        for i in range(self.lang_list.count()):
            item = self.lang_list.item(i)
            code = str(item.data(Qt.ItemDataRole.UserRole))
            item.setHidden(bool(needle) and needle not in item.text().casefold() and needle != code)

    def _on_lang_item_changed(self, _item) -> None:
        self.settings.target_langs = self.checked_langs()
        self._update_selected_label()
        self._update_engine_note()
        self._update_primary()

    def _update_selected_label(self) -> None:
        codes = self.checked_langs()
        if codes:
            self.selected_label.setText("Seçili: " + ", ".join(languages.name_of(c) for c in codes))
        else:
            self.selected_label.setText("Hedef dil seçilmedi: yalnızca transkript altyazısı üretilir.")

    def _on_engine_changed(self) -> None:
        self._fill_lang_list(self.checked_langs())
        self.settings.engine = self.engine_combo.currentData()
        self._update_engine_note()

    def _update_engine_note(self) -> None:
        engine = self.engine_combo.currentData()
        if engine == "nllb":
            ready = model_ready(self.settings.resolved_models_dir() / self.settings.nllb_model)
            note = ("Çevrimdışı model hazır." if ready
                    else "Çevrimdışı model hazır değil: Araçlar → 'NLLB çeviri modelini hazırla'.")
            source = self.project.language if self.project is not None else self.source_combo.currentData()
            if source == "ja":
                note += (" Japonca videolarda yerel dil modeli (Hy-MT3) belirgin şekilde daha iyi çevirir"
                         " ve sözlüğü uygular (anime ölçümünde chrF 40 → 47).")
        elif engine == "llm":
            from ..translate.llm import model_ready as llm_ready

            name = self.settings.llm_model.removesuffix(".gguf")
            note = (f"Yerel dil modeli hazır ({name}). Sözlük ve video bilgisi isteme eklenir."
                    if llm_ready(self.settings.resolved_models_dir(), self.settings.llm_model)
                    else "Yerel dil modeli hazır değil: Araçlar → 'Yerel dil modelini hazırla'.")
        else:
            note = "DeepL anahtarı kayıtlı." if config.get_deepl_key() else "DeepL anahtarı yok: Araçlar → Ayarlar."
            if self.project is not None:
                chars = self._deepl_estimate()
                if chars:
                    note += f" Bu çeviri yaklaşık {chars:,} karakter harcar.".replace(",", ".")
        self.engine_note.setText(note)
        if hasattr(self, "line_panel"):  # iş ayarları kurulurken henüz yok
            self.line_panel.set_engine_note(f"Motor: {self.engine_combo.currentText()}")

    def _deepl_estimate(self) -> int:
        if self.project is None:
            return 0
        total = 0
        for tgt in real_targets(self.project, self.settings):
            stale = self.project.stale_indices(tgt) if tgt in self.project.translations else range(len(self.project.cues))
            total += sum(len(self.project.cues[i].text) for i in stale)
        return total

    def _on_outputs_changed(self, *_args) -> None:
        self.burn_box.setVisible(self.out_checks["hard"].isChecked() or self.out_checks["ass"].isChecked())

    def _choose_out_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Çıktı klasörü",
                                                self.out_dir_edit.text() or ui_state.start_dir("video"))
        if path:
            self.out_dir_edit.setText(path)

    def _refresh_view_langs(self) -> None:
        current = self.cue_model.lang
        self.view_lang_combo.blockSignals(True)
        self.view_lang_combo.clear()
        if self.project is not None:
            for lang in self.project.translations:
                self.view_lang_combo.addItem(languages.name_of(lang), lang)
        if self.view_lang_combo.count() == 0:
            self.view_lang_combo.addItem("(henüz çeviri yok)", "")
        idx = self.view_lang_combo.findData(current)
        self.view_lang_combo.setCurrentIndex(max(0, idx))
        self.view_lang_combo.blockSignals(False)
        self.cue_model.set_language(self.view_lang_combo.currentData() or "")
        self.timeline.set_language(self.view_lang_combo.currentData() or "")

    def _on_view_lang_changed(self) -> None:
        lang = self.view_lang_combo.currentData() or ""
        self.cue_model.set_language(lang)
        self.timeline.set_language(lang)
        if lang:
            self.player.show_language(lang)
        self._apply_list_filter()
        self._update_table_info()

    def _on_edited(self) -> None:
        self.dirty = True
        self._update_title()
        self.player.refresh_subtitle()
        self.timeline.update()
        self._update_engine_note()
        self._update_table_info()

    def _on_player_position(self, seconds: float) -> None:
        self.timeline.set_position(seconds, follow=self.player.is_playing())
        if self.player.is_playing():
            self.table.follow_time(seconds)

    # ------------------------------------------------------------------ Sürükle-bırak

    def dragEnterEvent(self, event) -> None:
        mime = event.mimeData()
        if mime.hasUrls() or mime.hasText():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        self._handle_mime(event.mimeData(), from_home=self.stack.currentWidget() is self.home)

    def _handle_mime(self, mime, from_home: bool = False) -> None:
        """Bırakılan dosya, proje ya da link. Ana ekrandaki link indirmeyi de başlatır.
        Birden çok dosya ya da bir klasör bırakılınca hepsi iş kuyruğuna eklenir."""
        local = [u.toLocalFile() for u in mime.urls() if u.isLocalFile()]
        if len(local) > 1 or any(os.path.isdir(p) for p in local):
            sources = sources_from_mime(mime)
            if sources:
                self.add_to_queue(sources)
            return
        for url in mime.urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if path.endswith(PROJECT_SUFFIX):
                    self.load_project(Path(path))
                elif is_subtitle_file(path):
                    if self.media_path:
                        self.import_subtitles(Path(path))
                    else:
                        QMessageBox.information(self, "Önce video", "Altyazıyı içe aktarmak için önce ait olduğu "
                                                                   "videoyu açın, sonra altyazıyı bırakın.")
                elif os.path.isfile(path):
                    if from_home:  # ana ekranda Başlat'a kadar bekler
                        self.home.set_pending("file", path)
                    else:
                        self.set_media(path)
                return
            if url.scheme() in ("http", "https"):
                self._take_url(url.toString(), from_home)
                return
        text = mime.text().strip()
        if is_url(text):
            self._take_url(text, from_home)

    def _take_url(self, url: str, from_home: bool) -> None:
        if from_home:
            self.home.set_pending("url", url)
        else:
            self._hold_url(url)

    def _start_pending(self, run_all: bool) -> None:
        """Ana ekranda bekleyen video ya da link: Başlat tüm adımları, "Yalnızca aç" yalnızca açmayı yapar."""
        if self.home.pending is None:
            return
        kind, value = self.home.pending
        if self.worker.is_running() and (run_all or kind == "url" or self._editor_busy()):
            self._offer_queue(kind, value, run_all)
            return
        self.home.close_new()
        self._sync_settings()
        if kind == "url":
            self.home.clear_pending()
            self._start_url(value, run_all)
            return
        if not os.path.isfile(value):
            QMessageBox.warning(self, "Video bulunamadı", value)
            self.home.clear_pending()
            return
        self.home.clear_pending()
        self.set_media(value, auto_run=run_all)

    def _hold_url(self, url: str) -> None:
        """Linki indirilmeye hazır tutar; ana düğme "İndir ve transkript çıkar" olur."""
        self.url_edit.setText(url)
        self.show_editor()
        self.statusBar().showMessage("Link alındı: ana düğmeyle indirip transkript çıkarabilir ya da ok "
                                     "menüsünden 'Hepsini otomatik yap'ı seçebilirsiniz.", 8000)

    # ------------------------------------------------------------------ Ana ekran

    def show_home(self) -> None:
        self.settings_sheet.close_sheet()
        self._sync_settings()
        self.home.set_advanced_widget(self.side_panel)
        self._refresh_home()
        self._update_queue_button()
        motion.fade_to(self.stack, self.home)

    def show_editor(self) -> None:
        motion.fade_to(self.stack, self.editor)

    def _go_page(self, key: str) -> None:
        {"home": self.show_home, "editor": self.show_editor, "queue": self.show_queue}[key]()

    def _on_page_changed(self, _index: int) -> None:
        page = self.stack.currentWidget()
        key = "home" if page is self.home else "queue" if page is self.queue_page else "editor"
        self.rail.set_page(key)
        self.rail.set_editor_tools_enabled(key == "editor")

    # ------------------------------------------------------------------ Düzenleyici başlığı

    PRIMARY_STEPS = {
        "open": ("Video aç…", "folder", "Video ya da ses dosyası aç (Ctrl+O)"),
        "download": ("İndir ve transkript çıkar", "download", "Linkteki videoyu indirip konuşmayı yazıya döker"),
        "transcribe": ("Transkript çıkar", "wave", "Konuşmayı yazıya döker"),
        "translate": ("Çevir", "translate", "Seçili hedef dillere çevirir (yalnızca eksik ve eskimiş satırlar)"),
        "export": ("Dışa aktar", "export", "Seçili çıktıları yazar"),
    }

    def _primary_step(self) -> str:
        """Ana düğmenin o anki adımı: projenin durumuna göre sıradaki iş."""
        if is_url(self.url_edit.text().strip()):
            return "download"
        if self.project is None:
            return "transcribe" if self.media_path else "open"
        if any(self._needs_translation(lang) for lang in real_targets(self.project, self.settings)):
            return "translate"
        return "export"

    def _needs_translation(self, lang: str) -> bool:
        assert self.project is not None
        cues = self.project.cues
        track = self.project.translations.get(lang)
        if track is None or len(track.texts) != len(cues) or len(track.sources) != len(cues):
            return any(cue.text.strip() for cue in cues)
        return any(cue.text.strip() and (track.sources[i] != cue.text or not track.texts[i].strip())
                   for i, cue in enumerate(cues))

    def _update_primary(self) -> None:
        step = self._primary_step()
        self._primary = step
        text, icon, tip = self.PRIMARY_STEPS[step]
        self.primary_btn.setText(text)
        self.primary_btn.setToolTip(tip)
        icons.set_icon(self.primary_btn, icon, role="primary", size=16)
        busy = self.worker.is_running()
        action = {"download": self.transcribe_action, "transcribe": self.transcribe_action,
                  "translate": self.translate_action, "export": self.export_action}.get(step)
        self.primary_btn.setEnabled(not busy and (action is None or action.isEnabled()))
        self.primary_menu_btn.setEnabled(not busy)

    def _run_primary(self) -> None:
        {"open": self.open_media_dialog, "download": self.start_transcribe, "transcribe": self.start_transcribe,
         "translate": self.start_translate, "export": self.start_export}[self._primary]()

    def _on_status_pill(self) -> None:
        if self.cue_model.problem_rows():
            self.goto_problem(True)
        else:
            self.goto_suspect(True)

    def _apply_list_filter(self) -> None:
        mode = next((k for k, b in self.filter_buttons.items() if b.isChecked()), "all")
        self.table.set_filter(mode, self.list_search.text())

    def open_job_settings(self) -> None:
        self.show_editor()
        if self.side_panel.parentWidget() is not self.settings_sheet.panel:
            self.settings_sheet.set_content(self.side_panel)
        key = profiles.matching_profile(self.settings, ignore=("outputs",))
        profile = profiles.get(key) if key else None
        self.settings_sheet.footer_label.setText(f"Profil: {profile.name}" if profile else "Özel ayarlar")
        self.settings_sheet.open_sheet()

    def _on_job_settings_closed(self) -> None:
        self._sync_settings()
        self._update_actions()

    def show_log(self) -> None:
        self.log_dialog.show()
        self.log_dialog.raise_()
        self.log_dialog.activateWindow()

    def _refresh_home(self) -> None:
        s = self.settings
        available = [(lang.code, lang.name) for lang in languages.target_languages(self.engine_combo.currentData())]
        self.home.set_languages(available, s.target_langs)
        self.home.set_bilingual(s.bilingual)
        self.home.set_profile(profiles.matching_profile(s, ignore=("outputs",)))
        self.home.set_output(s.outputs)
        self.home.refresh_recent()

    def _on_home_langs(self, codes: list) -> None:
        """Ana ekrandaki dil kartları: seçim sırası korunur (ilk dil yakılan / varsayılan izdir)."""
        self.settings.target_langs = list(codes)
        self._fill_lang_list(list(codes))
        self._on_lang_item_changed(None)
        self._sync_settings()
        self._refresh_home()

    def _on_home_bilingual(self, on: bool) -> None:
        self.bilingual_check.setChecked(on)
        self._sync_settings()
        self._refresh_home()

    def _on_home_advanced(self, opened: bool) -> None:
        if not opened:
            self._sync_settings()
            self._refresh_home()

    def _follow_panel_on_home(self) -> None:
        if self.stack.currentWidget() is self.home:
            self._sync_settings()
            self._refresh_home()

    def _on_home_output(self, kind: str) -> None:
        wanted = home_outputs_for(kind, [k for k, box in self.out_checks.items() if box.isChecked()])
        for key, box in self.out_checks.items():
            box.blockSignals(True)
            box.setChecked(key in wanted)
            box.blockSignals(False)
        self._on_outputs_changed()
        self._sync_settings()
        self._refresh_home()

    def _synced_settings(self) -> config.Settings:
        self._sync_settings()
        return self.settings

    def apply_profile(self, key: str) -> None:
        """Profilin kurallarını, çıktılarını ve yakma stilini ayarlara ve panele uygular."""
        self._sync_settings()
        profiles.apply_profile(self.settings, key)
        try:
            config.save_settings(self.settings)
        except OSError as exc:
            self._log(f"Ayarlar kaydedilemedi: {exc}")
        self._load_settings_into_panel()
        self._refresh_home()
        profile = profiles.get(key)
        if profile is not None:
            self.statusBar().showMessage(f"Profil uygulandı: {profile.name}", 4000)

    def _start_url(self, url: str, run_all: bool = True) -> None:
        """Linki indirir; run_all ise ardından tüm adımları çalıştırır."""
        self.url_edit.setText(url)
        self.show_editor()
        if run_all:
            self.start_all()
        else:
            self.download_url()

    # ------------------------------------------------------------------ Pencere

    def _restore_geometry(self) -> None:
        qs = QSettings(config.APP_NAME, "arayuz")
        geometry = qs.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)

    def closeEvent(self, event) -> None:
        if self.worker.is_running():
            answer = QMessageBox.question(self, "İş sürüyor", "Çalışan iş iptal edilip çıkılsın mı?")
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if not self._confirm_discard():  # vazgeçilirse süren iş de bozulmasın: iptal bundan sonra
            event.ignore()
            return
        if self.worker.is_running():
            self._stop_job_for_exit()
        self._sync_settings()
        self.worker.shutdown_server()
        qs = QSettings(config.APP_NAME, "arayuz")
        qs.setValue("geometry", self.saveGeometry())
        self.player.player.stop()
        if self._peaks_loader is not None and self._peaks_loader.isRunning():
            self._peaks_loader.requestInterruption()
            self._peaks_loader.wait(3000)
        super().closeEvent(event)


def install_qt_turkish(app) -> bool:
    """Qt'nin hazır düğme ve iletişim kutusu yazıları (OK, Cancel, Yes…) Türkçe olsun."""
    from PySide6.QtCore import QLibraryInfo, QTranslator

    translator = QTranslator(app)
    if translator.load("qtbase_tr", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
        return True
    return False


def _set_app_user_model_id() -> None:
    """Görev çubuğunda Python'un değil uygulamanın simgesi görünsün (pythonw ile başlatıldığında)."""
    if os.name != "nt":
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Altyazar.Uygulama")
    except (AttributeError, OSError):
        pass


def run() -> int:
    _set_app_user_model_id()
    app = QApplication.instance() or QApplication([])
    app.setApplicationName(APP_DISPLAY_NAME)
    icon = Path(__file__).with_name("simge.ico")
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    install_qt_turkish(app)
    first_run = not config.settings_path().is_file()  # pencere açılınca ayar dosyası yazılır; önce bak
    # Tema (Fusion stili) pencerelerden önce: Windows stiliyle kurulmuş bileşenler varken stil değişirse
    # sonraki stil sayfası değişikliklerinde Qt çökebilir.
    apply_theme(config.load_settings().theme)
    window = MainWindow()
    window.show()
    window.apply_autosave_settings()
    import sys

    for arg in sys.argv[1:]:  # "Birlikte aç" / sürükleyip .bat'a bırakma
        if arg.endswith(PROJECT_SUFFIX) and os.path.isfile(arg):
            window.load_project(Path(arg))
        elif os.path.isfile(arg):
            window.set_media(arg)
        elif is_url(arg):
            window._hold_url(arg)
        break
    if first_run:
        QTimer.singleShot(400, window.open_setup_wizard)
    else:
        QTimer.singleShot(300, window.offer_recovery)
    return app.exec()
