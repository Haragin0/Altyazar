"""Stüdyo teması: koyu ve açık renk takımları, Fusion paleti ve uygulama geneli stil sayfası.

Tema "system" iken Windows'un açık/koyu seçimi izlenir. Renkleri kendisi çizen bileşenler
(zaman çizelgesi, simgeler) ``tokens()`` ile o anki takımı alır.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

THEMES = {"dark": "Stüdyo (koyu)", "light": "Stüdyo (açık)", "system": "Sistemle aynı"}
DEFAULT_THEME = "dark"

_SCHEMES = {
    "system": Qt.ColorScheme.Unknown,  # Unknown: işletim sisteminin seçimini izle
    "light": Qt.ColorScheme.Light,
    "dark": Qt.ColorScheme.Dark,
}

DARK = {
    "bg": "#0C0E13", "surface": "#151821", "surface2": "#1A1E29", "raised": "#1E2436",
    "hover": "#262C40", "line": "#232838", "line2": "#2D3345", "text": "#EEF1F7", "muted": "#9AA3B5",
    "disabled": "#5C6478", "accent": "#8C9BFF", "accent_hover": "#A6B2FF", "accent_text": "#0C0E13",
    "selection": "#2A3052", "warn": "#FFB45C", "danger": "#FF6B81", "ok": "#5EE6C0", "video": "#05060A",
    "lanes": ["#8C9BFF", "#5EE6C0", "#FFB45C", "#FF7EB6"],
}
LIGHT = {
    "bg": "#F3F4F8", "surface": "#FFFFFF", "surface2": "#F7F8FB", "raised": "#EEF0F6",
    "hover": "#E4E7F0", "line": "#E1E4EC", "line2": "#CDD2DD", "text": "#151821", "muted": "#596173",
    "disabled": "#A0A6B4", "accent": "#4F5BD5", "accent_hover": "#3F4AC0", "accent_text": "#FFFFFF",
    "selection": "#DDE1FF", "warn": "#B86200", "danger": "#D93654", "ok": "#0F8A6A", "video": "#FFFFFF",
    "lanes": ["#4F5BD5", "#0F8A6A", "#B86200", "#C2397A"],
}

_mode: str | None = None  # uygulanan tema; None: hiç uygulanmadı (testler, Qt'nin kendi paleti)
_tokens: dict | None = None


def _system_is_dark() -> bool:
    app = QGuiApplication.instance()
    return app is not None and app.styleHints().colorScheme() == Qt.ColorScheme.Dark


def tokens() -> dict:
    """O anki renk takımı. Tema uygulanmadıysa etkin paletin açıklığına göre seçilir."""
    if _tokens is not None:
        return _tokens
    return DARK if is_dark() else LIGHT


def color(name: str) -> QColor:
    return QColor(tokens()[name])


def build_palette(t: dict) -> QPalette:
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: t["bg"], QPalette.ColorRole.WindowText: t["text"],
        QPalette.ColorRole.Base: t["surface"], QPalette.ColorRole.AlternateBase: t["surface2"],
        QPalette.ColorRole.Text: t["text"], QPalette.ColorRole.Button: t["raised"],
        QPalette.ColorRole.ButtonText: t["text"], QPalette.ColorRole.Highlight: t["accent"],
        QPalette.ColorRole.HighlightedText: t["accent_text"], QPalette.ColorRole.ToolTipBase: t["raised"],
        QPalette.ColorRole.ToolTipText: t["text"], QPalette.ColorRole.PlaceholderText: t["muted"],
        QPalette.ColorRole.Link: t["accent"], QPalette.ColorRole.LinkVisited: t["accent"],
        QPalette.ColorRole.BrightText: t["danger"], QPalette.ColorRole.Light: t["hover"],
        QPalette.ColorRole.Midlight: t["line2"], QPalette.ColorRole.Mid: t["line2"],
        QPalette.ColorRole.Dark: t["line"], QPalette.ColorRole.Shadow: "#000000",
    }
    for role, value in roles.items():
        pal.setColor(role, QColor(value))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(t["disabled"]))
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Highlight, QColor(t["line2"]))
    return pal


_SVG = '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24">{}</svg>'
_CHECK = ('<path d="M7 12.5l3.3 3.3L17.2 8.8" fill="none" stroke="{}" stroke-width="2.6" stroke-linecap="round" '
          'stroke-linejoin="round"/>')


def _indicator_svgs(t: dict) -> dict[str, str]:
    """Stil sayfasının resim dosyası istediği parçalar: oklar, işaret kutusu ve seçim düğmesi."""
    def arrow(d, color):
        return _SVG.format(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="2.2" '
                           'stroke-linecap="round" stroke-linejoin="round"/>')

    def box(fill, stroke, mark=None):
        inner = (f'<rect x="2.5" y="2.5" width="19" height="19" rx="5.5" fill="{fill}" stroke="{stroke}" '
                 'stroke-width="1.6"/>')
        return _SVG.format(inner + (_CHECK.format(mark) if mark else ""))

    def radio(fill, stroke, dot=None):
        inner = f'<circle cx="12" cy="12" r="9.5" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
        return _SVG.format(inner + (f'<circle cx="12" cy="12" r="4.5" fill="{dot}"/>' if dot else ""))

    return {
        "down_muted": arrow("M6 9l6 6 6-6", t["muted"]), "down_disabled": arrow("M6 9l6 6 6-6", t["disabled"]),
        "up_muted": arrow("M6 15l6-6 6 6", t["muted"]), "up_disabled": arrow("M6 15l6-6 6 6", t["disabled"]),
        "box": box(t["surface2"], t["muted"]), "box_hover": box(t["surface2"], t["accent"]),
        "box_on": box(t["accent"], t["accent"], t["accent_text"]),
        "box_off_disabled": box(t["surface"], t["line2"]),
        "box_on_disabled": box(t["line2"], t["line2"], t["disabled"]),
        "radio": radio(t["surface2"], t["muted"]), "radio_hover": radio(t["surface2"], t["accent"]),
        "radio_on": radio(t["surface2"], t["accent"], t["accent"]),
        "radio_off_disabled": radio(t["surface"], t["line2"]),
        "radio_on_disabled": radio(t["surface"], t["line2"], t["line2"]),
    }


def _arrow_files(t: dict) -> dict[str, str]:
    """Parçaları önbellek klasörüne yazar (içerik özetli adla; aynıysa yeniden yazılmaz)."""
    import hashlib

    from .. import config

    folder = config.cache_dir() / "tema"
    folder.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, text in _indicator_svgs(t).items():
        digest = hashlib.sha1(text.encode()).hexdigest()[:10]
        path = folder / f"{name}-{digest}.svg"
        if not path.is_file():
            path.write_text(text, encoding="utf-8")
        paths[name] = path.as_posix()
    return paths


def stylesheet(t: dict) -> str:
    try:
        a = _arrow_files(t)
    except OSError:  # oklar olmadan da çalışır (Fusion'un okları çizilmez, yalnızca görünüm eksik kalır)
        a = {}
    arrows = ""
    if a:
        arrows = f"""
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox::down-arrow {{ image: url("{a['down_muted']}"); width: 14px; height: 14px; }}
QComboBox::down-arrow:disabled {{ image: url("{a['down_disabled']}"); }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ border: none; width: 18px; background: transparent; }}
QAbstractSpinBox::up-arrow {{ image: url("{a['up_muted']}"); width: 11px; height: 11px; }}
QAbstractSpinBox::down-arrow {{ image: url("{a['down_muted']}"); width: 11px; height: 11px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image: url("{a['up_disabled']}"); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image: url("{a['down_disabled']}"); }}
QCheckBox::indicator, QAbstractItemView::indicator, QRadioButton::indicator {{ width: 17px; height: 17px; }}
QCheckBox::indicator:unchecked, QAbstractItemView::indicator:unchecked {{ image: url("{a['box']}"); }}
QCheckBox::indicator:unchecked:hover {{ image: url("{a['box_hover']}"); }}
QCheckBox::indicator:checked, QAbstractItemView::indicator:checked,
QCheckBox::indicator:indeterminate {{ image: url("{a['box_on']}"); }}
QCheckBox::indicator:unchecked:disabled {{ image: url("{a['box_off_disabled']}"); }}
QCheckBox::indicator:checked:disabled {{ image: url("{a['box_on_disabled']}"); }}
QRadioButton::indicator:unchecked {{ image: url("{a['radio']}"); }}
QRadioButton::indicator:unchecked:hover {{ image: url("{a['radio_hover']}"); }}
QRadioButton::indicator:checked {{ image: url("{a['radio_on']}"); }}
QRadioButton::indicator:unchecked:disabled {{ image: url("{a['radio_off_disabled']}"); }}
QRadioButton::indicator:checked:disabled {{ image: url("{a['radio_on_disabled']}"); }}
QCheckBox, QRadioButton {{ spacing: 8px; }}
"""
    split = QColor(t["accent"]).darker(125).name()
    return f"""
