"""Dalga formlu zaman çizelgesi: altyazı satırları bloklar halinde, kenarları sürüklenerek zamanlanır.

- Tıklama: o ana git; bloğa tıklama: satırı seç.
- Blok kenarını sürükleme: başlangıç/bitiş; bloğun gövdesini sürükleme: satırı kaydırma.
- Tekerlek: ileri/geri kaydırma; Ctrl+tekerlek: yakınlaştırma.
- Shift+sürükleme (boş yerde): aralık seçimi; sağ tık: "Bu aralığı yeniden çöz".
- Turuncu kesikli bölgeler: olası atlanmış konuşma (transkriptte kelime çıkmamış konuşma/yüksek ses).
- İnce mor çizgiler: sahne geçişleri. Sürüklenen kenar yakındaki geçişe yapışır (Alt basılıyken
  yapışmaz): giriş geçişin karesine, çıkış geçişten 2 kare önceye.
Komşu satırlarla çakışma olmaz; bir satır en az MIN_DURATION saniye sürer.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QThread, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollBar,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .. import config, languages, media
from ..models import Project
from ..segment import shot_in, shot_out
from . import theme
from .speakers import speaker_color

log = logging.getLogger(__name__)

MIN_DURATION = 0.2
EDGE_PX = 5  # kenar yakalama mesafesi
RULER_H = 18
MIN_SCALE, MAX_SCALE = 5.0, 1000.0  # piksel / saniye (uzun videolarda alt sınır: bkz. min_scale)
TINY_PX = 5  # bundan dar bloklar yazısız, düz dikdörtgen çizilir
ISSUE_COLOR = QColor(255, 167, 38)
SHOT_COLOR = QColor(171, 71, 188)  # sahne geçişi
SNAP_PX = 7  # sürüklenen kenarın geçişe yapışma mesafesi
LANE_H = 24  # orijinal ve çeviri izlerinin yüksekliği
LANE_GAP = 4
MIN_WAVE_H = 28
MAX_TRACKS = 4  # orijinal + en çok 3 çeviri dili


def _peaks_cache(media_path: Path) -> Path:
    stat = media_path.stat()
    key = hashlib.sha1(f"v2|{media_path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}".encode()).hexdigest()
    folder = config.cache_dir() / "dalga"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{key}.npy"


class PeaksLoader(QThread):
    """Dalga formunu arka planda çıkarır (önbellekten ya da ffmpeg ile)."""

    loaded = Signal(str, object)  # medya yolu, tepe dizisi (numpy)
    failed = Signal(str, str)  # medya yolu, neden

    def __init__(self, media_path: str, ffmpeg_path: str = "", parent=None):
        super().__init__(parent)
        self.media_path = media_path
        self.ffmpeg_path = ffmpeg_path

    def run(self) -> None:
        import numpy as np

        path = Path(self.media_path)
        try:
            cache = _peaks_cache(path)
            if cache.is_file():
                try:
                    peaks = np.load(cache)
                except (OSError, ValueError, EOFError) as exc:  # yarım kalmış önbellek: yeniden çıkarılır
                    log.warning("Dalga formu önbelleği bozuk (%s): %s", cache.name, exc)
                else:
                    self.loaded.emit(self.media_path, peaks)
                    return
            paths = media.find_ffmpeg(self.ffmpeg_path)
            peaks = media.waveform_peaks(path, paths, should_stop=self.isInterruptionRequested)
            if peaks is None:
                return
            self.loaded.emit(self.media_path, peaks)
            partial = cache.with_suffix(f".{os.getpid()}.npy")
            try:
                np.save(partial, peaks)
                os.replace(partial, cache)
            except OSError as exc:  # ör. disk dolu: dalga formu yine gösterilir, sonraki açılışta yeniden çıkarılır
                log.warning("Dalga formu önbelleğe yazılamadı (%s): %s", cache.name, exc)
                partial.unlink(missing_ok=True)
        except Exception as exc:  # dalga formu olmadan da çizelge çalışır
            log.warning("Dalga formu çıkarılamadı (%s): %s", path.name, exc)
            self.failed.emit(self.media_path, str(exc))


def _fmt(seconds: float, step: float) -> str:
    m, s = divmod(max(0.0, seconds), 60)
    h, m = divmod(int(m), 60)
    text = f"{int(s):02d}" if step >= 1 else f"{s:04.1f}"
    return f"{h}:{m:02d}:{text}" if h else f"{m}:{text}"


class Timeline(QWidget):
    seek_requested = Signal(float)
    cue_selected = Signal(int)
    timing_changed = Signal(int, float, float)  # satır, başlangıç, bitiş
    view_changed = Signal()
    retranscribe_requested = Signal(float, float)  # aralığı yeniden çöz
    split_requested = Signal(int, float)  # satırı bu andan böl
    insert_requested = Signal(float, object)  # bu ana boş satır ekle; istenen bitiş (yoksa None)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project: Project | None = None
        self.lang = ""  # ikinci satırda gösterilecek çeviri dili
        self.peaks = None
        self.wave_note = ""  # dalga formu yokken gösterilen not
        self.duration = 0.0
        self.position = 0.0
        self.current_row = -1
        self.marked: set[int] = set()
        self.suspects: list[tuple[float, float]] = []  # olası atlanmış konuşma
        self.faint_suspects: set[tuple[float, float]] = set()  # büyük olasılıkla müzik, efekt ya da kahkaha
        self.selection: tuple[float, float] | None = None  # Shift+sürükleme ile seçilen aralık
        self._selecting: float | None = None
        self.retranscribe_enabled = True
        self.start = 0.0  # sol kenardaki an (sn)
        self.scale = 80.0  # piksel / saniye
        self._drag: tuple[str, int, float, float, float] | None = None  # (tür, satır, x0, başlangıç, bitiş)
        self._preview: tuple[float, float] | None = None
        self._pressed_empty = False
        self.setMouseTracking(True)
        self.setMinimumHeight(130)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    # --- Veri ---

    def set_project(self, project: Project | None) -> None:
        self.project = project
        self.current_row = -1
        self._drag = self._preview = None
        self.update()
        self.view_changed.emit()

    def set_language(self, lang: str) -> None:
        self.lang = lang
        self.update()

    def set_peaks(self, peaks, note: str = "") -> None:
        self.peaks = peaks
        self.wave_note = note
        self.update()
        self.view_changed.emit()

    def set_duration(self, seconds: float) -> None:
        self.duration = max(0.0, seconds)
        self.view_changed.emit()

    def set_marked_rows(self, rows) -> None:
        self.marked = set(rows)
        self.update()

    def set_suspects(self, spans, faint=()) -> None:
        """faint: ses sınıflandırıcının konuşma saymadığı bölgeler (soluk çizilir)."""
        self.suspects = [(float(a), float(b)) for a, b in spans]
        self.faint_suspects = {(float(a), float(b)) for a, b in faint}
        self.update()

    def clear_selection(self) -> None:
        if self.selection is not None:
            self.selection = None
            self.update()

    def suspect_at(self, seconds: float) -> tuple[float, float] | None:
        slack = 4 / self.scale  # dar bölgeler de yakalansın
        return next(((a, b) for a, b in self.suspects if a - slack <= seconds <= b + slack), None)

    def total_duration(self) -> float:
        total = self.duration
        if self.peaks is not None:
            total = max(total, len(self.peaks) / media.PEAK_RATE)
        if self.project is not None and self.project.cues:
            total = max(total, self.project.cues[-1].end + 1.0)
        return total

    # --- Görünüm ---

    def visible_seconds(self) -> float:
        return max(1, self.width()) / self.scale

    def x_of(self, seconds: float) -> float:
        return (seconds - self.start) * self.scale

    def time_at(self, x: float) -> float:
        return self.start + x / self.scale

    def set_start(self, seconds: float) -> None:
        limit = max(0.0, self.total_duration() - self.visible_seconds() * 0.5)
        start = min(max(0.0, seconds), limit)
        if abs(start - self.start) > 1e-6:
            self.start = start
            self.update()
            self.view_changed.emit()

    def min_scale(self) -> float:
        """En uzak görünüm: uzun videoların da tamamı sığsın."""
        total = self.total_duration()
        return min(MIN_SCALE, max(1, self.width()) / total) if total > 0 else MIN_SCALE

    def zoom(self, factor: float, anchor_x: float | None = None) -> None:
        anchor_x = self.width() / 2 if anchor_x is None else anchor_x
        anchor = self.time_at(anchor_x)
        self.scale = min(MAX_SCALE, max(self.min_scale(), self.scale * factor))
        self.start = max(0.0, anchor - anchor_x / self.scale)
        self.set_start(self.start)
        self.update()
        self.view_changed.emit()

    def ensure_visible(self, seconds: float, margin: float = 0.1) -> None:
        visible = self.visible_seconds()
        if not (self.start <= seconds <= self.start + visible * (1 - margin)):
            self.set_start(seconds - visible * margin)

    def set_position(self, seconds: float, follow: bool = False) -> None:
        old = self.position
        self.position = seconds
        if follow and self._drag is None:
            self.ensure_visible(seconds)
        if abs(self.x_of(old) - self.x_of(seconds)) >= 1:
            self.update()

    def set_current_row(self, row: int, reveal: bool = True) -> None:
        self.current_row = row
        if reveal and self.project is not None and 0 <= row < len(self.project.cues):
            cue = self.project.cues[row]
            visible = self.visible_seconds()
            if cue.end > self.start + visible or cue.start < self.start:
                self.set_start(cue.start - visible * 0.2)
        self.update()

    # --- Çizim ---

    def _cue_times(self, row: int) -> tuple[float, float]:
        assert self.project is not None
        if self._drag is not None and self._drag[1] == row and self._preview is not None:
            return self._preview
        cue = self.project.cues[row]
        return cue.start, cue.end

    def _visible_rows(self):
        if self.project is None:
            return
        left, right = self.start, self.start + self.visible_seconds()
        for row, cue in enumerate(self.project.cues):
            start, end = self._cue_times(row)
            if end >= left and start <= right:
                yield row, start, end

    def _lanes(self) -> list[str]:
        """Blok izleri: "" orijinal, ardından çeviri dilleri (listede görünen dil önce)."""
        if self.project is None or not self.project.cues:
            return []
        langs = list(self.project.translations)
        if self.lang in langs:
            langs.remove(self.lang)
            langs.insert(0, self.lang)
        return [""] + langs[:MAX_TRACKS - 1]

    def lane_rects(self) -> tuple[QRectF, list[tuple[str, QRectF]]]:
        """Dalga formu alanı ve her iz için (dil, dikdörtgen); izler sığmazsa incelir."""
        w, h = self.width(), self.height()
        lanes = self._lanes()
        n = len(lanes)
        lane_h = LANE_H
        wave_h = h - RULER_H - 4 - n * (lane_h + LANE_GAP)
        if n and wave_h < MIN_WAVE_H:
            lane_h = max(12, (h - RULER_H - 4 - MIN_WAVE_H) // n - LANE_GAP)
            wave_h = h - RULER_H - 4 - n * (lane_h + LANE_GAP)
        wave = QRectF(0, RULER_H + 2, w, max(8, wave_h))
        rects = []
        y = wave.bottom() + LANE_GAP
        for lang in lanes:
            rects.append((lang, QRectF(0, y, w, lane_h)))
            y += lane_h + LANE_GAP
        return wave, rects

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        pal = self.palette()
        t = theme.tokens()
        base, text = pal.color(QPalette.ColorRole.Base), pal.color(QPalette.ColorRole.Text)
        accent = pal.color(QPalette.ColorRole.Highlight)
        w, h = self.width(), self.height()
        painter.fillRect(self.rect(), base)
        wave_area, lanes = self.lane_rects()
        full = QRectF(0, RULER_H, w, h - RULER_H)  # dalga + izler
        rows = list(self._visible_rows() or ())

        # Dalga alanında satır aralıkları (izler yoksa bloklar burada)
        for row, start, end in rows:
            x1, x2 = self.x_of(start), self.x_of(end)
            rect = QRectF(x1, wave_area.top(), max(1.0, x2 - x1), wave_area.height())
            speaker = self.project.cues[row].speaker if self.project is not None else None
            color = accent if speaker is None else speaker_color(speaker)
            fill = QColor(color)
            fill.setAlpha(70 if row == self.current_row else 18)
            painter.fillRect(rect, fill)
            if row in self.marked:
                painter.fillRect(QRectF(x1, wave_area.top(), rect.width(), 3), ISSUE_COLOR)

        # Olası atlanmış konuşma: kesikli turuncu çerçeve, taralı dolgu
        left, right = self.start, self.start + self.visible_seconds()
        for a, b in self.suspects:
            if b < left or a > right:
                continue
            x1, x2 = self.x_of(a), self.x_of(b)
            rect = QRectF(x1, wave_area.top() + 1, max(3.0, x2 - x1), wave_area.height() - 2)
            faint = (a, b) in self.faint_suspects
            color = QColor(ISSUE_COLOR)
            if faint:
                color.setAlpha(90)
            fill = QColor(ISSUE_COLOR)
            fill.setAlpha(20 if faint else 60)
            painter.fillRect(rect, QBrush(fill, Qt.BrushStyle.BDiagPattern))
            pen = QPen(color, 1, Qt.PenStyle.DotLine if faint else Qt.PenStyle.DashLine)
            painter.setPen(pen)
            painter.drawRect(rect)
            if rect.width() > 14:
                painter.drawText(rect.adjusted(3, 0, 0, -3), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, "?")

        # Dalga formu
        if self.peaks is not None and len(self.peaks):
            wave = QColor(t["muted"])
            wave.setAlpha(150)
            painter.setPen(QPen(wave, 1))
            mid, half = wave_area.center().y(), wave_area.height() / 2 - 2
            per_px = media.PEAK_RATE / self.scale  # piksel başına tepe sayısı
            first = int(self.start * media.PEAK_RATE)
            for x in range(w):
                i0 = first + int(x * per_px)
                i1 = max(i0 + 1, first + int((x + 1) * per_px))
                if i0 >= len(self.peaks):
                    break
                if i0 < 0:
                    continue
                peak = float(self.peaks[i0:i1].max())
                amp = math.sqrt(peak) * half  # kısık sesler de görünsün
                if amp >= 0.5:
                    painter.drawLine(QPointF(x + 0.5, mid - amp), QPointF(x + 0.5, mid + amp))
        elif self.wave_note:
            painter.setPen(QColor(text.red(), text.green(), text.blue(), 120))
            painter.drawText(wave_area.adjusted(8, 0, -8, -6), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight,
                             self.wave_note)

        # İzler: orijinal ve her çeviri dili ayrı şeritte bloklar
        if lanes:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            font = QFont(self.font())
            font.setPointSizeF(max(7.0, font.pointSizeF() - 0.5))
            painter.setFont(font)
            fm = QFontMetrics(font)
            primary = lanes[1][0] if len(lanes) > 1 and lanes[1][0] == self.lang else ""
            for k, (lang, lane) in enumerate(lanes):
                label_w = fm.horizontalAdvance(self._lane_label(lang)) + 16
                self._draw_lane(painter, fm, t, k, lang, lane, rows, lang == primary, label_w)
            for lang, lane in lanes:
                self._draw_lane_label(painter, fm, t, lang, lane)
            painter.setFont(self.font())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # Sahne geçişleri: ince çizgi, cetvelde küçük üçgen
        cuts = self.project.shot_changes if self.project is not None else []
        if cuts:
            import bisect

            line = QColor(SHOT_COLOR)
            line.setAlpha(150)
            painter.setPen(QPen(line, 1))
            lo, hi = bisect.bisect_left(cuts, left), bisect.bisect_right(cuts, right)
            if hi - lo <= w // 2:  # çok uzaklaşınca çizgiler yığılmasın
                for c in cuts[lo:hi]:
                    x = round(self.x_of(c)) + 0.5
                    painter.drawLine(QPointF(x, full.top()), QPointF(x, full.bottom()))
                    tri = QPainterPath()
                    tri.moveTo(x - 3, RULER_H - 5)
                    tri.lineTo(x + 3, RULER_H - 5)
                    tri.lineTo(x, RULER_H)
                    tri.closeSubpath()
                    painter.fillPath(tri, SHOT_COLOR)

        # Seçili aralık
        if self.selection is not None:
            a, b = self.selection
            sel = QColor(accent)
            sel.setAlpha(60)
            x1, x2 = self.x_of(a), self.x_of(b)
            painter.fillRect(QRectF(x1, full.top(), max(1.0, x2 - x1), full.height()), sel)
            painter.setPen(QPen(accent, 1))
            painter.drawLine(QPointF(x1, full.top()), QPointF(x1, full.bottom()))
            painter.drawLine(QPointF(x2, full.top()), QPointF(x2, full.bottom()))

        # İz yoksa (eski görünüm) satır yazıları dalga formunun üstünde
        if not lanes:
            fm = QFontMetrics(self.font())
            strip = QColor(base)
            strip.setAlpha(190)
            for row, start, end in rows:
                x1, x2 = self.x_of(start), self.x_of(end)
                rect = QRectF(x1 + 2, wave_area.top() + 4, x2 - x1 - 4, wave_area.height() - 8)
                if rect.width() > 24:
                    self._draw_cue_text(painter, fm, row, rect, text, strip)

        self._draw_ruler(painter, pal, w)

        # Oynatma çizgisi
        px = self.x_of(self.position)
        if 0 <= px <= w:
            head = QColor(t["danger"])
            painter.setPen(QPen(head, 1.5))
            painter.drawLine(QPointF(px, RULER_H - 6), QPointF(px, h))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            tri = QPainterPath()
            tri.moveTo(px - 5, RULER_H - 9)
            tri.lineTo(px + 5, RULER_H - 9)
            tri.lineTo(px, RULER_H - 2)
            tri.closeSubpath()
            painter.fillPath(tri, head)
        painter.end()

    def _lane_text(self, lang: str, row: int) -> str:
        assert self.project is not None
        if not lang:
            return self.project.cues[row].text
        track = self.project.translations.get(lang)
        if track is None or row >= len(track.texts):
            return ""
        return track.texts[row] or ""

    @staticmethod
    def _lane_label(lang: str) -> str:
        return languages.name_of(lang) if lang else "Orijinal"

    def _draw_lane(self, painter, fm, t, k, lang, lane, rows, primary, label_w=0) -> None:
        assert self.project is not None
        lane_color = QColor(t["lanes"][(k - 1) % len(t["lanes"])]) if lang else QColor(t["raised"])
        text_color = QColor(t["text"])
        drawn = -1  # uzak görünümde aynı piksele düşen satırlar bir kez çizilir
        for row, start, end in rows:
            x1, x2 = self.x_of(start), self.x_of(end)
            rect = QRectF(x1 + 1, lane.top(), max(2.0, x2 - x1 - 2), lane.height())
            body = self._lane_text(lang, row)
            current = row == self.current_row
            if x2 - x1 < TINY_PX:
                marked = row in self.marked
                if int(x1) == drawn and not (marked or current):
                    continue
                drawn = int(x1)
                if body or marked or current:
                    fill = QColor(ISSUE_COLOR if marked else t["accent"] if current else lane_color)
                    if lang and not (marked or current):
                        fill.setAlpha(90)
                    painter.fillRect(QRectF(x1, lane.top(), max(1.0, x2 - x1 - 0.5), lane.height()), fill)
                continue
            path = QPainterPath()
            path.addRoundedRect(rect, 5, 5)
            if lang:
                fill = QColor(lane_color)
                fill.setAlpha(255 if current and primary else 60)
            else:
                fill = QColor(t["selection"]) if current and not primary else QColor(lane_color)
            if lang and not body:
                pen = QPen(QColor(t["line2"]), 1, Qt.PenStyle.DashLine)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)
                continue
            painter.fillPath(path, fill)
            if row in self.marked:
                edge = QPen(ISSUE_COLOR, 1.5)
            elif current:
                edge = QPen(QColor(t["accent"] if not lang else lane_color.name()), 1.5)
            else:
                edge = QPen(QColor(t["line2"]) if not lang else Qt.PenStyle.NoPen)
            painter.setPen(edge)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
            speaker = self.project.cues[row].speaker
            if not lang and speaker is not None and rect.width() > 6:
                painter.fillRect(QRectF(rect.left() + 1, rect.top() + 3, 3, rect.height() - 6), speaker_color(speaker))
            left = max(rect.left() + 7, label_w)  # soldaki iz etiketinin altında kalmasın
            room = rect.right() - 5 - left
            if room > 12 and lane.height() >= fm.height():
                color = QColor(t["accent_text"]) if (lang and current and primary) else text_color
                painter.setPen(color)
                elided = fm.elidedText(" ".join(body.split()), Qt.TextElideMode.ElideRight, int(room))
                baseline = rect.top() + (rect.height() + fm.ascent() - fm.descent()) / 2
                painter.drawText(QPointF(left, baseline), elided)

    def _draw_lane_label(self, painter, fm, t, lang, lane) -> None:
        label = self._lane_label(lang)
        width = fm.horizontalAdvance(label) + 12
        rect = QRectF(2, lane.top() + 1, width, lane.height() - 2)
        bg = QColor(t["bg"])
        bg.setAlpha(240)
        path = QPainterPath()
        path.addRoundedRect(rect, 4, 4)
        painter.fillPath(path, bg)
        painter.setPen(QColor(t["muted"]))
        baseline = rect.top() + (rect.height() + fm.ascent() - fm.descent()) / 2
        painter.drawText(QPointF(rect.left() + 6, baseline), label)

    def _draw_cue_text(self, painter, fm, row, rect, text_color, strip) -> None:
        assert self.project is not None
        lines = [self.project.cues[row].text]
        track = self.project.translations.get(self.lang) if self.lang else None
        if track is not None and row < len(track.texts) and track.texts[row]:
            lines.append(track.texts[row])
        y = rect.top()
        for k, line in enumerate(lines):
            if y + fm.height() > rect.bottom():
                break
            elided = fm.elidedText(" ".join(line.split()), Qt.TextElideMode.ElideRight, int(rect.width() - 6))
            painter.fillRect(QRectF(rect.left(), y, fm.horizontalAdvance(elided) + 6, fm.height()), strip)
            color = QColor(text_color)
            if k:
                color.setAlpha(175)
            painter.setPen(color)
            painter.drawText(QPointF(rect.left() + 3, y + fm.ascent()), elided)
            y += fm.height() + 1

    def _draw_ruler(self, painter, pal, w) -> None:
        painter.fillRect(QRectF(0, 0, w, RULER_H), pal.color(QPalette.ColorRole.Base))
        painter.setPen(theme.color("muted"))
        # Etiketler arası en az ~80 piksel olacak adım
        steps = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)
        step = next((s for s in steps if s * self.scale >= 80), steps[-1])
        t = math.floor(self.start / step) * step
        end = self.start + self.visible_seconds()
        fm = QFontMetrics(self.font())
        while t <= end:
            x = self.x_of(t)
            painter.drawLine(QPointF(x, RULER_H - 6), QPointF(x, RULER_H))
            painter.drawText(QPointF(x + 3, fm.ascent()), _fmt(t, step))
            for k in range(1, 5):
                xs = self.x_of(t + step * k / 5)
                painter.drawLine(QPointF(xs, RULER_H - 3), QPointF(xs, RULER_H))
            t += step

    # --- Fare ---

    def _hit(self, x: float) -> tuple[str, int] | None:
        """Kenar ('start'/'end') ya da gövde ('move') üzerindeki satır."""
        best = None
        for row, start, end in self._visible_rows() or ():
            for kind, edge in (("start", start), ("end", end)):
                dist = abs(self.x_of(edge) - x)
                if dist <= EDGE_PX and (best is None or dist < best[0]):
                    best = (dist, kind, row)
        if best is not None:
            return best[1], best[2]
        for row, start, end in self._visible_rows() or ():
            if self.x_of(start) <= x <= self.x_of(end):
                return "move", row
        return None

    def _bounds(self, row: int) -> tuple[float, float]:
        assert self.project is not None
        cues = self.project.cues
        low = cues[row - 1].end if row > 0 else 0.0
        high = cues[row + 1].start if row + 1 < len(cues) else max(self.total_duration(), cues[row].end)
        return low, high

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = event.position().x()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and event.position().y() > RULER_H:
            self._selecting = max(0.0, self.time_at(x))
            self.selection = (self._selecting, self._selecting)
            self.update()
            return
        hit = self._hit(x) if event.position().y() > RULER_H else None
        if self.selection is not None and hit is None:
            self.clear_selection()
        if hit is None:
            self._pressed_empty = True
            self.seek_requested.emit(max(0.0, self.time_at(x)))
            return
        kind, row = hit
        cue = self.project.cues[row]
        self._drag = (kind, row, x, cue.start, cue.end)
        self._preview = (cue.start, cue.end)
        if row != self.current_row:
            self.current_row = row
            self.cue_selected.emit(row)
        self.update()

    def mouseMoveEvent(self, event) -> None:
        x = event.position().x()
        if self._selecting is not None:
            t = max(0.0, self.time_at(x))
            self.selection = (min(self._selecting, t), max(self._selecting, t))
            self.update()
            return
        if self._pressed_empty:
            self.seek_requested.emit(max(0.0, self.time_at(x)))
            return
        if self._drag is None:
            hit = self._hit(x) if event.position().y() > RULER_H else None
            shape = Qt.CursorShape.SizeHorCursor if hit and hit[0] != "move" else Qt.CursorShape.ArrowCursor
            self.setCursor(shape)
            span = self.suspect_at(self.time_at(x)) if hit is None else None
            if span is not None:
                note = ("Ses sınıflandırıcıya göre büyük olasılıkla müzik, efekt ya da kahkaha.\n"
                        if span in self.faint_suspects else "")
                QToolTip.showText(event.globalPosition().toPoint(),
                                  f"Olası atlanmış konuşma ({_fmt(span[0], 0.1)}–{_fmt(span[1], 0.1)}).\n{note}"
                                  "Dinleyin; konuşma varsa sağ tık → Bu aralığı yeniden çöz.", self)
            else:
                QToolTip.hideText()
            return
        kind, row, x0, start, end = self._drag
        delta = (x - x0) / self.scale
        low, high = self._bounds(row)
        snap = not event.modifiers() & Qt.KeyboardModifier.AltModifier
        if kind == "start":
            start = min(max(low, start + delta), end - MIN_DURATION)
            if snap:
                start = self._snap(start, "start", low, end - MIN_DURATION)
        elif kind == "end":
            end = max(min(high, end + delta), start + MIN_DURATION)
            if snap:
                end = self._snap(end, "end", start + MIN_DURATION, high)
        else:
            if abs(x - x0) < 3:
                return
            length = end - start
            start = min(max(low, start + delta), high - length)
            if snap:  # önce giriş, yapışmazsa çıkış geçişe yapışır
                snapped = self._snap(start, "start", low, high - length)
                if snapped == start:
                    snapped = self._snap(start + length, "end", low + length, high) - length
                start = snapped
            end = start + length
        self._preview = (round(start, 3), round(end, 3))
        self.update()

    def _snap(self, t: float, kind: str, low: float, high: float) -> float:
        """t'ye SNAP_PX içinde bir sahne geçişi varsa geçişe hizalanmış an (sınırlar içinde), yoksa t."""
        if self.project is None or not self.project.shot_changes:
            return t
        rate = self.project.frame_rate
        best, gap = t, SNAP_PX / self.scale
        for cut in self.project.shot_changes:
            if abs(cut - t) > gap + 0.2:
                continue
            target = shot_in(cut) if kind == "start" else shot_out(cut, rate)
            if abs(target - t) <= gap and low <= target <= high:
                best, gap = target, abs(target - t)
        return best

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self._selecting is not None:
            self._selecting = None
            if self.selection is not None and self.selection[1] - self.selection[0] < 0.2:
                self.clear_selection()
            return
        self._pressed_empty = False
        if self._drag is None:
            return
        kind, row, x0, start, end = self._drag
        preview = self._preview
        self._drag = self._preview = None
        if preview is not None and (abs(preview[0] - start) > 1e-3 or abs(preview[1] - end) > 1e-3):
            self.timing_changed.emit(row, preview[0], preview[1])
        elif kind == "move":
            self.seek_requested.emit(start)
        self.update()

    def range_at(self, x: float) -> tuple[tuple[float, float], str] | None:
        """Sağ tıkta yeniden çözülecek aralık: seçim, işaretli bölge ya da satır."""
        t = self.time_at(x)
        if self.selection is not None and self.selection[0] <= t <= self.selection[1]:
            return self.selection, "Seçili aralığı"
        span = self.suspect_at(t)
        if span is not None:
            return (max(0.0, span[0] - 0.3), span[1] + 0.3), "Bu olası atlanmış konuşmayı"
        hit = self._hit(x)
        if hit is not None and self.project is not None:
            cue = self.project.cues[hit[1]]
            return (cue.start, cue.end), "Bu satırı"
        return None

    def contextMenuEvent(self, event) -> None:
        if self.project is None:
            return
        found = self.range_at(event.pos().x())
        menu = QMenu(self)
        if found is not None:
            (a, b), what = found
            action = menu.addAction(f"{what} yeniden çöz ({_fmt(a, 0.1)}–{_fmt(b, 0.1)})")
            action.setEnabled(self.retranscribe_enabled)
            action.triggered.connect(lambda: self.retranscribe_requested.emit(a, b))
        else:
            hint = menu.addAction("Aralık seçmek için Shift ile sürükleyin")
            hint.setEnabled(False)
        hit = self._hit(event.pos().x())
        if hit is not None:
            row, t = hit[1], self.time_at(event.pos().x())
            menu.addAction(f"Satırı burada böl ({_fmt(t, 0.1)})", lambda: self.split_requested.emit(row, t))
        else:
            a, b = max(0.0, self.time_at(event.pos().x())), None
            span = self.selection if self.selection is not None and self.selection[0] <= a <= self.selection[1] \
                else self.suspect_at(a)
            if span is not None:
                a, b = span
            menu.addAction(f"Buraya satır ekle ({_fmt(a, 0.1)})", lambda: self.insert_requested.emit(a, b))
        if self.selection is not None:
            menu.addAction("Seçimi kaldır", self.clear_selection)
        menu.exec(event.globalPos())

    def wheelEvent(self, event) -> None:
        delta = event.angleDelta().y() or event.angleDelta().x()
        if not delta:
            return
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.25 if delta > 0 else 0.8, event.position().x())
        else:
            self.set_start(self.start - delta / 120 * self.visible_seconds() * 0.15)
        event.accept()


