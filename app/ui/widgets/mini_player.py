"""Перемещаемая обложка свёрнутого режима прослушивания."""

from PySide6.QtCore import (
    QAbstractAnimation, QEvent, QEasingCurve, QPoint, QPropertyAnimation, QRectF, QSize, Qt,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QHBoxLayout, QStackedLayout, QWidget

from app.store import STORE
from app.ui.widgets.art_cache import load_pixmap
from app.ui.widgets.cover_view import CoverView
from app.ui.widgets.glass import line_icon
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import configure_fade, reduced_motion

SIZE = 128
MARGIN = 16
HOVER_FADE_MS = 180


class MiniPlayer(QWidget):
    restore_requested = Signal()
    toggle_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(SIZE, SIZE)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setObjectName("miniPlayer")
        self.setAccessibleName("Мини-плеер")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._corner = Qt.Corner.BottomRightCorner
        self._press: QPoint | None = None
        self._origin = QPoint()
        self._dragging = False
        self._snap = QPropertyAnimation(self, b"pos", self)
        self._snap.setDuration(190)
        self._snap.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.cover = CoverView(self, radius=16)
        self.cover.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.controls = QWidget(self)
        self.controls.setObjectName("miniPlayerControls")
        self.controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        buttons = QHBoxLayout(self.controls)
        buttons.setContentsMargins(8, 8, 8, 8)
        buttons.setSpacing(6)
        self.restore_button = self._button("chevron-up", "Развернуть прослушивание")
        self.pause_button = self._button("play", "Продолжить воспроизведение")
        buttons.addWidget(self.restore_button)
        buttons.addWidget(self.pause_button)
        self.restore_button.clicked.connect(self.restore_requested.emit)
        self.pause_button.clicked.connect(self.toggle_requested.emit)

        # Обложка остаётся под кнопками при обоих направлениях перехода.
        layers = QStackedLayout(self)
        layers.setStackingMode(QStackedLayout.StackingMode.StackAll)
        layers.addWidget(self.cover)
        layers.addWidget(self.controls)
        layers.setCurrentWidget(self.controls)
        self._opacity = QGraphicsOpacityEffect(self.controls)
        self._opacity.setOpacity(0.0)
        self.controls.setGraphicsEffect(self._opacity)
        self._fade = QPropertyAnimation(self._opacity, b"opacity", self)
        configure_fade(self._fade, ms=HOVER_FADE_MS)
        self._fade.finished.connect(self._finish_fade)
        self.controls.hide()
        for target in (self, self.controls, self.restore_button, self.pause_button):
            target.installEventFilter(self)
        self.hide()

    def _button(self, icon: str, name: str) -> HoverButton:
        button = HoverButton(parent=self.controls, outline_radius=12)
        button.setObjectName("ghostButton")
        button.setFixedSize(40, 40)
        button.setIcon(line_icon(icon))
        button.setIconSize(QSize(20, 20))
        button.setAccessibleName(name)
        button.setToolTip(name)
        return button

    def open(self, album) -> None:
        self.cover.set_red_glow(album.pinned_last)
        self.cover.set_placeholder(album.cover_letter, album.cover_color)
        self.cover.set_photo(load_pixmap(STORE.resolve(album.cover_path)))
        self._set_hovered(False, animate=False)
        self.reposition()
        self.show()
        self.raise_()

    def set_playback(self, playing: bool, enabled: bool) -> None:
        name = "Пауза" if playing else "Продолжить воспроизведение"
        if self.pause_button.accessibleName() != name:
            self.pause_button.setIcon(line_icon("pause" if playing else "play"))
            self.pause_button.setAccessibleName(name)
            self.pause_button.setToolTip(name)
        self.pause_button.setEnabled(enabled)

    def _corner_position(self) -> QPoint:
        bounds = self.parentWidget().rect()
        left = self._corner in (Qt.Corner.TopLeftCorner, Qt.Corner.BottomLeftCorner)
        top = self._corner in (Qt.Corner.TopLeftCorner, Qt.Corner.TopRightCorner)
        return QPoint(
            min(MARGIN, max(0, bounds.width() - self.width())) if left
            else max(0, bounds.width() - self.width() - MARGIN),
            min(MARGIN, max(0, bounds.height() - self.height())) if top
            else max(0, bounds.height() - self.height() - MARGIN),
        )

    def reposition(self) -> None:
        if not self._dragging:
            self._snap.stop()
            self.move(self._corner_position())

    def _set_hovered(self, hovered: bool, *, animate: bool = True) -> None:
        if not animate or reduced_motion() or self._opacity.opacity() == float(hovered):
            self._fade.stop()
            self._opacity.setOpacity(float(hovered))
            self.controls.setVisible(hovered)
            return
        self.controls.show()
        # При быстром движении курсора продолжаем с текущей прозрачности.
        direction = QAbstractAnimation.Direction
        self._fade.setDirection(direction.Forward if hovered else direction.Backward)
        if self._fade.state() != QAbstractAnimation.State.Running:
            self._fade.start()

    def _finish_fade(self) -> None:
        if self._fade.direction() == QAbstractAnimation.Direction.Backward:
            self.controls.hide()

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self._set_hovered(True)

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        if not self._dragging:
            self._set_hovered(False)

    def hideEvent(self, event) -> None:
        self._set_hovered(False, animate=False)
        self._press = None
        self._dragging = False
        self._snap.stop()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().hideEvent(event)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if kind == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            self._snap.stop()
            self._press = event.globalPosition().toPoint()
            self._origin = self.pos()
            if not isinstance(watched, HoverButton):
                event.accept()
                return True
        elif (kind == QEvent.Type.MouseMove and self._press is not None
              and event.buttons() & Qt.MouseButton.LeftButton):
            delta = event.globalPosition().toPoint() - self._press
            if self._dragging or delta.manhattanLength() >= QApplication.startDragDistance():
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                if isinstance(watched, HoverButton):
                    watched.setDown(False)
                bounds = self.parentWidget().rect()
                point = self._origin + delta
                self.move(
                    max(0, min(point.x(), bounds.width() - self.width())),
                    max(0, min(point.y(), bounds.height() - self.height())),
                )
                return True
        elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self._press = None
            if self._dragging:
                self._dragging = False
                if not self.rect().contains(self.mapFromGlobal(event.globalPosition().toPoint())):
                    self._set_hovered(False)
                self.setCursor(Qt.CursorShape.OpenHandCursor)
                midpoint = self.parentWidget().rect().center()
                center = self.geometry().center()
                if center.y() < midpoint.y():
                    self._corner = Qt.Corner.TopLeftCorner if center.x() < midpoint.x() else Qt.Corner.TopRightCorner
                else:
                    self._corner = Qt.Corner.BottomLeftCorner if center.x() < midpoint.x() else Qt.Corner.BottomRightCorner
                target = self._corner_position()
                if reduced_motion() or self.pos() == target:
                    self.move(target)
                else:
                    self._snap.setStartValue(self.pos())
                    self._snap.setEndValue(target)
                    self._snap.start()
                return True
        return super().eventFilter(watched, event)


class MiniPlayerTransition(QWidget):
    """Масштабирует кадр плеера поверх окна без изменения его компоновки."""

    finished = Signal()

    def __init__(self, mini: MiniPlayer) -> None:
        super().__init__(mini.parentWidget())
        self.setObjectName("miniPlayerTransition")
        self._mini = mini
        self._full = QPixmap()
        self._cover = QPixmap()
        self._backdrop = QPixmap()
        self._progress = 0.0
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(300)
        self._animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._animation.valueChanged.connect(self._set_progress)
        self._animation.finished.connect(self._finish)
        self.hide()

    def play(self, full: QPixmap, cover: QPixmap, backdrop: QPixmap | None = None) -> None:
        self.cancel()
        self._full = full
        self._cover = cover
        self._backdrop = QPixmap() if backdrop is None else backdrop
        start, end = (0.0, 1.0) if backdrop is not None else (1.0, 0.0)
        self._progress = start
        self._animation.setStartValue(start)
        self._animation.setEndValue(end)
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        self._animation.start()

    def cancel(self) -> None:
        self._animation.stop()
        self.hide()
        self._full = QPixmap()
        self._cover = QPixmap()
        self._backdrop = QPixmap()

    def _finish(self) -> None:
        self.cancel()
        self.finished.emit()

    def _set_progress(self, progress: float) -> None:
        self._progress = progress
        self.update()

    def paintEvent(self, event) -> None:
        canvas = QRectF(self.rect())
        small = QRectF(self._mini.geometry())
        progress = self._progress
        bounds = QRectF(
            small.x() * (1 - progress),
            small.y() * (1 - progress),
            small.width() + (canvas.width() - small.width()) * progress,
            small.height() + (canvas.height() - small.height()) * progress,
        )
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if not self._backdrop.isNull():
            painter.drawPixmap(canvas, self._backdrop, QRectF(self._backdrop.rect()))
        shape = QPainterPath()
        radius = 16 * (1 - progress)
        shape.addRoundedRect(bounds, radius, radius)
        painter.setClipPath(shape)
        full_alpha = max(0.0, min(1.0, (progress - 0.10) / 0.22))
        if full_alpha < 1:
            painter.drawPixmap(bounds, self._cover, QRectF(self._cover.rect()))
        if full_alpha > 0:
            painter.setOpacity(full_alpha)
            painter.drawPixmap(bounds, self._full, QRectF(self._full.rect()))

    def mousePressEvent(self, event) -> None:
        event.accept()
