"""Sözlük penceresi (proje ya da ortak sözlük): hedef dile göre "kaynak terim → karşılığı" listesi."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QMessageBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .. import languages
from ..glossary import clean_entries, import_glossary
from ..models import Project
from . import ui_state


class GlossaryDialog(QDialog):
    def __init__(self, glossary: dict[str, dict[str, str]], targets: list[str], source_lang: str,
                 current: str = "", parent=None, *, shared: bool = False, project: Project | None = None,
                 other: dict[str, dict[str, str]] | None = None):
        """project verilirse "Terim öner…" onun transkriptinden öneri yapar; other, öteki sözlüktür
        (proje sözlüğü için ortak sözlük, ortak sözlük için proje sözlüğü): oradaki terimler önerilmez."""
        super().__init__(parent)
        self._project = project
        self._other = other or {}
        self.setWindowTitle("Ortak sözlük" if shared else "Proje sözlüğü")
        self._shared = shared
        self.resize(620, 480)
        self._source_lang = source_lang
        self._data = {lang: dict(entries) for lang, entries in glossary.items()}
        self._lang = ""

        top = QHBoxLayout()
        top.addWidget(QLabel("Hedef dil:"))
        self.lang_combo = QComboBox()
        for lang in targets:
            self.lang_combo.addItem(languages.name_of(lang), lang)
        top.addWidget(self.lang_combo, 1)

        self.table = QTableWidget(0, 2)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)

        add_btn = QPushButton("Satır ekle")
        add_btn.clicked.connect(lambda: self._add_row("", ""))
        keep_btn = QPushButton("Çevrilmesin (aynen kalsın)")
        keep_btn.setToolTip("Seçili satırlarda karşılığı kaynak terimle aynı yapar (marka, ürün, kişi adları).")
        keep_btn.clicked.connect(self._keep_selected)
        del_btn = QPushButton("Seçili satırları sil")
        del_btn.clicked.connect(self._delete_selected)
        import_btn = QPushButton("İçe aktar…")
        import_btn.setToolTip("JSON sözlük ya da iki sütunlu metin (kaynak<TAB>karşılık veya kaynak,karşılık)")
        import_btn.clicked.connect(self._import)
        export_btn = QPushButton("Dışa aktar…")
        export_btn.clicked.connect(self._export)
        self.suggest_btn = QPushButton("Terim öner…")
        self.suggest_btn.setToolTip("Transkriptte sık geçen adları bulur; karşılığını çevirilerden önerir ve "
                                    "çeviride farklı yazılmış adları gösterir.")
        self.suggest_btn.clicked.connect(self._suggest)
        self.suggest_btn.setVisible(project is not None and bool(project.cues))
        row_buttons = QHBoxLayout()
        for btn in (add_btn, keep_btn, del_btn, self.suggest_btn):
            row_buttons.addWidget(btn)
        row_buttons.addStretch(1)
        row_buttons.addWidget(import_btn)
        row_buttons.addWidget(export_btn)

        if shared:
            text = ("Ortak sözlük bütün projelerde geçerlidir (dizi karakterleri, yer adları, marka adları). "
                    "Aynı terim proje sözlüğünde de varsa projedeki karşılık kullanılır. Kaynak terimler "
                    "konuşma tanımaya ipucu olarak da verilir. DeepL ve yerel "
                    "dil modeli sözlüğü çeviride uygular; çevrimdışı NLLB uygulayamaz.")
        else:
            text = ("Kaynak terimler bir sonraki transkriptte konuşma tanımaya ipucu olarak da verilir. "
                    "DeepL ve yerel dil modeli sözlüğü çeviride uygular; çevrimdışı NLLB uygulayamaz. Karşılığı "
                    "kullanılmayan satırlar listede işaretlenir. Değişen terimleri içeren satırlar yeniden "
                    "çevrilmek üzere işaretlenir. Bütün projelerde geçerli terimler için: Düzen → Ortak sözlük.")
        note = QLabel(text)
        note.setWordWrap(True)
        note.setProperty("muted", True)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.table, 1)
        layout.addLayout(row_buttons)
        layout.addWidget(note)
        layout.addWidget(buttons)

        self.lang_combo.currentIndexChanged.connect(self._on_lang_changed)
        index = self.lang_combo.findData(current)
        self.lang_combo.setCurrentIndex(max(0, index))
        self._on_lang_changed()

    # --- Tablo <-> veri ---

    def _add_row(self, source: str, target: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(source))
        self.table.setItem(row, 1, QTableWidgetItem(target))
        if not source:
            self.table.setCurrentCell(row, 0)
            self.table.editItem(self.table.item(row, 0))

    def _store_current(self) -> None:
        if not self._lang:
            return
        entries: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            source = self.table.item(row, 0)
            target = self.table.item(row, 1)
            entries[source.text() if source else ""] = target.text() if target else ""
        self._data[self._lang] = clean_entries(entries)

    def _on_lang_changed(self) -> None:
        self._store_current()
        self._lang = self.lang_combo.currentData() or ""
        self.table.setRowCount(0)
        self.table.setHorizontalHeaderLabels([
            f"Kaynak terim ({languages.name_of(self._source_lang)})" if self._source_lang else "Kaynak terim",
            f"Karşılığı ({languages.name_of(self._lang)})" if self._lang else "Karşılığı",
        ])
        for source, target in self._data.get(self._lang, {}).items():
            self._add_row(source, target)

    def _selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def _keep_selected(self) -> None:
        for row in self._selected_rows():
            source = self.table.item(row, 0)
            if source and source.text().strip():
                self.table.setItem(row, 1, QTableWidgetItem(source.text()))

    def _delete_selected(self) -> None:
        for row in reversed(self._selected_rows()):
            self.table.removeRow(row)

    # --- Öneri ---

    def _suggest(self) -> None:
        from .term_suggest import TermSuggestDialog

        if self._project is None or not self._lang:
            return
        self._store_current()
        known = {**self._other.get(self._lang, {}), **self._data.get(self._lang, {})}
        dialog = TermSuggestDialog(self._project, self._lang, known, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        chosen = dialog.selected()
        if not chosen:
            return
        entries = self._data.setdefault(self._lang, {})
        folded = {k.casefold() for k in entries}
        for source, target in chosen.items():
            if source.casefold() not in folded:
                entries[source] = target
        self._lang = ""  # tabloyu yeniden doldur (mevcut tablo zaten saklandı)
        self._on_lang_changed()

    # --- İçe / dışa aktarma ---

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Sözlük içe aktar", ui_state.start_dir("sozluk"),
                                              "Sözlük (*.json *.txt *.tsv *.csv);;Tüm dosyalar (*)")
        if not path:
            return
        ui_state.remember_dir("sozluk", path)
        try:
            data = import_glossary(Path(path))
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Sözlük içe aktarılamadı", str(exc))
            return
        if not any(data.values()):
            QMessageBox.warning(self, "Terim bulunamadı", "Dosyada terim bulunamadı. Her satırda sekme, noktalı "
                                                          "virgül ya da virgülle ayrılmış terim ve karşılığı "
                                                          "olmalı.\nÖrnek: workshop;atölye")
            return
        self._store_current()
        added = 0
        for lang, entries in data.items():
            lang = self._lang if lang == "*" else lang
            if not lang:
                continue
            if self.lang_combo.findData(lang) < 0:
                self.lang_combo.blockSignals(True)
                self.lang_combo.addItem(languages.name_of(lang), lang)
                self.lang_combo.blockSignals(False)
            base = self._data.setdefault(lang, {})
            for source, target in entries.items():
                added += base.get(source) != target
                base[source] = target
        self._lang = ""  # tabloyu yeniden doldur (mevcut tablo zaten saklandı)
        self._on_lang_changed()
        QMessageBox.information(self, "Sözlük içe aktarıldı", f"{added} terim eklendi ya da güncellendi.")

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Sözlüğü dışa aktar",
                                              str(Path(ui_state.start_dir("sozluk")) / "sozluk.json"),
                                              "JSON (*.json)")
        if not path:
            return
        ui_state.remember_dir("sozluk", path)
        try:
            Path(path).write_text(json.dumps(self.glossary(), ensure_ascii=False, indent=2) + "\n",
                                  encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, "Sözlük kaydedilemedi", str(exc))

    # --- Sonuç ---

    def glossary(self) -> dict[str, dict[str, str]]:
        self._store_current()
        return {lang: entries for lang, entries in self._data.items() if entries}