QMainWindow, QDialog, QWidget#Onboarding {{ background: {t['bg']}; }}
QToolTip {{ background: {t['raised']}; color: {t['text']}; border: 1px solid {t['line2']};
    border-radius: 6px; padding: 5px 8px; }}
QLabel[muted="true"] {{ color: {t['muted']}; }}
QLabel#PageTitle {{ font-size: 16pt; font-weight: 700; }}
QLabel#SectionTitle {{ font-size: 11pt; font-weight: 700; }}
QLabel#OnboardingTitle {{ font-size: 20pt; font-weight: 700; }}
QLabel#OnboardingSubtitle {{ font-size: 10.5pt; }}
QLabel#OptionTitle {{ font-size: 10.5pt; font-weight: 600; }}
QLabel#OptionBadge {{ background: {t['selection']}; color: {t['text']}; border-radius: 8px; padding: 2px 8px;
    font-size: 8pt; font-weight: 600; }}
QFrame#OnboardingRail {{ background: {t['surface']}; border: none; border-right: 1px solid {t['line']}; }}
QFrame#OnboardingFooter {{ background: {t['bg']}; border: none; border-top: 1px solid {t['line']}; }}
QLabel#Eyebrow {{ color: {t['muted']}; font-size: 8pt; }}

QFrame#NavRail {{ background: {t['bg']}; border: none; border-right: 1px solid {t['line']}; }}
QToolButton#RailButton {{ border: none; border-radius: 12px; background: transparent; }}
QToolButton#RailButton:hover {{ background: {t['surface2']}; }}
QToolButton#RailButton:checked {{ background: {t['raised']}; }}
QFrame#Card, QFrame#StepBar {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 16px; }}
QFrame#VideoCard {{ background: {t['video']}; border: 1px solid {t['line']}; border-radius: 16px; }}
QFrame#PropRail {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 16px; }}
QToolButton#PropButton {{ border: 1px solid transparent; border-radius: 12px; padding: 6px 2px 4px 2px;
    color: {t['muted']}; font-size: 8pt; }}
