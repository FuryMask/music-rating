"""Интерактивный график черновых оценок на последнем шаге мастера."""

from math import ceil

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from app.models import AlbumRatings
from app.theme import TEXT, TEXT_MUTED, themed_color
from app.ui.widgets.flow_layout import FlowLayout
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import reduced_motion


def _series_color(index: int) -> QColor:
    if index == 0:
        return themed_color(TEXT)
    palette = ("#80afff", "#ffae6e", "#4dddbe", "#ec85bc", "#b394ff", "#ebd669")
    if index <= len(palette):
        return QColor(palette[index - 1])
    return QColor.fromHsv((index * 137) % 360, 140, 240)


def _dot(color: QColor) -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(color)
    painter.drawEllipse(3, 3, 26, 26)
    painter.end()
    return QIcon(pixmap)


class _ScorePlot(QWidget):
    track_changed = Signal(int)

    def __init__(self, parent):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Оценки по трекам. Стрелками влево и вправо можно выбрать трек.")
        self.setFixedHeight(224)
        self.series: list[list[float | None]] = []
        self.track = -1
        self.selected = -1
        self._opacity = []
        self._animation = QVariantAnimation(self)
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._animate)

    def select_series(self, index: int, *, initial=False) -> None:
        self._animation.stop()
        self.selected = index
        self._start = [0.0] * len(self.series) if initial else self._opacity
        self._end = [float(index < 0 or i == index) for i in range(len(self.series))]
        if reduced_motion():
            self._animate(1.0)
        else:
            self._animation.setDuration(360 if initial else 200)
            self._animate(0.0)
            self._animation.start()

    def _animate(self, progress: float) -> None:
        self._opacity = [a + progress * (b - a) for a, b in zip(self._start, self._end)]
        self.update()

    def _plot_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(30, 12, -16, -30)

    def _select_track(self, index: int) -> None:
        if index != self.track:
            self.track = index
            self.track_changed.emit(index)
            self.update()

    def mouseMoveEvent(self, event) -> None:
        rect = self._plot_rect()
        count = len(self.series[0]) if self.series else 0
        if not count or rect.width() <= 0:
            return
        fraction = (event.position().x() - rect.left()) / rect.width()
        self._select_track(round(max(0.0, min(fraction, 1.0)) * (count - 1)))

    def leaveEvent(self, event) -> None:
        self._select_track(-1)
        super().leaveEvent(event)

    def focusOutEvent(self, event) -> None:
        self._select_track(-1)
        super().focusOutEvent(event)

    def keyPressEvent(self, event) -> None:
        if self.series and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            last = len(self.series[0]) - 1
            delta = 1 if event.key() == Qt.Key.Key_Right else -1
            self._select_track(min(last, max(0, self.track + delta)))
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.series:
            return
        area = self._plot_rect()
        count = len(self.series[0])
        if not count or area.width() <= 0:
            return
        step = area.width() / max(1, count - 1)
        xs = [area.left() + i * step for i in range(count)] if count > 1 else [area.center().x()]

        def y(score):
            return area.bottom() - area.height() * score / 11

        muted = themed_color(TEXT_MUTED)
        grid = QColor(muted)
        grid.setAlpha(40)
        font = painter.font()
        font.setFamily("Segoe UI")
        font.setPixelSize(12)
        painter.setFont(font)
        center = Qt.AlignmentFlag.AlignCenter
        for value in (0, 2, 4, 6, 8, 10, 11):
            painter.setPen(muted)
            painter.drawText(QRectF(0, y(value) - 8, 20, 16), center, str(value))
            painter.setPen(QPen(grid, 1))
            painter.drawLine(QPointF(area.left(), y(value)), QPointF(area.right(), y(value)))

        stride = max(1, ceil(36 / step))
        for i, x in enumerate(xs):
            if i == count - 1 or (i % stride == 0 and count - 1 - i >= stride):
                painter.setPen(muted)
                painter.drawText(QRectF(x - 18, area.bottom() + 8, 36, 18), center, f"{i + 1:02}")
        if 0 <= self.track < count:
            x = xs[self.track]
            painter.setPen(QPen(muted, 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))

        # Общая линия поверх индивидуальных. Пропуски не соединяем и не заменяем нулями.
        for index in reversed(range(len(self.series))):
            if self._opacity[index] <= 0:
                continue
            featured = index == 0 or self.selected == index
            color = _series_color(index)
            opacity = 0.78 if len(self.series) <= 6 else 0.56
            painter.setOpacity(self._opacity[index] * (1 if featured else opacity))
            path = QPainterPath()
            fill = QPainterPath()
            points = []
            for i, value in enumerate(self.series[index]):
                if value is None:
                    continue
                point = QPointF(xs[i], y(value))
                first = i == 0 or self.series[index][i - 1] is None
                last = i == count - 1 or self.series[index][i + 1] is None
                if first:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
                if featured:
                    if first:
                        fill.moveTo(point.x(), area.bottom())
                    fill.lineTo(point)
                    if last:
                        fill.lineTo(point.x(), area.bottom())
                        fill.closeSubpath()
                if step >= 10 or i == self.track or (first and last):
                    points.append((i, point))
            if featured:
                gradient = QLinearGradient(area.topLeft(), area.bottomLeft())
                tint = QColor(color)
                tint.setAlpha(26)
                gradient.setColorAt(0, tint)
                tint.setAlpha(0)
                gradient.setColorAt(1, tint)
                painter.fillPath(fill, gradient)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 2.6 if featured else 1.7, Qt.PenStyle.SolidLine,
                                Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawPath(path)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            for i, point in points:
                radius = (3.3 if featured else 2.4) + (2 if i == self.track else 0)
                painter.drawEllipse(point, radius, radius)


