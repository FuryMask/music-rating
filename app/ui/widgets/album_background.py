"""Soft, slowly moving colours sampled once from the listening cover."""

from math import cos, sin
from time import monotonic

from PySide6.QtCore import QPointF, QTimer, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QRadialGradient
from PySide6.QtWidgets import QWidget

from app.theme import BG_MAIN, themed_color
from app.ui.widgets.motion import reduced_motion


def _palette(sample: QImage, fallback: str) -> list[QColor]:
    # Separate hues so complementary colours stay distinct.
    # Give bright accents more weight than black borders or white lettering.
    buckets = {}
    for y in range(sample.height()):
        for x in range(sample.width()):
            pixel = sample.pixelColor(x, y)
            h, s, v, a = pixel.getHsvF()
            if a < 0.3:
                continue
            key = round(h * 24) % 24 if s > 0.16 and v > 0.12 else -1
            weight = a * (0.05 + v * (0.15 + s))
            bucket = buckets.setdefault(key, [0.0, 0.0, 0.0, 0.0])
            bucket[0] += weight
            bucket[1] += pixel.redF() * weight
            bucket[2] += pixel.greenF() * weight
            bucket[3] += pixel.blueF() * weight

    # Discard thin fringes produced by resampling and near-duplicate hues.
    threshold = sum(bucket[0] for bucket in buckets.values()) * 0.035
    hues = []
    colors = []
    for key, (weight, r, g, b) in sorted(buckets.items(), key=lambda item: item[1][0], reverse=True):
        if weight < threshold:
            break
        if key >= 0:
            if any(min(abs(key - h), 24 - abs(key - h)) < 3 for h in hues):
                continue
            hues.append(key)
        colors.append(QColor.fromRgbF(r / weight, g / weight, b / weight))
        if len(colors) == 3:
            break
    return colors or [QColor(fallback)]


def _glow(color: QColor) -> QColor:
    # Limit the brightness of each overlapping glow, especially greens and yellows.
    hue, saturation, value, _ = color.getHsvF()
    if value < 0.12 or saturation < 0.16:
        return QColor.fromHsvF(0, 0, 0.20 + 0.10 * value)
    strength = (0.30 + 0.22 * saturation) / (1 + 0.55 * saturation * color.greenF() / value)
    return QColor.fromHsvF(hue, min(0.9, saturation * 1.15), strength)


class AlbumBackground(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._colors = []
        self._elapsed = 0.0
        # Render the soft gradients at low resolution, independent of screen DPI.
        self._frame = QImage()
        self._timer = QTimer(self, interval=50)
        self._timer.timeout.connect(self._advance)
        self.hide()

    def set_cover(self, sample: QImage, fallback: str) -> None:
        self._colors = [_glow(color) for color in _palette(sample, fallback)]
        self._elapsed = 0.0
        self.show()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._frame = QImage(256, 160, QImage.Format.Format_RGB32)
        self._last_frame = monotonic()
        if reduced_motion():
            self._elapsed = 1.0
        else:
            self._timer.start()
        self._render_frame()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        self._frame = QImage()
        super().hideEvent(event)

    def _advance(self) -> None:
        now = monotonic()
        self._elapsed += now - self._last_frame
        self._last_frame = now
        self._render_frame()
        self.update()

    def _render_frame(self) -> None:
        t = self._elapsed
        fade = min(1.0, t / 0.65)
        fade = fade * fade * (3 - 2 * fade)
        self._frame.fill(themed_color(BG_MAIN))
        painter = QPainter(self._frame)
        painter.setOpacity(0.86 * fade)
        painter.fillRect(self._frame.rect(), QColor("#090a11"))
        painter.setOpacity(fade)
        spots = (
            (42 + 47 * sin(t * 0.18), 30 + 29 * cos(t * 0.24), 154),
            (212 + 40 * cos(t * 0.20), 76 + 60 * sin(t * 0.16), 158),
            (106 + 76 * sin(t * 0.13), 158 + 30 * cos(t * 0.21), 127),
        )
        for index, (x, y, radius) in enumerate(spots):
            gradient = QRadialGradient(QPointF(x, y), radius)
            color = QColor(self._colors[index % len(self._colors)])
            for pos, alpha in ((0, 255), (0.25, 218), (0.55, 107), (0.82, 20), (1, 0)):
                color.setAlpha(alpha)
                gradient.setColorAt(pos, color)
            painter.fillRect(self._frame.rect(), gradient)
        painter.end()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawImage(self.rect(), self._frame)
        painter.end()