QToolButton#PropButton:hover {{ background: {t['surface2']}; color: {t['text']}; border-color: {t['line']}; }}
QToolButton#PropButton:pressed {{ background: {t['raised']}; }}
QToolButton#IconOnly {{ border: none; background: transparent; padding: 0; }}
QToolButton#MenuTool {{ padding: 2px; }}
QToolButton#MenuTool::menu-indicator {{ image: none; width: 0; }}
QFrame#ToolSep {{ color: {t['line2']}; }}
QPushButton#PlayButton {{ background: {t['accent']}; border: 1px solid {t['accent']}; border-radius: 23px;
    padding: 0; min-width: 44px; max-width: 44px; min-height: 44px; max-height: 44px; }}
QPushButton#PlayButton:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QLabel#TimeLabel {{ color: {t['muted']}; }}
QSlider#SeekBar::groove:horizontal {{ height: 4px; background: {t['line2']}; border-radius: 2px; }}
QSlider#SeekBar::sub-page:horizontal {{ background: {t['accent']}; border-radius: 2px; }}
QSlider#SeekBar::handle:horizontal {{ background: {t['text']}; width: 12px; height: 12px; margin: -4px 0;
    border-radius: 6px; }}

QPushButton {{ background: {t['raised']}; color: {t['text']}; border: 1px solid {t['line2']};
    border-radius: 9px; padding: 6px 14px; min-height: 20px; }}
QPushButton:hover {{ background: {t['hover']}; }}
QPushButton:pressed {{ background: {t['line']}; }}
QPushButton:checked {{ background: {t['selection']}; border-color: {t['accent']}; }}
QPushButton:disabled {{ color: {t['disabled']}; background: {t['surface']}; border-color: {t['line']}; }}
QPushButton:default {{ border-color: {t['accent']}; }}
QPushButton#Primary {{ background: {t['accent']}; color: {t['accent_text']}; border: 1px solid {t['accent']};
    font-weight: 600; }}
QPushButton#Primary:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']}; }}
QPushButton#Primary:disabled {{ background: {t['line2']}; color: {t['disabled']}; border-color: {t['line2']}; }}
QPushButton#Link {{ background: transparent; border: 1px solid transparent; color: {t['muted']};
    padding: 5px 10px; }}