class RatingChart(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ratingChart")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(8)
        row = QHBoxLayout()
        heading = QLabel("Оценки по трекам", self)
        heading.setObjectName("chartHeading")
        row.addWidget(heading)
        self.caption = QLabel(self)
        self.caption.setObjectName("detailMeta")
        self.caption.setTextFormat(Qt.TextFormat.PlainText)
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.caption.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(self.caption, 1)
        layout.addLayout(row)
        self.legend = FlowLayout(spacing=5)
        self.legend.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(self.legend)
        self.plot = _ScorePlot(self)
        self.plot.track_changed.connect(self._show_values)
        layout.addWidget(self.plot)
        self.buttons = []
        self._titles = []

    def set_ratings(self, titles: list[str], ratings: AlbumRatings) -> None:
        self._titles = titles
        self.plot.track = -1
        while self.legend.count():
            button = self.legend.takeAt(0).widget()
            button.hide()
            button.deleteLater()
        self.buttons.clear()
        if not ratings.filled_count():
            self.plot.series = []
            self.hide()
            return
        self._names = ["Общая", *ratings.rater_names]
        self._averages = [ratings.album_average(), *(ratings.participant_average(i)
                          for i in range(len(ratings.rater_names)))]
        self.plot.series = [[ratings.track_average(i) for i in range(len(ratings.values))]]
        self.plot.series.extend([row[i] for row in ratings.values] for i in range(len(ratings.rater_names)))
        for i, name in enumerate(["Все", *self._names], -1):
            button = HoverButton(name, self, outline_radius=12)
            button.setObjectName("chartSeries")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setAccessibleName(name)
            if i >= 0:
                button.setIcon(_dot(_series_color(i)))
                button.setIconSize(QSize(12, 12))
                button.setEnabled(self._averages[i] is not None)
                button.setToolTip(name if button.isEnabled() else f"{name} · Нет оценок")
                button.ensurePolished()
                text = button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, 155)
                self._names[i] = text.replace("&", "&&")
                button.setText(f"{self._names[i]}   10.0")
                button.setFixedWidth(button.sizeHint().width() + 6)
            button.clicked.connect(lambda checked, index=i: self.plot.select_series(index))
            self.legend.addWidget(button)
            self.buttons.append(button)
        self.buttons[0].setChecked(True)
        self.plot.select_series(-1, initial=True)
        self._show_values(-1)
        self.show()

    def _show_values(self, track: int) -> None:
        label = "Средние за альбом" if track < 0 else f"{track + 1:02} · {self._titles[track]}"
        self.caption.setText(self.caption.fontMetrics().elidedText(
            label, Qt.TextElideMode.ElideRight, max(160, self.caption.width())))
        for i, button in enumerate(self.buttons[1:]):
            value = self._averages[i] if track < 0 else self.plot.series[i][track]
            score = "—" if value is None else f"{value:.1f}"
            button.setText(f"{self._names[i]}   {score}")
