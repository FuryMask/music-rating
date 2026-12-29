"""Painted glass and line icons for the Qt interface."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient
from PySide6.QtSvg import QSvgRenderer

from app.theme import themed_color


_ICONS = {
    "news": "M5 5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8h2m0-3v13M9 7h6M9 11h6M9 15h3",
    "update": "M20 10a8 8 0 0 0-14-4L4 8m0-5v5h5M4 14a8 8 0 0 0 14 4l2-2m0 5v-5h-5",
    "home": "M3 10l9-7 9 7M6 9v11h12V9m-8 11v-6h4v6",
    "suggestions": "M6 4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17l-6-4-6 4zM9 10h6m-3-3v6",
    "recent": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 4v5l4 2",
    "albums": "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zm0 6a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
    "members": "M9 4a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM2 20c0-7 14-7 14 0M16 5a3 3 0 0 1 0 6M17 15c3 0 5 2 5 5",
    "artists": "M12 4a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7zM4 20c0-7 16-7 16 0",
    "memo": "M5 3h14a2 2 0 0 1 2 2v10l-6 6H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z M15 21v-6h6 M7 8h10 M7 12h6",
    "note": "M12 17V4c4 0 4 5 8 5m-8 8c0 3-8 5-8 1s8-6 8-1z",
    "account": "M6 5h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z M9 8a2 2 0 1 1 0 4 2 2 0 0 1 0-4z M6.5 16c0-3.5 5-3.5 5 0 M14 10h3.5m-3.5 4h3.5",
    "cloud-upload": "M7 15H6a3.5 3.5 0 1 1 .7-6.9 5.5 5.5 0 0 1 10.5.4A3.3 3.3 0 0 1 18 15h-1M12 11v10m-3-3 3 3 3-3",
    "cloud-download": "M7 15H6a3.5 3.5 0 1 1 .7-6.9 5.5 5.5 0 0 1 10.5.4A3.3 3.3 0 0 1 18 15h-1M12 10v11m-3-6 3 3 3-3",
    "add-album": "M12 4a8 8 0 1 0 8 8 M16 6h6m-3-3v6M10 12a2 2 0 1 0 4 0 2 2 0 1 0-4 0",
    "close": "M6 6l12 12M18 6 6 18",
    "check": "M5 12l4.5 4.5L19 7",
    "plus": "M5 12h14M12 5v14",
    "back": "M19 12H5m0 0 6-6m-6 6 6 6",
    "play": "M8 5v14l11-7z",
    "pause": "M9 5v14m6-14v14",
    "auto-pause": "M10 2h4M18 7l2-2M12 5a8 8 0 1 1 0 16 8 8 0 0 1 0-16zM10 10v6m4-6v6",
    "auto-pause-off": "M10 2h4M18 7l2-2M9 5.6A8 8 0 0 1 19.4 16M5.2 8.8A8 8 0 0 0 16 20M3 3l18 18",
    "arrow-right": "M5 12h14m0 0-6-6m6 6-6 6",
    "chevron-down": "M6 9l6 6 6-6",
    "chevron-up": "M6 15l6-6 6 6",
    "fullscreen": "M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5",
    "windowed": "M4 9h5V4m6 0v5h5M4 15h5v5m6 0v-5h5",
    "filters": "M3 7h3m5 0h10M3 17h10m5 0h3 M11 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0 M18 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0",
    "search": "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zm5 11.5 4.5 4.5",
    "lyrics": "M4 5h16M4 10h13M4 15h16M4 20h9",
    "eye": "M2 12c3-4 6-6 10-6s7 2 10 6c-3 4-6 6-10 6s-7-2-10-6zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0z",
    "eye-off": "M3 3l18 18M10 6c5-1 9 2 12 6a20 20 0 0 1-4 4M6 8a20 20 0 0 0-4 4c3 4 7 7 12 6",
}


def line_icon(name: str, size: int = 20) -> QIcon:
    svg = QSvgRenderer((
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        '<path fill="none" stroke="#c5dcff" stroke-width="1.7" '
        f'stroke-linecap="round" stroke-linejoin="round" d="{_ICONS[name]}"/></svg>'
    ).encode("ascii"))
    icon = QIcon()
    for scale in (1, 2, 3):
        pixmap = QPixmap(size * scale, size * scale)
        pixmap.setDevicePixelRatio(scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        svg.render(painter, QRectF(0, 0, size, size))
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def paint_glass(widget, radius: float, *, vertical: bool = False) -> None:
    bounds = QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
    if bounds.isEmpty():
        return
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    shape = QPainterPath()
    shape.addRoundedRect(bounds, radius, radius)
    body = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
    body.setColorAt(0, themed_color(QColor(133, 163, 226, 65)))
    body.setColorAt(0.54, themed_color(QColor(86, 110, 158, 36)))
    body.setColorAt(1, themed_color(QColor(147, 111, 187, 52)))
    painter.fillPath(shape, body)
    light = QRadialGradient(bounds.topLeft() + QPointF(bounds.width() * 0.2, 0),
                            max(1, bounds.width() * (1.3 if vertical else 0.42)))
    light.setColorAt(0, themed_color(QColor(196, 225, 255, 40)))
    light.setColorAt(1, themed_color(QColor(196, 225, 255, 0)))
    painter.fillPath(shape, light)
    rim = QLinearGradient(bounds.topLeft(), bounds.bottomRight())
    rim.setColorAt(0, themed_color(QColor(227, 242, 255, 148)))
    rim.setColorAt(0.28, themed_color(QColor(201, 221, 255, 49)))
    rim.setColorAt(0.73, themed_color(QColor(197, 211, 255, 27)))
    rim.setColorAt(1, themed_color(QColor(224, 203, 255, 99)))
    painter.strokePath(shape, QPen(rim, 1))