class TimelinePanel(QWidget):
    """Zaman çizelgesi + kaydırma çubuğu + yakınlaştırma düğmeleri."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.timeline = Timeline(self)
        self.scrollbar = QScrollBar(Qt.Orientation.Horizontal, self)
        self.scrollbar.valueChanged.connect(self._on_scroll)
        from . import icons

        # Üst araç çubuğu (Clipchamp gibi): solda düzenleme araçları, sağda yakınlaştırma
        self.toolbar = QHBoxLayout()
        self.toolbar.setContentsMargins(0, 0, 0, 0)
        self.toolbar.setSpacing(2)
        hint = QLabel("Kenarları sürükleyerek zamanlayın", self)
        hint.setProperty("muted", True)
        hint.setProperty("small", True)
        zoom_out, zoom_in, fit = QToolButton(self), QToolButton(self), QToolButton(self)
        for button, icon, tip in ((zoom_out, "minus", "Uzaklaştır (Ctrl+tekerlek)"),
                                  (zoom_in, "plus", "Yakınlaştır (Ctrl+tekerlek)"),
                                  (fit, "fit", "Tüm videoyu göster")):
            icons.set_icon(button, icon, size=16)
            button.setToolTip(tip)
            button.setAccessibleName(tip.split(" (")[0])
            button.setFixedSize(30, 30)
        zoom_out.clicked.connect(lambda: self.timeline.zoom(0.66))
        zoom_in.clicked.connect(lambda: self.timeline.zoom(1.5))
        fit.clicked.connect(self.fit_all)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 4)
        top.addLayout(self.toolbar)
        top.addStretch(1)
        top.addWidget(hint)
        top.addSpacing(8)
        for b in (zoom_out, zoom_in, fit):
            top.addWidget(b)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(top)
        layout.addWidget(self.timeline, 1)
        layout.addWidget(self.scrollbar)
        self.timeline.view_changed.connect(self._sync_scrollbar)
        self._syncing = False

    def add_tool(self, action, icon: str) -> QToolButton:
        """Bir eylemi simgeli araç düğmesi olarak ekler; etkinliği eylemi izler."""
        from . import icons

        button = QToolButton(self)
        icons.set_icon(button, icon, size=16)
        button.setFixedSize(30, 30)
        text = action.text()
        shortcut = action.shortcut().toString()
        button.setToolTip(f"{text} ({shortcut})" if shortcut else text)
        button.setAccessibleName(text)
        button.clicked.connect(action.trigger)
        button.setEnabled(action.isEnabled())
        action.changed.connect(lambda b=button, a=action: b.setEnabled(a.isEnabled()))
        self.toolbar.addWidget(button)
        return button

    def add_separator(self) -> None:
        line = QFrame(self)
        line.setFrameShape(QFrame.Shape.VLine)
        line.setObjectName("ToolSep")
        line.setFixedHeight(18)
        self.toolbar.addSpacing(4)
        self.toolbar.addWidget(line)
        self.toolbar.addSpacing(4)

    def fit_all(self) -> None:
        total = self.timeline.total_duration()
        if total > 0:
            self.timeline.scale = min(MAX_SCALE, max(self.timeline.min_scale(), self.timeline.width() / total))
            self.timeline.start = 0.0
            self.timeline.update()
            self._sync_scrollbar()

    def _sync_scrollbar(self) -> None:
        self._syncing = True
        total = self.timeline.total_duration()
        visible = self.timeline.visible_seconds()
        self.scrollbar.setRange(0, max(0, int((total - visible * 0.5) * 100)))
        self.scrollbar.setPageStep(max(1, int(visible * 100)))
        self.scrollbar.setValue(int(self.timeline.start * 100))
        self._syncing = False

    def _on_scroll(self, value: int) -> None:
        if not self._syncing:
            self.timeline.set_start(value / 100)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._sync_scrollbar()