QPushButton#Link:hover {{ background: {t['surface2']}; color: {t['text']}; border-color: {t['line']}; }}
QListWidget#RecentGrid {{ background: transparent; border: none; padding: 0; outline: 0; }}
QListWidget#RecentGrid::item {{ color: {t['text']}; border-radius: 14px; padding: 8px 6px 6px 6px; margin: 0 8px 8px 0; }}
QListWidget#RecentGrid::item:hover {{ background: {t['surface2']}; }}
QListWidget#RecentGrid::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
QPushButton#Primary[big="true"] {{ padding: 9px 22px; font-size: 11pt; }}
QFrame#Dialog {{ background: {t['bg']}; border: 1px solid {t['line2']}; border-radius: 20px; }}
QPushButton#Disclosure {{ background: transparent; border: 1px solid transparent; color: {t['muted']};
    padding: 6px 10px; font-weight: 600; }}
QPushButton#Disclosure:hover {{ background: {t['surface2']}; color: {t['text']}; border-color: {t['line']}; }}
QPushButton#Disclosure:checked {{ color: {t['text']}; }}
QLabel#StepNum {{ background: {t['raised']}; color: {t['accent']}; border: 1px solid {t['line2']};
    border-radius: 12px; font-weight: 700; }}
QPushButton#Step {{ background: transparent; border: 1px solid transparent; padding: 6px 12px; }}
QPushButton#Step:hover {{ background: {t['surface2']}; border-color: {t['line2']}; }}
QPushButton#Step:disabled {{ background: transparent; border-color: transparent; }}
QToolButton {{ background: transparent; color: {t['text']}; border: 1px solid transparent; border-radius: 8px;
    padding: 4px 6px; }}
QToolButton:hover {{ background: {t['surface2']}; border-color: {t['line2']}; }}
QToolButton:checked {{ background: {t['selection']}; }}
QToolButton:disabled {{ color: {t['disabled']}; }}
QPushButton#Primary[split="true"] {{ border-top-right-radius: 0; border-bottom-right-radius: 0; padding: 7px 16px; }}
QToolButton#PrimaryMenu {{ background: {t['accent']}; border: 1px solid {t['accent']}; border-left-color: {split};
    border-radius: 9px; border-top-left-radius: 0; border-bottom-left-radius: 0; padding: 0 9px; }}
QToolButton#PrimaryMenu:hover {{ background: {t['accent_hover']}; border-color: {t['accent_hover']};
    border-left-color: {split}; }}
QToolButton#PrimaryMenu:disabled {{ background: {t['line2']}; border-color: {t['line2']}; }}
QToolButton#PrimaryMenu::menu-indicator, QToolButton#Outline::menu-indicator {{ image: none; width: 0; }}
QPushButton#Outline, QToolButton#Outline {{ background: transparent; border: 1px solid {t['line2']};
    border-radius: 10px; }}
QPushButton#Outline {{ padding: 7px 14px; font-weight: 600; }}
QPushButton#Outline:hover, QToolButton#Outline:hover {{ background: {t['surface2']}; }}
QPushButton#StatusPill {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 15px;
    padding: 6px 14px; }}
QPushButton#StatusPill:hover {{ background: {t['surface2']}; border-color: {t['line2']}; }}
QFrame#JobPill {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 16px; }}
QPushButton#Chip {{ background: transparent; color: {t['muted']}; border: 1px solid {t['line2']};
    border-radius: 13px; padding: 4px 12px; min-height: 16px; }}
QPushButton#Chip:hover {{ color: {t['text']}; background: {t['surface2']}; }}
QPushButton#Chip:checked {{ background: {t['selection']}; border-color: {t['selection']}; color: {t['text']};
    font-weight: 600; }}
QPushButton[mini="true"] {{ background: transparent; padding: 3px 10px; border-radius: 7px; min-height: 18px; }}
QPushButton[mini="true"]:hover {{ background: {t['hover']}; }}
QPushButton[mini="true"]:disabled {{ background: transparent; }}
QLabel[small="true"] {{ font-size: 8pt; }}
QLabel[warn="true"] {{ color: {t['warn']}; }}

QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, QComboBox {{ background: {t['surface2']};
    color: {t['text']}; border: 1px solid {t['line2']}; border-radius: 8px; padding: 5px 8px;
    selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QAbstractSpinBox:focus, QComboBox:focus {{
    border-color: {t['accent']}; }}
QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{ color: {t['disabled']};
    background: {t['surface']}; border-color: {t['line']}; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; border: 1px solid {t['line2']}; padding: 4px;
    selection-background-color: {t['selection']}; selection-color: {t['text']}; outline: none; }}
{arrows}
QGroupBox {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 14px;
    margin-top: 20px; padding: 8px 10px 10px 10px; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 10px; top: 2px;
    padding: 0 4px; color: {t['muted']}; }}

QTabWidget::pane {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 14px; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; border: none; border-bottom: 2px solid transparent;
    padding: 7px 14px; margin-right: 2px; }}
QTabBar::tab:hover {{ color: {t['text']}; }}
QTabBar::tab:selected {{ color: {t['text']}; border-bottom-color: {t['accent']}; }}

QTableView, QListView, QTreeView {{ background: {t['surface']}; alternate-background-color: {t['surface2']};
    color: {t['text']}; border: 1px solid {t['line']}; border-radius: 12px; gridline-color: {t['line']};
    selection-background-color: {t['selection']}; selection-color: {t['text']}; outline: none; }}
QTabWidget::pane QTableView, QTabWidget::pane QPlainTextEdit {{ border: none; }}
QListView#CueList {{ background: transparent; border: none; }}
QFrame#RowDetail {{ background: transparent; border: none; }}
QFrame#Sheet {{ background: {t['surface']}; border: none; border-left: 1px solid {t['line2']}; }}
QTabWidget#SheetTabs::pane {{ background: transparent; border: none; }}
QTabWidget#SheetTabs QTabBar::tab {{ border: none; border-radius: 9px; padding: 8px 20px; margin: 0 4px 0 0;
    color: {t['muted']}; background: {t['bg']}; font-weight: 600; }}
QTabWidget#SheetTabs QTabBar::tab:hover {{ color: {t['text']}; }}
QTabWidget#SheetTabs QTabBar::tab:selected {{ background: {t['selection']}; color: {t['text']}; }}
QListWidget#RecentList {{ padding: 6px; }}
QListWidget#RecentList::item {{ padding: 8px 10px; border-radius: 8px; }}
QListWidget#RecentList::item:hover {{ background: {t['surface2']}; }}
QListWidget#RecentList::item:selected {{ background: {t['selection']}; color: {t['text']}; }}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {t['surface']}; color: {t['muted']}; border: none;
    border-bottom: 1px solid {t['line']}; border-right: 1px solid {t['line']}; padding: 6px 8px; }}
QTableCornerButton::section {{ background: {t['surface']}; border: none; }}

QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget#PanelBody {{ background: transparent; }}
QFrame#SettingsGroup {{ background: {t['surface']}; border: 1px solid {t['line']}; border-radius: 14px; }}
QFrame#SettingsGroup QWidget#SettingRow, QFrame#SettingsGroup > QWidget {{ background: transparent; }}
QLabel#GroupTitle {{ font-weight: 600; color: {t['text']}; }}
QFrame#RowSep {{ background: {t['line']}; border: none; margin: 0 10px; }}
QListWidget#LangList {{ background: {t['surface2']}; border: 1px solid {t['line']}; border-radius: 10px; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 2px; }}
QScrollBar::handle {{ background: {t['line2']}; border-radius: 4px; }}
QScrollBar::handle:hover {{ background: {t['muted']}; }}
QScrollBar::handle:vertical {{ min-height: 28px; }}
QScrollBar::handle:horizontal {{ min-width: 28px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; }}
QSplitter::handle:vertical {{ height: 10px; }}

QProgressBar {{ background: {t['line']}; border: none; border-radius: 3px; max-height: 6px; min-height: 6px; }}
QProgressBar::chunk {{ background: {t['accent']}; border-radius: 3px; }}

