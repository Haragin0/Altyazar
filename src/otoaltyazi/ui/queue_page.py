"""İş kuyruğu sayfası: işleri listeler, ekler, sıralar; işletmeyi ana pencere yapar."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import jobs
from ..download import is_url
from ..models import PROJECT_SUFFIX
from . import icons

COL_SOURCE, COL_SETTINGS, COL_STATUS, COL_PROGRESS, COL_RESULT = range(5)


def sources_from_mime(mime) -> list[str]:
    """Bırakılan dosyalar, klasörlerdeki medya dosyaları ve linkler (proje dosyaları hariç)."""
    out: list[str] = []
    for url in mime.urls():
        if url.isLocalFile():
            path = url.toLocalFile()
            if os.path.isdir(path):
                out += jobs.media_files_in(path)
            elif os.path.isfile(path) and not path.endswith(PROJECT_SUFFIX):
                out.append(path)
        elif url.scheme() in ("http", "https"):
            out.append(url.toString())
    if not out and mime.hasText():
        out = [line.strip() for line in mime.text().splitlines() if is_url(line.strip())]
    return out


class ProgressCell(QWidget):
    """Tablodaki ilerleme: ince çubuk ve yanında yüzde."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.label = QLabel("")
        self.label.setProperty("muted", True)
        self.label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.label.setFixedWidth(self.label.fontMetrics().horizontalAdvance("%100") + 8)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 0, 8, 0)
        row.setSpacing(4)
        row.addWidget(self.bar, 1)
        row.addWidget(self.label)

    def set_progress(self, value: float, started: bool) -> None:
        self.bar.setValue(int(value * 1000))
        self.label.setText(f"%{value * 100:.0f}" if started else "")


