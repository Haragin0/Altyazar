"""Altyazı tablosunun üstündeki bul / değiştir çubuğu (Ctrl+F, Ctrl+H)."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..findreplace import Match, PatternError, Query, find_all, next_index, replace_all, replace_one
from . import icons
from .cue_list import CueListView
from .cue_table import COL_TEXT, COL_TRANS

SCOPES = {"both": (COL_TEXT, COL_TRANS), "text": (COL_TEXT,), "trans": (COL_TRANS,)}


class FindBar(QWidget):
    """Eşleşmeleri listede vurgular, aralarında gezinir ve değiştirir; her değiştirme geri alınabilir."""

    seek_requested = Signal(float)

    def __init__(self, table: CueListView, parent=None):
        super().__init__(parent)
        self.table = table
        self.model = table.cue_model()
        self.matches: list[Match] = []
        self.current = -1
        self._error = ""
        self._note: tuple[str, int] | None = None  # (değiştirme sonucu, o andaki eşleşme sayısı)

        self.find_edit = QLineEdit()
        self.find_edit.setPlaceholderText("Bul")
        self.find_edit.setClearButtonEnabled(True)
        self.replace_edit = QLineEdit()
        self.replace_edit.setPlaceholderText("Şununla değiştir")
        for edit in (self.find_edit, self.replace_edit):
            edit.setMinimumWidth(60)  # dar listede önce kutular kısalsın, düğme yazıları kesilmesin
        self.case_check = QCheckBox("Aa")
        self.case_check.setToolTip("Büyük/küçük harfe duyarlı")
        self.word_check = QCheckBox("Tam kelime")
        self.regex_check = QCheckBox(".*")
        self.regex_check.setToolTip("Düzenli ifade (Python). Değiştirmede \\1 ya da \\g<ad> gruplara karşılık gelir.")
        self.scope_combo = QComboBox()
        self.scope_combo.addItem("Her ikisi", "both")
        self.scope_combo.addItem("Orijinal", "text")
        self.scope_combo.addItem("Çeviri", "trans")
        self.scope_combo.setToolTip("Nerede aransın: orijinal metin, çeviri (listede gösterilen dil) ya da her ikisi")
        self.count_label = QLabel()
        self.count_label.setMinimumWidth(1)

        def button(text: str, tip: str, slot) -> QToolButton:
            btn = QToolButton()
            btn.setText(text)
            btn.setToolTip(tip)
            btn.setAutoRaise(True)
            btn.clicked.connect(slot)
            return btn

        self.prev_btn = button("↑", "Önceki (Shift+F3 / Shift+Enter)", lambda: self.step(False))
        self.next_btn = button("↓", "Sonraki (F3 / Enter)", lambda: self.step(True))
        self.close_btn = button("", "Kapat (Esc)", self.close_bar)
        self.close_btn.setAccessibleName("Kapat")
        icons.set_icon(self.close_btn, "x", role="muted", size=14)
        self.replace_btn = button("Değiştir", "Şimdiki eşleşmeyi değiştirip sonrakine geç", self.replace_current)
        self.replace_all_btn = button("Tümünü değiştir", "Bütün eşleşmeleri tek adımda değiştir (Ctrl+Z ile geri "
                                      "alınır)", self.replace_everything)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 4)
        layout.setSpacing(4)
        rows = ((self.find_edit, self.count_label, self.prev_btn, self.next_btn, self.close_btn),
                (self.replace_edit, self.replace_btn, self.replace_all_btn),
                (self.case_check, self.word_check, self.regex_check, self.scope_combo))
        for widgets in rows:
            row = QHBoxLayout()
            row.setSpacing(6)
            for w in widgets:
                row.addWidget(w, 1 if w in (self.find_edit, self.replace_edit) else 0)
            if widgets[0] is self.case_check:
                row.insertStretch(3, 1)
            layout.addLayout(row)
        self.replace_row = rows[1]

        self.find_edit.textChanged.connect(lambda: self.refresh(jump=True))
        for check in (self.case_check, self.word_check, self.regex_check):
            check.toggled.connect(lambda _=False: self.refresh(jump=True))
        self.scope_combo.currentIndexChanged.connect(lambda _=0: self.refresh(jump=True))
        self.find_edit.returnPressed.connect(lambda: self.step(True))
        self.replace_edit.returnPressed.connect(self.replace_current)
        QShortcut(QKeySequence("Shift+Return"), self.find_edit, lambda: self.step(False),
                  context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence("Escape"), self, self.close_bar, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        # Tablo değişince (elle düzenleme, geri alma, yeni proje) eşleşmeler yenilenir; art arda gelen
        # değişiklikler tek yenilemede toplanır.
        self._pending = QTimer(self)
        self._pending.setSingleShot(True)
        self._pending.setInterval(50)
        self._pending.timeout.connect(lambda: self.refresh(jump=False))
        for signal in (self.model.edited, self.model.modelReset, self.model.headerDataChanged):
            signal.connect(self._schedule)
        self.hide()

    # --- Açma / kapama ---

    def open_bar(self, replace: bool) -> None:
        for w in self.replace_row:
            w.setVisible(replace)
        selected = self._selected_text()
        if selected:
            self.find_edit.setText(selected)
        self.show()
        self.find_edit.setFocus()
        self.find_edit.selectAll()
        self.refresh(jump=True)

    def close_bar(self) -> None:
        self.hide()
        self.model.set_find(None)
        self.table.setFocus()

    def _selected_text(self) -> str:
        """Listedeki düzenleyicide seçili tek satırlık metin (varsa) arama kutusuna gelir."""
        from PySide6.QtWidgets import QApplication, QPlainTextEdit

        focus = QApplication.focusWidget()
        if isinstance(focus, QPlainTextEdit) and self.table.isAncestorOf(focus):
            text = focus.textCursor().selectedText()
            if text and " " not in text and len(text) < 200:
                return text
        return ""

    # --- Arama ---

    def query(self) -> Query:
        return Query(self.find_edit.text(), self.case_check.isChecked(), self.word_check.isChecked(),
                     self.regex_check.isChecked())

    def columns(self) -> tuple[int, ...]:
        return SCOPES[self.scope_combo.currentData()]

    def _schedule(self, *_args) -> None:
        if self.isVisible():
            self._pending.start()

    def refresh(self, jump: bool) -> None:
        """Eşleşmeleri yeniden bulur. jump: seçili satırdan itibaren ilk eşleşmeye gider (yazarken)."""
        if not self.isVisible():
            return
        old = self.matches[self.current] if 0 <= self.current < len(self.matches) else None
        self._error = ""
        try:
            pattern = self.query().pattern()
        except PatternError as exc:
            pattern, self._error = None, str(exc)
        cols = self.columns()
        self.matches = find_all(self.model.find_cells(cols), pattern) if pattern is not None else []
        self.current = -1
        if old is not None and old in self.matches and not jump:
            self.current = self.matches.index(old)
        elif jump and self.matches:
            row = max(self.table.currentIndex().row(), 0)
            self.current = next_index(self.matches, row, -1, -1)
        self.model.set_find(pattern, cols, self._key())
        if jump or (self._note is not None and self._note[1] != len(self.matches)):
            self._note = None  # yeni arama ya da geri alma: sonuç yazısı eskidi
        if jump and self.current >= 0:
            self._reveal()
        self._update_label()

    def _key(self) -> tuple[int, int, int] | None:
        if 0 <= self.current < len(self.matches):
            m = self.matches[self.current]
            return m.row, m.col, m.start
        return None

    def _update_label(self) -> None:
        has_text = bool(self.find_edit.text())
        if self._error:
            text, bad = "Geçersiz ifade", True
            self.count_label.setToolTip(self._error)
        elif self._note is not None:
            text, bad = self._note[0], False
        elif not has_text:
            text, bad = "", False
        elif not self.matches:
            text, bad = "Bulunamadı", True
        else:
            pos = f"{self.current + 1}/" if self.current >= 0 else ""
            text, bad = f"{pos}{len(self.matches)} eşleşme", False
        if not self._error:
            self.count_label.setToolTip("Ctrl+Z ile geri alınır." if self._note is not None else "")
        self.count_label.setText(text)
        self.find_edit.setStyleSheet("QLineEdit { border: 1px solid #d32f2f; }" if bad and has_text else "")
        for btn in (self.prev_btn, self.next_btn, self.replace_btn, self.replace_all_btn):
            btn.setEnabled(bool(self.matches))

    def step(self, forward: bool) -> None:
        if not self.isVisible():
            self.open_bar(replace=False)
            return
        if not self.matches:
            return
        self._note = None
        if 0 <= self.current < len(self.matches):
            m = self.matches[self.current]
            self.current = next_index(self.matches, m.row, m.col, m.start, forward)
        else:
            row = max(self.table.currentIndex().row(), 0)
            self.current = next_index(self.matches, row, -1, -1, forward)
        self.model.set_find(self.model.find_pattern, self.model.find_columns, self._key())
        self._reveal()
        self._update_label()

    def _reveal(self) -> None:
        """Şimdiki eşleşmenin satırını seçip görünür yapar ve videoyu oraya sarar."""
        m = self.matches[self.current]
        index = self.model.index(m.row, m.col)
        if self.table.state() == QAbstractItemView.State.EditingState:
            return  # düzenleyiciyi kapatıp yazılanı kaybettirmesin
        self.table.setCurrentIndex(index)
        self.table.selectRow(m.row)
        self.table.scrollTo(index, QAbstractItemView.ScrollHint.EnsureVisible)
        project = self.model.project
        if project is not None and m.row < len(project.cues):
            self.seek_requested.emit(project.cues[m.row].start)

    # --- Değiştirme ---

    def replace_current(self) -> None:
        if not self.replace_edit.isVisible():
            self.open_bar(replace=True)
            return
        if not (0 <= self.current < len(self.matches)):
            self.step(True)
            return
        query = self.query()
        pattern = query.pattern()
        if pattern is None:
            return
        m = self.matches[self.current]
        text = dict(((r, c), t) for r, c, t in self.model.find_cells((m.col,))).get((m.row, m.col), "")
        try:
            new = replace_one(text, pattern, m.start, self.replace_edit.text(), query.regex)
        except PatternError as exc:
            self._show_error(str(exc))
            return
        if new is None:
            self.refresh(jump=False)
            return
        what = "çevirisinde" if m.col == COL_TRANS else "metninde"
        if not self.model.replace_cells({(m.row, m.col): new}, f"{m.row + 1}. satırın {what} değiştirme", m.row) \
                and new != text:
            return  # iş sürüyor: satırlar kilitli
        # Değiştirilen yerden sonraki ilk eşleşmeye geç (yeni metin yeniden eşleşse bile atlanır).
        self.refresh(jump=False)
        if self.matches:
            replaced = len(new) - len(text) + (m.end - m.start)
            self.current = next_index(self.matches, m.row, m.col, m.start + max(replaced, 1) - 1)
            self.model.set_find(pattern, self.columns(), self._key())
            self._reveal()
        self._update_label()

    def replace_everything(self) -> int:
        query = self.query()
        try:
            pattern = query.pattern()
        except PatternError as exc:
            self._show_error(str(exc))
            return 0
        if pattern is None:
            return 0
        changes: dict[tuple[int, int], str] = {}
        total = 0
        try:
            for row, col, text in self.model.find_cells(self.columns()):
                new, count = replace_all(text, pattern, self.replace_edit.text(), query.regex)
                if count:
                    total += count
                    if new != text:
                        changes[(row, col)] = new
        except PatternError as exc:
            self._show_error(str(exc))
            return 0
        if not changes:
            self.refresh(jump=False)
            return 0
        rows = sorted({r for r, _c in changes})
        label = f"{total} eşleşmeyi değiştirme ({len(rows)} satır)"
        if not self.model.replace_cells(changes, label, rows[0]):
            return 0  # iş sürüyor: satırlar kilitli
        self.refresh(jump=False)
        self._note = (f"{total} değiştirildi", len(self.matches))
        self._update_label()
        return total

    def _show_error(self, message: str) -> None:
        self.count_label.setText("Geçersiz değiştirme")
        self.count_label.setToolTip(message)