QMenuBar {{ background: {t['bg']}; color: {t['text']}; padding: 2px 6px; }}
QMenuBar::item {{ background: transparent; padding: 5px 10px; border-radius: 6px; }}
QMenuBar::item:selected {{ background: {t['surface2']}; }}
QMenu {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['line2']}; padding: 6px; }}
QMenu::item {{ padding: 6px 26px 6px 26px; border-radius: 6px; }}
QMenu::item:selected {{ background: {t['raised']}; }}
QMenu::item:disabled {{ color: {t['disabled']}; }}
QMenu::separator {{ height: 1px; background: {t['line']}; margin: 5px 8px; }}
QStatusBar {{ background: {t['bg']}; color: {t['muted']}; }}
"""


def resolve(mode: str) -> dict:
    if mode == "dark":
        return DARK
    if mode == "light":
        return LIGHT
    return DARK if _system_is_dark() else LIGHT


FONT_FAMILY = "Inter"
_font_ready: bool | None = None


def install_fonts() -> bool:
    """Uygulamayla gelen Inter fontunu yükler ve uygulama fontu yapar (bir kez).

    Font dosyaları bulunamazsa ya da yüklenemezse sistem fontu kalır.
    """
    global _font_ready
    app = QGuiApplication.instance()
    if app is None:
        return False
    if _font_ready is None:
        from pathlib import Path

        from PySide6.QtGui import QFontDatabase

        folder = Path(__file__).with_name("fonts")
        ids = [QFontDatabase.addApplicationFont(str(path)) for path in sorted(folder.glob("Inter*.ttf"))]
        _font_ready = any(i >= 0 for i in ids) and FONT_FAMILY in QFontDatabase.families()
    if _font_ready:
        font = app.font()
        if font.family() != FONT_FAMILY:
            font.setFamily(FONT_FAMILY)
            font.setHintingPreference(font.HintingPreference.PreferNoHinting)
            app.setFont(font)
    return bool(_font_ready)


def apply_theme(mode: str) -> None:
    """Temayı uygular: font, renk düzeni ipucu, Fusion, palet ve stil sayfası."""
    global _mode, _tokens
    app = QGuiApplication.instance()
    if app is None:
        return
    install_fonts()
    if mode not in THEMES:
        mode = "system"
    app.styleHints().setColorScheme(_SCHEMES[mode])
    _mode = mode
    _tokens = resolve(mode)
    from PySide6.QtWidgets import QApplication

    if isinstance(app, QApplication):
        # Stil sayfası varken app.style() bir vekil döndürür (adı "fusion" değildir) ve stil sayfası açıkken
        # stili değiştirmek Qt'yi çökertir: Fusion yalnızca stil sayfası yokken kurulur.
        if not app.styleSheet() and app.style().name().lower() != "fusion":
            app.setStyle("Fusion")
        app.setPalette(build_palette(_tokens))
        app.setStyleSheet(stylesheet(_tokens))
    refresh_themed_widgets()


def reset_theme() -> None:
    """Uygulanan temayı kaldırır (testler için)."""
    global _mode, _tokens
    _mode = _tokens = None
    app = QGuiApplication.instance()
    if app is None:
        return
    from PySide6.QtWidgets import QApplication

    app.styleHints().unsetColorScheme()
    if isinstance(app, QApplication):
        app.setStyleSheet("")
        app.setPalette(app.style().standardPalette())


_watching = False


def refresh_themed_widgets() -> None:
    """Renklerini kendisi hesaplayan bileşenleri (``_restyle``) yeniden renklendirir.

    Stil sayfası olan bileşenler palet değişikliği olayını güvenilir biçimde almadığı için tema
    değişimi doğrudan dinlenir.
    """
    from PySide6.QtWidgets import QApplication

    from . import icons

    for widget in QApplication.allWidgets():
        restyle = getattr(widget, "_restyle", None)
        if callable(restyle):
            restyle()
        elif widget.styleSheet():
            widget.style().unpolish(widget)
            widget.style().polish(widget)
        icons.refresh(widget)
        widget.update()


def _on_scheme_changed() -> None:
    if _mode == "system":
        apply_theme("system")  # Windows'ta açık/koyu değişti: takımı yeniden seç
    else:
        refresh_themed_widgets()


def watch_theme() -> None:
    """Tema değişince (elle ya da Windows ayarından) bileşenleri yeniler. Bir kez bağlanır."""
    global _watching
    app = QGuiApplication.instance()
    if app is None or _watching:
        return
    from PySide6.QtCore import QTimer

    # Palet, sinyalden hemen sonra güncellenir; bir tur bekle.
    app.styleHints().colorSchemeChanged.connect(lambda _scheme: QTimer.singleShot(50, _on_scheme_changed))
    _watching = True


def is_dark(palette: QPalette | None = None) -> bool:
    """Etkin palet koyu mu? (Pencere rengi açıklığına göre; tema 'sistem' iken de doğru sonuç verir.)"""
    if palette is None:
        palette = QGuiApplication.palette()
    return palette.color(QPalette.ColorRole.Window).lightness() < 128