class QueuePage(QWidget):
    add_files_requested = Signal()
    add_folder_requested = Signal()
    sources_added = Signal(list)
    run_toggled = Signal(bool)
    cancel_current_requested = Signal()
    project_open_requested = Signal(str)
    back_requested = Signal()

    def __init__(self, queue: jobs.JobQueue, parent=None):
        super().__init__(parent)
        self.queue = queue
        self.setAcceptDrops(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 16)
        layout.setSpacing(12)

        head = QHBoxLayout()
        back = QPushButton("Ana ekran")
        icons.set_icon(back, "home")
        back.clicked.connect(self.back_requested)
        head.addWidget(back)
        title = QLabel("İş kuyruğu")
        title.setObjectName("PageTitle")
        head.addWidget(title)
        self.counts = QLabel("")
        self.counts.setProperty("muted", True)
        head.addWidget(self.counts)
        head.addStretch(1)
        self.run_btn = QPushButton("Kuyruğu başlat")
        self.run_btn.setObjectName("Primary")
        self.run_btn.clicked.connect(lambda: self.run_toggled.emit(not self.queue.running))
        head.addWidget(self.run_btn)
        self.cancel_btn = QPushButton("Çalışan işi iptal et")
        self.cancel_btn.clicked.connect(self.cancel_current_requested)
        head.addWidget(self.cancel_btn)
        layout.addLayout(head)

        add_row = QHBoxLayout()
        files_btn = QPushButton("Dosya ekle…")
        files_btn.clicked.connect(self.add_files_requested)
        folder_btn = QPushButton("Klasör ekle…")
        folder_btn.clicked.connect(self.add_folder_requested)
        self.url_edit = QLineEdit()
        self.url_edit.setPlaceholderText("Link yapıştırın; birden çok link için her satıra bir tane bırakabilirsiniz")
        self.url_edit.setClearButtonEnabled(True)
        self.url_edit.returnPressed.connect(self._add_url)
        url_btn = QPushButton("Link ekle")
        url_btn.clicked.connect(self._add_url)
        add_row.addWidget(files_btn)
        add_row.addWidget(folder_btn)
        add_row.addWidget(self.url_edit, 1)
        add_row.addWidget(url_btn)
        layout.addLayout(add_row)
        note = QLabel("Her iş, eklendiği andaki ayarlarla (profil, diller, motor, çıktılar) baştan sona çalışır. "
                      "Dosya, klasör ya da link bu sayfaya sürüklenebilir. Kuyruk çalışırken düzenleyicideki iş "
                      "düğmeleri sıradaki işi bekler; araya bir şey sokmak için kuyruğu duraklatın.")
        note.setWordWrap(True)
        note.setProperty("muted", True)
        layout.addWidget(note)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Kaynak", "Ayarlar", "Durum", "İlerleme", "Sonuç"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.setAlternatingRowColors(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(COL_SOURCE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_SETTINGS, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_STATUS, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(COL_PROGRESS, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(COL_RESULT, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(COL_PROGRESS, 160)
        self.table.itemDoubleClicked.connect(self._open_row)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.table, 1)

        tools = QHBoxLayout()
        self.up_btn = QPushButton("↑ Yukarı")
        self.up_btn.clicked.connect(lambda: self._move(-1))
        self.down_btn = QPushButton("↓ Aşağı")
        self.down_btn.clicked.connect(lambda: self._move(1))
        self.retry_btn = QPushButton("Yeniden dene")
        self.retry_btn.clicked.connect(lambda: self._apply(self.queue.retry))
        self.remove_btn = QPushButton("Kaldır")
        self.remove_btn.clicked.connect(lambda: self._apply(self.queue.remove))
        self.clear_btn = QPushButton("Bitenleri temizle")
        self.clear_btn.clicked.connect(lambda: (self.queue.clear_finished(), self.refresh()))
        self.open_btn = QPushButton("Projeyi aç")
        self.open_btn.clicked.connect(lambda: self._open_row(None))
        for b in (self.up_btn, self.down_btn, self.retry_btn, self.remove_btn, self.clear_btn):
            tools.addWidget(b)
        tools.addStretch(1)
        tools.addWidget(self.open_btn)
        layout.addLayout(tools)
        self.refresh()

    # --- Görünüm ---

    def refresh(self) -> None:
        selected = set(self.selected_ids())
        self.table.setRowCount(len(self.queue.jobs))
        for row, job in enumerate(self.queue.jobs):
            source = QTableWidgetItem(job.name)
            source.setData(Qt.ItemDataRole.UserRole, job.id)
            source.setToolTip(job.source)
            self.table.setItem(row, COL_SOURCE, source)
            settings = QTableWidgetItem(job.summary())
            settings.setToolTip(job.summary())
            self.table.setItem(row, COL_SETTINGS, settings)
            if not isinstance(self.table.cellWidget(row, COL_PROGRESS), ProgressCell):
                self.table.setCellWidget(row, COL_PROGRESS, ProgressCell())
            self._fill_row(row, job)
            chosen = job.id in selected  # selectRow öteki satırların seçimini kaldırırdı
            self.table.selectionModel().select(
                self.table.model().index(row, COL_SOURCE),
                QItemSelectionModel.SelectionFlag.Rows | (QItemSelectionModel.SelectionFlag.Select if chosen
                                                          else QItemSelectionModel.SelectionFlag.Deselect))
        self._update_buttons()

    def _fill_row(self, row: int, job: jobs.Job) -> None:
        status = jobs.STATUS_NAMES.get(job.status, job.status)
        if job.status == jobs.RUNNING and job.message:
            status += f": {job.message}"
        item = QTableWidgetItem(status)
        if job.status == jobs.FAILED:
            item.setToolTip(job.error)
        self.table.setItem(row, COL_STATUS, item)
        cell = self.table.cellWidget(row, COL_PROGRESS)
        if isinstance(cell, ProgressCell):
            cell.set_progress(job.progress, started=job.status != jobs.PENDING)
        if job.status == jobs.DONE:
            took = f" · {time.strftime('%H:%M', time.localtime(job.finished))}" if job.finished else ""
            result = f"{len(job.files)} dosya{took}"
            tip = "\n".join([job.project, *job.files])
        elif job.status == jobs.FAILED:
            result, tip = job.error.splitlines()[0] if job.error else "Hata", job.error
        else:
            result, tip = "", ""
        res = QTableWidgetItem(result)
        res.setToolTip(tip)
        self.table.setItem(row, COL_RESULT, res)

    def update_job(self, job: jobs.Job) -> None:
        """Tek bir işin satırını günceller (ilerleme sık geldiği için tabloyu baştan kurmaz)."""
        for row in range(self.table.rowCount()):
            item = self.table.item(row, COL_SOURCE)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == job.id:
                self._fill_row(row, job)
                break
        self._update_counts()

    def _update_counts(self) -> None:
        c = self.queue.counts()
        parts = [f"{c[jobs.PENDING]} bekliyor"]
        if c[jobs.RUNNING]:
            parts.append("1 çalışıyor")
        parts.append(f"{c[jobs.DONE]} bitti")
        if c[jobs.FAILED]:
            parts.append(f"{c[jobs.FAILED]} hatalı")
        self.counts.setText(" · ".join(parts))

    def _update_buttons(self) -> None:
        self._update_counts()
        running = self.queue.running
        self.run_btn.setText("Duraklat (çalışan iş biter)" if running else "Kuyruğu başlat")
        icons.set_icon(self.run_btn, "pause" if running else "play", role="primary")
        self.run_btn.setEnabled(running or self.queue.next_pending() is not None)
        self.cancel_btn.setEnabled(self.queue.current() is not None)
        chosen = [self.queue.get(i) for i in self.selected_ids()]
        chosen = [j for j in chosen if j is not None]
        self.remove_btn.setEnabled(any(j.status != jobs.RUNNING for j in chosen))
        self.retry_btn.setEnabled(any(j.status in (jobs.FAILED, jobs.CANCELLED, jobs.DONE) for j in chosen))
        self.up_btn.setEnabled(len(chosen) == 1)
        self.down_btn.setEnabled(len(chosen) == 1)
        self.open_btn.setEnabled(len(chosen) == 1 and bool(chosen[0].project))
        self.clear_btn.setEnabled(any(j.status not in (jobs.PENDING, jobs.RUNNING) for j in self.queue.jobs))

    def selected_ids(self) -> list[str]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        out = []
        for row in rows:
            item = self.table.item(row, COL_SOURCE)
            if item is not None:
                out.append(str(item.data(Qt.ItemDataRole.UserRole)))
        return out

    # --- Eylemler ---

    def _apply(self, fn) -> None:
        fn(self.selected_ids())
        self.refresh()

    def _move(self, offset: int) -> None:
        ids = self.selected_ids()
        if len(ids) == 1:
            self.queue.move(ids[0], offset)
            self.table.clearSelection()
            self.refresh()
            idx = next(i for i, j in enumerate(self.queue.jobs) if j.id == ids[0])
            self.table.selectRow(idx)

    def _add_url(self) -> None:
        urls = [u.strip() for u in self.url_edit.text().split() if is_url(u.strip())]
        if urls:
            self.url_edit.clear()
            self.sources_added.emit(urls)

    def _open_row(self, _item) -> None:
        ids = self.selected_ids()
        job = self.queue.get(ids[0]) if ids else None
        if job is not None and job.project and Path(job.project).is_file():
            self.project_open_requested.emit(job.project)

    def _context_menu(self, pos) -> None:
        ids = self.selected_ids()
        job = self.queue.get(ids[0]) if len(ids) == 1 else None
        if job is None:
            return
        menu = QMenu(self)
        if job.project:
            menu.addAction("Projeyi aç", lambda: self._open_row(None))
            folder = Path(job.files[0]).parent if job.files else Path(job.project).parent
            menu.addAction("Çıktı klasörünü aç", lambda: os.startfile(str(folder)))
        if job.error:
            menu.addAction("Hatayı kopyala", lambda: self._copy(job.error))
        if not menu.isEmpty():
            menu.exec(self.table.viewport().mapToGlobal(pos))

    @staticmethod
    def _copy(text: str) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(text)

    # --- Sürükle-bırak ---

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        sources = sources_from_mime(event.mimeData())
        if sources:
            event.acceptProposedAction()
            self.sources_added.emit(sources)
