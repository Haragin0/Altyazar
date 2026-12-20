"""Altyazı listesi: her satır bir kart; solda zaman, üstte küçük orijinal, altta büyük çeviri.

Seçili satır açılır ve altında satır ayrıntıları (``LinePanel``) görünür. Veri ``CueTableModel``'den
gelir: düzenleme, geri alma, bul/değiştir ve kontrol işaretleri aynı modelle çalışır. Liste modelin
``COL_NUM`` sütununu gösterir; metinler (``COL_TEXT``, ``COL_TRANS``) aynı satırın içine çizilir ve
çift tıklanan metin yerinde düzenlenir.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QEvent, QItemSelectionModel, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QToolTip, QWidget, QPlainTextEdit

from . import theme
from .cue_table import (
    COL_NUM,
    COL_TEXT,
    COL_TRANS,
    FIND_BG,
    FIND_CURRENT_BG,
    FIND_RANGES_ROLE,
    LOW_FG_DARK_BG,
    LOW_FG_LIGHT_BG,
    LOW_RANGES_ROLE,
    CueTableModel,
    MultiLineDelegate,
    _cursor_x,
    _layout_lines,
    _text_layout,
    _wave,
)

MARGIN_X = 6  # kartın liste kenarına uzaklığı
SPACING = 4  # kartlar arası boşluk
PAD_X, PAD_Y = 12, 10
TIME_W = 62
GAP = 12
LINE_GAP = 4
DETAIL_GAP = 10
DETAIL_W = 236  # ayrıntılar bundan dar kalacaksa zaman sütununun altına da yayılır
RADIUS = 12
PLACEHOLDER = "çevrilmemiş"


def short_time(seconds: float) -> str:
    """Listedeki kısa zaman: 00:59.4 (saat varsa 1:02:03.4)."""
    tenths = int(round(max(0.0, seconds) * 10))
    minutes, rest = divmod(tenths, 600)
    hours, minutes = divmod(minutes, 60)
    secs = f"{rest // 10:02d}.{rest % 10}"
    return f"{hours}:{minutes:02d}:{secs}" if hours else f"{minutes:02d}:{secs}"


class CueListDelegate(MultiLineDelegate):
    """Satır kartını çizer; düzenleyiciyi tıklanan metnin üstüne yerleştirir."""

    def __init__(self, view: "CueListView"):
        super().__init__(view)
        self.view = view
        self._heights: dict[tuple, float] = {}
        self._fonts: tuple[str, QFont, QFont, QFont] | None = None  # (anahtar, küçük, büyük, büyük italik)

    # --- Yazı tipleri ve bloklar ---

    def fonts(self) -> tuple[QFont, QFont]:
        """Orijinal ve çeviri yazı tipleri; görünümün yazı tipi değişmedikçe aynı nesneler döner."""
        key = self.view.font().key()
        if self._fonts is None or self._fonts[0] != key:
            small, big = self._make_fonts()
            italic = QFont(big)
            italic.setItalic(True)
            self._fonts = (key, small, big, italic)
            self._heights.clear()
        return self._fonts[1], self._fonts[2]

    def _make_fonts(self) -> tuple[QFont, QFont]:
        base = QFont(self.view.font())
        small, big = QFont(base), QFont(base)
        if base.pointSizeF() > 0:
            small.setPointSizeF(max(7.0, base.pointSizeF() - 1))
            big.setPointSizeF(base.pointSizeF() + 1.5)
        else:
            small.setPixelSize(max(9, base.pixelSize() - 1))
            big.setPixelSize(base.pixelSize() + 2)
        return small, big

    def blocks(self, row: int) -> list[tuple[int, str, QFont, bool]]:
        """Satırdaki metin blokları: (sütun, metin, yazı tipi, yer tutucu mu)."""
        model = self.view.cue_model()
        small, big = self.fonts()
        text = model.index(row, COL_TEXT).data() or ""
        if not model.lang:
            return [(COL_TEXT, text, big, False)]
        cell = model.index(row, COL_TRANS)
        trans = cell.data() or ""
        assert self._fonts is not None
        italic = self._fonts[3]
        if trans.strip():
            styled = cell.data(Qt.ItemDataRole.FontRole)
            font = italic if isinstance(styled, QFont) and styled.italic() else big
            return [(COL_TEXT, text, small, False), (COL_TRANS, trans, font, False)]
        return [(COL_TEXT, text, small, False), (COL_TRANS, PLACEHOLDER, italic, True)]

    def _height(self, text: str, font: QFont, width: float) -> float:
        key = (text, id(font), int(width))  # yazı tipleri fonts() içinde tutulur; değişince önbellek boşalır
        height = self._heights.get(key)
        if height is None:
            if len(self._heights) > 20000:
                self._heights.clear()
            height = _layout_lines(_text_layout(text or " ", font), width)
            self._heights[key] = height
        return height

    def block_rects(self, row: int, rect: QRect) -> list[tuple[int, QRectF]]:
        """Satır kartındaki metin bloklarının görünümdeki yerleri."""
        width = self.view.text_width()
        x = rect.left() + MARGIN_X + PAD_X + TIME_W + GAP
        y = rect.top() + SPACING / 2 + PAD_Y
        out = []
        for col, text, font, _placeholder in self.blocks(row):
            height = self._height(text, font, width)
            out.append((col, QRectF(x, y, width, height)))
            y += height + LINE_GAP
        return out

    def column_at(self, row: int, rect: QRect, pos) -> int:
        """Konumdaki metnin sütunu; bloklar arasında ya da zaman sütununda en yakını."""
        rects = self.block_rects(row, rect)
        best, distance = COL_TEXT, math.inf
        for col, area in rects:
            if area.top() - LINE_GAP <= pos.y() <= area.bottom() + LINE_GAP:
                return col
            d = min(abs(pos.y() - area.top()), abs(pos.y() - area.bottom()))
            if d < distance:
                best, distance = col, d
        return best

    # --- Boyut ve çizim ---

    def sizeHint(self, option, index):
        row = index.row()
        width = self.view.text_width()
        small, _big = self.fonts()
        heights = [self._height(text, font, width) for _c, text, font, _p in self.blocks(row)]
        height = sum(heights) + LINE_GAP * (len(heights) - 1)
        height = max(height, QFontMetricsF(small).height() + 14)  # zaman ve işaretler
        height += 2 * PAD_Y
        if row == self.view.expanded_row() and self.view.detail_height() > 0:
            height += DETAIL_GAP + self.view.detail_height()
        return QSize(max(1, self.view.viewport().width() - 1), int(math.ceil(height)) + SPACING)

    def paint(self, painter, option, index):
        view = self.view
        model = view.cue_model()
        if model.project is None:
            return
        row = index.row()
        cue = model.project.cues[row]
        t = theme.tokens()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        card = QRectF(option.rect).adjusted(MARGIN_X + 0.5, SPACING / 2 + 0.5, -MARGIN_X - 0.5, -SPACING / 2 - 0.5)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        current = row == view.expanded_row()
        if selected or current:
            border = QColor(t["accent"])
            border.setAlpha(120 if current else 60)
            painter.setPen(QPen(border, 1))
            painter.setBrush(QColor(t["raised"]))
            painter.drawRoundedRect(card, RADIUS, RADIUS)
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(t["surface2"]))
            painter.drawRoundedRect(card, RADIUS, RADIUS)

        # Zaman ve altında işaretler (kontrol bekliyor, konuşmacı)
        small, _big = self.fonts()
        metrics = QFontMetricsF(small)
        x0, y0 = card.left() + PAD_X, card.top() + PAD_Y
        painter.setFont(small)
        painter.setPen(QColor(t["accent"] if current else t["muted"]))
        painter.drawText(QPointF(x0, y0 + metrics.ascent()), short_time(cue.start))
        mark_x, mark_y = x0 + 1, y0 + metrics.height() + 5
        painter.setPen(Qt.PenStyle.NoPen)
        if model.row_problems(row):
            painter.setBrush(QColor(t["warn"]))
            painter.drawEllipse(QRectF(mark_x, mark_y, 7, 7))
            mark_x += 12
        if cue.speaker is not None:
            from .speakers import speaker_color

            painter.setBrush(speaker_color(cue.speaker))
            painter.drawEllipse(QRectF(mark_x, mark_y, 7, 7))

        dark = QColor(t["surface"]).lightness() < 128
        rects = dict(self.block_rects(row, option.rect))
        for col, text, font, placeholder in self.blocks(row):
            area = rects[col]
            cell = model.index(row, col)
            layout = _text_layout(text or " ", font)
            _layout_lines(layout, area.width())
            # Kontrol bekleyen satır, zamanın altındaki noktayla gösterilir; sorunlar açılan satırda yazar.
            found = None if placeholder else cell.data(FIND_RANGES_ROLE)
            if found:
                self._paint_ranges(painter, layout, area, found)
            if placeholder:
                color = QColor(t["disabled"])
            elif col == COL_TEXT and model.lang:
                color = QColor(t["muted"])
            else:
                color = QColor(t["text"])
            if not placeholder and font.italic():  # eski çeviri: yeniden çevrilecek
                color = QColor(t["disabled"])
            painter.setPen(color)
            painter.setFont(font)
            layout.draw(painter, area.topLeft())
            ranges = cell.data(LOW_RANGES_ROLE) if col == COL_TEXT else None
            if ranges:
                self._paint_waves(painter, layout, area, ranges, LOW_FG_DARK_BG if dark else LOW_FG_LIGHT_BG)
        painter.restore()

    @staticmethod
    def _line_spans(layout, start: int, length: int):
        for i in range(layout.lineCount()):
            line = layout.lineAt(i)
            s = max(start, line.textStart())
            e = min(start + length, line.textStart() + line.textLength())
            if s < e:
                x1, x2 = sorted((_cursor_x(line, s), _cursor_x(line, e)))
                yield line, x1, x2

    def _paint_ranges(self, painter, layout, area: QRectF, found) -> None:
        """Bul/değiştir eşleşmelerinin zemini; şimdiki eşleşme daha koyu."""
        painter.setPen(Qt.PenStyle.NoPen)
        for start, length, is_current in found:
            painter.setBrush(FIND_CURRENT_BG if is_current else FIND_BG)
            for line, x1, x2 in self._line_spans(layout, start, length):
                painter.drawRect(QRectF(area.left() + x1, area.top() + line.y(), x2 - x1, line.height()))

    def _paint_waves(self, painter, layout, area: QRectF, ranges, color: QColor) -> None:
        """Emin olunmayan kelimelerin altına, yazım denetimindeki gibi dalgalı çizgi."""
        painter.setPen(QPen(color, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for start, length in ranges:
            for line, x1, x2 in self._line_spans(layout, start, length):
                y = area.top() + line.y() + line.ascent() + 2.0
                painter.drawPath(_wave(area.left() + x1, area.left() + x2, y))

    # --- Düzenleme ve ipuçları ---

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        for col, _text, font, _placeholder in self.blocks(index.row()):
            if col == index.column():
                editor.setFont(font)
        return editor

    def updateEditorGeometry(self, editor, option, index):
        rects = dict(self.block_rects(index.row(), option.rect))
        area = rects.get(index.column()) or next(iter(rects.values()))
        rect = area.adjusted(-8, -5, 8, 5).toRect()
        rect.setHeight(max(rect.height(), 58))
        editor.setGeometry(rect)
        editor.raise_()  # kısa satırda kutu ayrıntıların üstüne taşar

    def helpEvent(self, event, view, option, index):
        if event is None or event.type() != QEvent.Type.ToolTip or not index.isValid():
            return super().helpEvent(event, view, option, index)
        model = self.view.cue_model()
        row = index.row()
        if event.pos().x() < option.rect.left() + MARGIN_X + PAD_X + TIME_W:
            tips = [model.index(row, col).data(Qt.ItemDataRole.ToolTipRole) for col in (COL_NUM, COL_TEXT, COL_TRANS)]
        else:
            col = self.column_at(row, option.rect, event.pos())
            tips = [model.index(row, col).data(Qt.ItemDataRole.ToolTipRole)]
        tip = "\n".join(t for t in tips if t)
        if tip:
            QToolTip.showText(event.globalPos(), tip, view)
        else:
            QToolTip.hideText()
        return True


class CueListView(QListView):
    """Altyazı listesi; tablo görünümünün yerine geçer (aynı seçim ve gezinme işlevleri)."""

    seek_requested = Signal(float)

    def __init__(self, model: CueTableModel, parent=None):
        super().__init__(parent)
        # Qt, yapılandırma sırasında yerleşimi çağırabilir: durum önce kurulur.
        self._detail: QWidget | None = None
        self._detail_h = 0
        self._expanded = -1
        self._filter = ("all", "")
        self._reveal = False  # yerleşimden sonra açılan satır görünür alana getirilir
        self.setObjectName("CueList")
        self.setModel(model)
        self.setModelColumn(COL_NUM)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(24)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setUniformItemSizes(False)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.delegate = CueListDelegate(self)
        self.setItemDelegate(self.delegate)

        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(0)
        self._relayout_timer.timeout.connect(self._relayout)

        # Seçilen satır açılınca aşağıdakiler kayar: oynatma konumu bırakınca değil basınca değişir.
        self.pressed.connect(self._on_clicked)
        self.selectionModel().currentRowChanged.connect(self._on_current_row)
        model.dataChanged.connect(self._schedule)
        model.headerDataChanged.connect(self._schedule)
        model.modelReset.connect(self._on_structure)
        model.rowsInserted.connect(self._on_structure)
        model.rowsRemoved.connect(self._on_structure)

    def cue_model(self) -> CueTableModel:
        model = self.model()
        assert isinstance(model, CueTableModel)
        return model

    # --- Yerleşim ---

    def text_width(self) -> int:
        return max(80, self.viewport().width() - 2 * MARGIN_X - 2 * PAD_X - TIME_W - GAP)

    def _detail_span(self) -> tuple[int, int]:
        """Ayrıntıların karta göre soldan uzaklığı ve genişliği."""
        left, width = MARGIN_X + PAD_X, self.text_width()
        if width < DETAIL_W:
            return left, width + TIME_W + GAP
        return left + TIME_W + GAP, width

    def expanded_row(self) -> int:
        return self._expanded

    def detail_height(self) -> int:
        return self._detail_h

    def set_detail(self, widget: QWidget) -> None:
        """Seçili satırın altında gösterilecek ayrıntı bileşeni."""
        self._detail = widget
        widget.setParent(self.viewport())
        widget.installEventFilter(self)
        widget.hide()
        self._schedule()

    def _compute_detail_height(self) -> int:
        d = self._detail
        if d is None or self._expanded < 0:
            return 0
        width = self._detail_span()[1]
        height = d.heightForWidth(width) if d.hasHeightForWidth() else -1
        return max(height, d.minimumSizeHint().height())

    def _schedule(self, *_args) -> None:
        self._relayout_timer.start()

    def _relayout(self) -> None:
        self._detail_h = self._compute_detail_height()
        self._layout_keeping(self._expanded)
        if self._reveal:
            self._reveal = False
            model = self.model()
            if 0 <= self._expanded < model.rowCount() and not self.isRowHidden(self._expanded):
                super().scrollTo(model.index(self._expanded, COL_NUM), QAbstractItemView.ScrollHint.EnsureVisible)
                self._place_detail()

    def _layout_keeping(self, row: int) -> None:
        """Satırları yeniden yerleştirir; verilen satır ekranda yerinden oynamaz."""
        model = self.model()
        anchor = model.index(row, COL_NUM) if 0 <= row < model.rowCount() else None
        before = self.visualRect(anchor).top() if anchor is not None else None
        self.doItemsLayout()
        if anchor is not None and before is not None:
            after = self.visualRect(anchor).top()
            if after != before:
                bar = self.verticalScrollBar()
                bar.setValue(bar.value() + after - before)
        self._place_detail()

    def _place_detail(self) -> None:
        d = self._detail
        if d is None:
            return
        model = self.model()
        row = self._expanded
        if not (0 <= row < model.rowCount()) or self.isRowHidden(row) or self._detail_h <= 0:
            d.hide()
            return
        rect = self.visualRect(model.index(row, COL_NUM))
        if not rect.isValid() or rect.isEmpty():
            d.hide()
            return
        x, width = self._detail_span()
        y = rect.top() + rect.height() - SPACING // 2 - PAD_Y - self._detail_h
        d.setGeometry(rect.left() + x, y, width, self._detail_h)
        d.show()
        d.raise_()
        for editor in self.viewport().findChildren(QPlainTextEdit, options=Qt.FindChildOption.FindDirectChildrenOnly):
            editor.raise_()

    def doItemsLayout(self) -> None:
        super().doItemsLayout()
        self._place_detail()

    def updateGeometries(self) -> None:
        super().updateGeometries()
        self._place_detail()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self._place_detail()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._schedule()

    def eventFilter(self, obj, event) -> bool:
        if obj is self._detail and event.type() == QEvent.Type.LayoutRequest:
            self._schedule()
        return super().eventFilter(obj, event)

    def _on_current_row(self, current, _previous) -> None:
        old = self._expanded
        self._expanded = current.row() if current.isValid() else -1
        if old == self._expanded:
            return
        # Ayrıntılar, pencere bu sinyalle seçili satırı doldurduktan sonra ölçülür.
        self._reveal = True
        self._schedule()

    def _on_structure(self, *_args) -> None:
        self._apply_filter()
        self._schedule()

    # --- Diğer sütunlara giden indeksler satırın kartına eşlenir ---

    def _own(self, index):
        if index.isValid() and index.column() != self.modelColumn():
            return index.siblingAtColumn(self.modelColumn())
        return index

    def visualRect(self, index) -> QRect:
        return super().visualRect(self._own(index))

    def scrollTo(self, index, hint=QAbstractItemView.ScrollHint.EnsureVisible) -> None:
        super().scrollTo(self._own(index), hint)

    def setCurrentIndex(self, index) -> None:
        super().setCurrentIndex(self._own(index))

    def edit(self, index, trigger=None, event=None):
        model = self.cue_model()
        if model.locked:
            if trigger in (None, QAbstractItemView.EditTrigger.DoubleClicked,
                           QAbstractItemView.EditTrigger.EditKeyPressed):
                model.blocked.emit()
            return None if trigger is None else False
        if trigger is None:
            return super().edit(index)
        if index.isValid() and index.column() == self.modelColumn():
            index = index.siblingAtColumn(self._edit_column(index, event))
        return super().edit(index, trigger, event)

    def _edit_column(self, index, event) -> int:
        model = self.cue_model()
        has_trans = bool(model.lang) and bool(model.flags(model.index(index.row(), COL_TRANS))
                                               & Qt.ItemFlag.ItemIsEditable)
        if event is not None and hasattr(event, "position"):
            col = self.delegate.column_at(index.row(), self.visualRect(index), event.position().toPoint())
            return col if col == COL_TEXT or has_trans else COL_TEXT
        return COL_TRANS if has_trans else COL_TEXT

    # --- Seçim ve gezinme ---

    def _on_clicked(self, index) -> None:
        project = self.cue_model().project
        if project is not None and 0 <= index.row() < len(project.cues):
            self.seek_requested.emit(project.cues[index.row()].start)

    def selectRow(self, row: int) -> None:
        index = self.model().index(row, COL_NUM)
        flags = QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows
        self.selectionModel().setCurrentIndex(index, flags)

    def selected_rows(self) -> list[int]:
        return sorted({i.row() for i in self.selectionModel().selectedIndexes()})

    def goto_problem(self, forward: bool = True) -> bool:
        """Sonraki (ya da önceki) kontrol edilmesi gereken satıra gider; sona gelince başa döner."""
        rows = [r for r in self.cue_model().problem_rows() if not self.isRowHidden(r)]
        if not rows:
            return False
        current = self.currentIndex().row()
        if forward:
            target = next((r for r in rows if r > current), rows[0])
        else:
            target = next((r for r in reversed(rows) if r < current), rows[-1])
        index = self.cue_model().index(target, COL_NUM)
        self.selectRow(target)
        self.scrollTo(index, QAbstractItemView.ScrollHint.PositionAtCenter)
        self._on_clicked(index)
        return True

    def follow_time(self, seconds: float) -> None:
        """Oynatma sırasında o anki satırı seçili ve görünür tutar (düzenleme yokken)."""
        if self.state() == QAbstractItemView.State.EditingState:
            return
        row = self.cue_model().row_at_time(seconds)
        if row >= 0 and not self.isRowHidden(row) and row not in self.selected_rows():
            self.selectRow(row)
            self.scrollTo(self.cue_model().index(row, COL_NUM), QAbstractItemView.ScrollHint.EnsureVisible)

    # --- Süzgeç ---

    def is_untranslated(self, row: int) -> bool:
        model = self.cue_model()
        if not model.lang or model.project is None:
            return False
        return bool(model.project.cues[row].text.strip()) and not (model.index(row, COL_TRANS).data() or "").strip()

    def set_filter(self, mode: str, needle: str = "") -> None:
        """mode: "all" | "check" (kontrol bekleyen) | "untranslated"; needle: metinde aranacak yazı."""
        self._filter = (mode, needle.strip().casefold())
        self._apply_filter()

    def _apply_filter(self) -> None:
        model = self.cue_model()
        mode, needle = self._filter
        problems = set(model.problem_rows()) if mode == "check" else set()
        for row in range(model.rowCount()):
            visible = True
            if mode == "check":
                visible = row in problems
            elif mode == "untranslated":
                visible = self.is_untranslated(row)
            if visible and needle:
                text = f"{model.index(row, COL_TEXT).data() or ''}\n{model.index(row, COL_TRANS).data() or ''}"
                visible = needle in text.casefold()
            if self.isRowHidden(row) == visible:
                self.setRowHidden(row, not visible)
        self._schedule()
