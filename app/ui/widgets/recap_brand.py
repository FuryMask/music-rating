"""Логотип и вход в итоги года."""

from math import cos, tau

from PySide6.QtCore import QEasingCurve, QPointF, QSize, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QAbstractButton, QWidget

from app.theme import ACCENT, TEXT, themed_color
from app.ui.widgets.motion import reduced_motion

LOGO_TEXT = "Music Rating"
LOGO_SIZE = 16


def brand_font(source: QFont, size: int) -> QFont:
    font = QFont(source)
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.Bold)
    return font


def brand_outline(font: QFont) -> QPainterPath:
    path = QPainterPath()
    path.addText(0, 0, font, LOGO_TEXT)
    path.translate(-path.boundingRect().center())
    return path


def paint_brand(painter: QPainter, center: QPointF, path: QPainterPath, shine: float, scale: float = 1.0) -> None:
    accent = themed_color(ACCENT)
    accent.setAlphaF(shine)
    painter.save()
    painter.translate(center)
    painter.scale(scale, scale)
    painter.strokePath(path, QPen(accent, 1.4 / scale))
    painter.fillPath(path, themed_color(TEXT))
    painter.restore()


class RecapBrand(QAbstractButton):
    def __init__(self, year: int | None, parent: QWidget) -> None:
        super().__init__(parent)
        self.year: int | None = None
        self.title_visible = True
        self._phase = 0
        self._hover = 0.0
        self.setText(LOGO_TEXT)
        self.setObjectName("logo")
        self._pulse = QTimer(self, interval=50)
        self._pulse.timeout.connect(self._tick)
        self._reveal = QVariantAnimation(self, duration=220)
        self._reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._reveal.valueChanged.connect(self._set_hover)
        self.set_year(year)

    def set_year(self, year: int | None) -> None:
        self.year = year
        self.setCursor(Qt.CursorShape.PointingHandCursor if year else Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus if year else Qt.FocusPolicy.NoFocus)
        self.setAccessibleName(f"Music Rating. Итоги {year} года" if year else LOGO_TEXT)
        if year and self.isVisible() and not reduced_motion():
            self._pulse.start()
        else:
            self._pulse.stop()
        self.update()

    def sizeHint(self) -> QSize:
        metrics = QFontMetricsF(brand_font(self.font(), LOGO_SIZE))
        return QSize(round(metrics.horizontalAdvance(LOGO_TEXT)) + 27, 62)

    def text_center(self) -> QPointF:
        return QPointF((self.width() - 23) / 2, self.height() / 2)

    def _tick(self) -> None:
        self._phase = (self._phase + 1) % 70
        if self.title_visible:
            self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.year and not reduced_motion():
            self._pulse.start()

    def hideEvent(self, event) -> None:
        if self.year:
            self._pulse.stop()
        super().hideEvent(event)

    def _set_hover(self, value: float) -> None:
        self._hover = value
        self.update()

    def _animate_hover(self, end: float) -> None:
        if self.year and reduced_motion():
            self._set_hover(end)
        elif self.year:
            self._reveal.stop()
            self._reveal.setStartValue(self._hover)
            self._reveal.setEndValue(end)
            self._reveal.start()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._animate_hover(1.0)

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._animate_hover(0.0)

    def paintEvent(self, event) -> None:
        if not self.title_visible:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        center = self.text_center()
        font = brand_font(self.font(), LOGO_SIZE)
        if self.year and self._hover:
            painter.save()
            text_right = center.x() + QFontMetricsF(font).horizontalAdvance(LOGO_TEXT) / 2
            painter.translate(text_right - 24, center.y() + 13 - 9 * self._hover)
            painter.rotate(-23)
            painter.setPen(themed_color(ACCENT))
            year_font = brand_font(self.font(), 15)
            painter.setFont(year_font)
            century, suffix = str(self.year)[:2], str(self.year)[2:]
            painter.setOpacity(self._hover * 0.16)
            painter.drawText(0, 0, century)
            painter.setOpacity(self._hover * 0.85)
            painter.drawText(QPointF(QFontMetricsF(year_font).horizontalAdvance(century), 0), suffix)
            painter.restore()
        shine = 0.18 + 0.14 * cos(tau * self._phase / 70) if self.year else 0
        paint_brand(painter, center, brand_outline(font), 0.55 if self.hasFocus() else shine)
