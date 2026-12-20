"""Çizgi simgeler (SVG): temanın renkleriyle çizilir, tema değişince yenilenir.

``set_icon(button, "play")`` düğmeye simgeyi koyar ve adını düğmede saklar; ``theme.refresh_themed_widgets``
her bileşen için ``refresh`` çağırarak simgeyi yeni renklerle yeniden üretir.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

# 24×24 çizim alanında yollar (stroke). Birden çok parça boşlukla değil ayrı öğe olarak verilir.
PATHS: dict[str, list[str]] = {
    "home": ["M4 11l8-7 8 7v9H4z"],
    "editor": ['<rect x="3" y="5" width="18" height="14" rx="3"/>', "M7 14h6M15 14h2"],
    "queue": ["M4 6h16M4 12h16M4 18h10"],
    "book": ["M5 4h11a3 3 0 013 3v13H8a3 3 0 01-3-3z", "M5 17a3 3 0 013-3h11"],
    "sliders": ["M4 7h10M18 7h2M4 17h4M12 17h8", '<circle cx="16" cy="7" r="2"/>', '<circle cx="10" cy="17" r="2"/>'],
    "gear": ['<circle cx="12" cy="12" r="3"/>',
             "M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M5.6 18.4l2.1-2.1M16.3 7.7l2.1-2.1"],
    "search": ['<circle cx="11" cy="11" r="7"/>', "M20 20l-4-4"],
    "folder": ["M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"],
    "download": ["M12 4v11M7 10l5 5 5-5", "M5 20h14"],
    "upload": ["M12 16V4M7 9l5-5 5 5", "M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2"],
    "bolt": ["M13 3L5 14h6l-1 7 8-11h-6l1-7z"],
    "eye": ["M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z", '<circle cx="12" cy="12" r="3"/>'],
    "wave": ["M3 12h2M7 8v8M11 5v14M15 9v6M19 11v2"],
    "translate": ["M4 5h9M8.5 3v2M6 5c0 4 3 7 6 8M11 5c-1 4-4 7-7 8", "M13 21l4-9 4 9M14.5 18h5"],
    "export": ["M12 3v12M7 8l5-5 5 5", "M5 13v6a2 2 0 002 2h10a2 2 0 002-2v-6"],
    "play": ["M7 4l13 8-13 8z"],
    "pause": ["M7 4v16M17 4v16"],
    "x": ["M6 6l12 12M18 6L6 18"],
    "chevron": ["M6 9l6 6 6-6"],
    "more": ['<circle cx="5" cy="12" r="1.2"/>', '<circle cx="12" cy="12" r="1.2"/>',
             '<circle cx="19" cy="12" r="1.2"/>'],
    "dot": ['<circle cx="12" cy="12" r="3.5" stroke-width="9"/>'],
    "log": ["M6 3h9l4 4v14H6z", "M9 11h7M9 15h7M9 7h3"],
    "film": ['<rect x="3" y="4" width="18" height="16" rx="3"/>', "M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"],
    "plus": ["M12 5v14M5 12h14"],
    "minus": ["M5 12h14"],
    "back5": ["M4 12a8 8 0 108-8H8", "M10 1.5L7 4l3 2.5"],
    "fwd5": ["M20 12a8 8 0 11-8-8h4", "M14 1.5L17 4l-3 2.5"],
    "undo": ["M9 14L4 9l5-5", "M4 9h10a6 6 0 010 12h-3"],
    "redo": ["M15 14l5-5-5-5", "M20 9H10a6 6 0 000 12h3"],
    "scissors": ['<circle cx="6" cy="6" r="3"/>', '<circle cx="6" cy="18" r="3"/>', "M8.1 8.1L20 20M8.1 15.9L20 4"],
    "addline": ["M4 7h16M4 12h8M4 17h6", "M17 12v8M13 16h8"],
    "volume": ["M4 9.5v5h3.5L12 19V5L7.5 9.5z", "M15.5 9a4 4 0 010 6M18 6.5a8 8 0 010 11"],
    "mute": ["M4 9.5v5h3.5L12 19V5L7.5 9.5z", "M16 9.5l5 5M21 9.5l-5 5"],
    "repeat": ["M17 2.5L20.5 6 17 9.5", "M4 11V9a3 3 0 013-3h13.5", "M7 21.5L3.5 18 7 14.5",
               "M20 13v2a3 3 0 01-3 3H3.5"],
    "trash": ["M4 7h16M10 11v6M14 11v6", "M6 7l1 13h10l1-13M9 7V4h6v3"],
    "merge": ["M7 4v6a4 4 0 004 4h6", "M14 11l3 3-3 3", "M7 20v-4"],
    "fit": ["M4 9V5h4M20 9V5h-4M4 15v4h4M20 15v4h-4"],
    "palette": ["M12 3a9 9 0 100 18c1.5 0 2-1 2-2s-1-1.5-1-2.5 1-1.5 2-1.5h2a4 4 0 004-4c0-4.4-4-8-9-8z",
                '<circle cx="7.5" cy="11" r="1"/>', '<circle cx="10.5" cy="7" r="1"/>',
                '<circle cx="15.5" cy="7.5" r="1"/>'],
    "check": ["M5 12.5l4.5 4.5L19 7"],
    "globe": ['<circle cx="12" cy="12" r="9"/>', "M3 12h18M12 3c3 3.2 3 14.8 0 18M12 3c-3 3.2-3 14.8 0 18"],
    "chat": ["M4 5h16v11H9l-5 4z"],
    "monitor": ['<rect x="3" y="4" width="18" height="12" rx="2"/>', "M9 20h6M12 16v4"],
    "star": ["M12 3.5l2.6 5.4 5.9.8-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.8z"],
    "phone": ['<rect x="7" y="2.5" width="10" height="19" rx="2.5"/>', "M11 18.5h2"],
    "file": ["M6 3h8l4 4v14H6z", "M14 3v4h4", "M9 13h6M9 17h4"],
    "layers": ["M12 3l9 5-9 5-9-5z", "M3 13l9 5 9-5"],
    "flame": ["M12 3c1 3.5 5 5.5 5 10a5 5 0 01-10 0c0-2.5 1.5-4 2.5-5 .3 2 1.2 3 2.5 3.5-.5-3 .2-6 0-8.5z"],
}

_SIZES = (16, 20, 24, 32)


def svg(name: str, color: str, width: float = 1.8) -> str:
    parts = []
    for p in PATHS[name]:
        parts.append(p if p.startswith("<") else f'<path d="{p}"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">'
            + "".join(parts) + "</svg>")


def pixmap(name: str, color: str, size: int = 20, ratio: float = 2.0) -> QPixmap:
    from PySide6.QtSvg import QSvgRenderer

    renderer = QSvgRenderer(QByteArray(svg(name, color).encode()))
    px = QPixmap(int(size * ratio), int(size * ratio))
    px.fill(Qt.GlobalColor.transparent)
    painter = QPainter(px)
    renderer.render(painter, QRectF(0, 0, px.width(), px.height()))
    painter.end()
    px.setDevicePixelRatio(ratio)
    return px


def make(name: str, color: str | QColor, on_color: str | QColor | None = None,
         disabled: str | QColor | None = None) -> QIcon:
    """Simge: normal renk, işaretliyken (On) ve devre dışıyken ayrı renkler."""
    def hex_of(c):
        return c.name() if isinstance(c, QColor) else c

    icon = QIcon()
    for size in _SIZES:
        icon.addPixmap(pixmap(name, hex_of(color), size), QIcon.Mode.Normal, QIcon.State.Off)
        if on_color is not None:
            icon.addPixmap(pixmap(name, hex_of(on_color), size), QIcon.Mode.Normal, QIcon.State.On)
            icon.addPixmap(pixmap(name, hex_of(on_color), size), QIcon.Mode.Active, QIcon.State.Off)
            icon.addPixmap(pixmap(name, hex_of(on_color), size), QIcon.Mode.Active, QIcon.State.On)
        if disabled is not None:
            icon.addPixmap(pixmap(name, hex_of(disabled), size), QIcon.Mode.Disabled, QIcon.State.Off)
    return icon


def _icon_for(name: str, role: str) -> QIcon:
    from .theme import tokens

    t = tokens()
    if role == "rail":  # sol şerit: soluk, üstüne gelince ya da seçiliyken parlak
        return make(name, t["muted"], on_color=t["text"], disabled=t["disabled"])
    if role == "primary":
        return make(name, t["accent_text"], disabled=t["disabled"])
    if role == "warn":
        return make(name, t["warn"], disabled=t["disabled"])
    if role == "muted":
        return make(name, t["muted"], disabled=t["disabled"])
    return make(name, t["text"], disabled=t["disabled"])


def set_icon(button, name: str, role: str = "text", size: int = 18) -> None:
    """Düğmeye (QAbstractButton) simge koyar; tema değişiminde ``refresh`` ile yenilenir."""
    button.setProperty("iconName", name)
    button.setProperty("iconRole", role)
    button.setIcon(_icon_for(name, role))
    button.setIconSize(QSize(size, size))


def refresh(widget) -> None:
    name = widget.property("iconName")
    if name and hasattr(widget, "setIcon"):
        widget.setIcon(_icon_for(str(name), str(widget.property("iconRole") or "text")))


def logo(size: int = 34) -> QPixmap:
    """Uygulama işareti: vurgu renginde yuvarlak kare üzerinde altyazı çizgileri."""
    from .theme import tokens

    t = tokens()
    ratio = 2.0
    px = QPixmap(int(size * ratio), int(size * ratio))
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(ratio * size / 34, ratio * size / 34)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(t["accent"]))
    p.drawRoundedRect(QRectF(0, 0, 34, 34), 10, 10)
    ink = QColor(t["accent_text"])
    p.setBrush(ink)
    p.drawRoundedRect(QRectF(8, 19, 12, 3.5), 1.75, 1.75)
    p.drawRoundedRect(QRectF(22, 19, 4, 3.5), 1.75, 1.75)
    ink.setAlphaF(0.5)
    p.setBrush(ink)
    p.drawRoundedRect(QRectF(8, 13, 8, 3.5), 1.75, 1.75)
    p.end()
    px.setDevicePixelRatio(ratio)
    return px
