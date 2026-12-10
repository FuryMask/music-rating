"""Lyrics shown alongside the cover during playback."""

from bisect import bisect_right

from PySide6.QtCore import QPoint, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QAction, QPainter, QPixmap, QRegion
from PySide6.QtWidgets import (
    QFrame, QLabel, QSizePolicy, QStackedLayout, QStackedWidget, QVBoxLayout, QWidget,
)

from app.services.lyrics import TrackLyrics, parse_lrc
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.task_progress import TaskProgressBar
from app.ui.widgets.motion import EASE_OUT, SmoothScrollArea, reduced_motion

LINE_CHANGE_MS = 240
LINE_SLIDE_PX = 28


def _render_lyrics(widget: QWidget) -> QPixmap:
    scale = widget.devicePixelRatioF()
    frame = QPixmap(widget.size() * scale)
    frame.setDevicePixelRatio(scale)
    frame.fill(Qt.GlobalColor.transparent)
    widget.render(frame, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
    return frame


class _LineTransition(QWidget):
    """Paint the two states without stacking opacity effects in the player."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.outgoing = QPixmap()
        self.incoming = QPixmap()
        self.direction = 1
        self.progress = 0.0

    def begin(self, outgoing: QPixmap, incoming: QPixmap, direction: int) -> None:
        self.outgoing, self.incoming = outgoing, incoming
        self.direction = direction
        self.set_progress(0.0)

    def set_progress(self, progress: float) -> None:
        self.progress = progress
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        travel = self.direction * LINE_SLIDE_PX
        painter.setOpacity(1.0 - self.progress)
        painter.drawPixmap(0, round(-travel * self.progress), self.outgoing)
        painter.setOpacity(self.progress)
        painter.drawPixmap(0, round(travel * (1.0 - self.progress)), self.incoming)


class TrackLyricsPanel(QFrame):
    import_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("trackLyricsPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._lines: list[tuple[int, str]] = []
        self._timestamps: list[int] = []
        self._current_index = None
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self._import_action = QAction("Загрузить текст из файла…", self)
        self._import_action.triggered.connect(self.import_requested)
        self.addAction(self._import_action)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        self._pages = QStackedWidget(self)
        self._pages.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(self._pages)

        self._status_page = QWidget(self._pages)
        status_layout = QVBoxLayout(self._status_page)
        status_layout.addStretch()
        self.status = self._label("trackLyricsStatus", self._status_page)
        status_layout.addWidget(self.status)
        self.progress = TaskProgressBar(self._status_page)
        status_layout.addWidget(self.progress)
        self.import_button = HoverButton("Загрузить текст из файла…", self._status_page)
        self.import_button.setObjectName("ghostButton")
        self.import_button.clicked.connect(self.import_requested)
        status_layout.addWidget(self.import_button, alignment=Qt.AlignmentFlag.AlignHCenter)
        status_layout.addStretch()
        self._pages.addWidget(self._status_page)

        self._sync_page = QWidget(self._pages)
        self._sync_stack = QStackedLayout(self._sync_page)
        self._sync_stack.setContentsMargins(0, 0, 0, 0)
        self._sync_content = QWidget(self._sync_page)
        sync_layout = QVBoxLayout(self._sync_content)
        sync_layout.addStretch()
        self._nearby_before = self._label("trackLyricsNearby", self._sync_content)
        self.current_line = self._label("trackLyricsCurrent", self._sync_content)
        self._nearby_after = self._label("trackLyricsNearby", self._sync_content)
        for label in (self._nearby_before, self.current_line, self._nearby_after):
            sync_layout.addWidget(label)
        sync_layout.addStretch()
        self._line_transition = _LineTransition(self._sync_page)
        self._sync_stack.addWidget(self._sync_content)
        self._sync_stack.addWidget(self._line_transition)
        self._line_animation = QVariantAnimation(self)
        self._line_animation.setStartValue(0.0)
        self._line_animation.setEndValue(1.0)
        self._line_animation.setDuration(LINE_CHANGE_MS)
        self._line_animation.setEasingCurve(EASE_OUT)
        self._line_animation.valueChanged.connect(self._line_transition.set_progress)
        self._line_animation.finished.connect(self._finish_line_transition)
        self._pages.addWidget(self._sync_page)

        self.plain_area = SmoothScrollArea(self._pages)
        self.plain_area.setObjectName("trackLyricsScroll")
        self.plain_area.setFrameShape(QFrame.Shape.NoFrame)
        self.plain_area.setWidgetResizable(True)
        self.plain_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._plain = self._label("trackLyricsPlain", self.plain_area)
        self._plain.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._plain.setMargin(4)
        self.plain_area.setWidget(self._plain)
        self._pages.addWidget(self.plain_area)
        self.hide()

    @staticmethod
    def _label(name: str, parent: QWidget) -> QLabel:
        label = QLabel(parent)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setWordWrap(True)
        return label

    def show_status(self, text: str, *, allow_import: bool = True, loading: bool = False) -> None:
        if loading:
            self.progress.begin()
        else:
            self.progress.hide()
        self._finish_line_transition()
        self._lines = []
        self._timestamps = []
        self._current_index = None
        self.status.setText(text)
        self.import_button.setVisible(allow_import)
        self._pages.setCurrentWidget(self._status_page)

    def set_lyrics(self, lyrics: TrackLyrics, position_ms: int) -> None:
        self.progress.hide()
        self._finish_line_transition()
        self._lines = parse_lrc(lyrics.timed)
        self._timestamps = [time for time, _ in self._lines]
        self._current_index = None
        if any(text for _, text in self._lines):
            self._pages.setCurrentWidget(self._sync_page)
            self.set_position(position_ms)
        elif lyrics.plain:
            self._pages.setCurrentWidget(self.plain_area)
            self._plain.setText(lyrics.plain)
            self.plain_area.verticalScrollBar().setValue(0)
        else:
            self.show_status("В этом треке нет текста." if lyrics.instrumental else "Текст для этого трека не найден.")

    def set_position(self, milliseconds: int) -> None:
        if not self._timestamps or self._pages.currentWidget() is not self._sync_page:
            return
        index = bisect_right(self._timestamps, milliseconds) - 1
        previous = self._current_index
        if index == previous:
            return

        outgoing = None
        if previous is not None and self._sync_page.isVisible() and not reduced_motion():
            outgoing = _render_lyrics(self._sync_stack.currentWidget())
        self._finish_line_transition()

        self._current_index = index
        labels = (self._nearby_before, self.current_line, self._nearby_after)
        for row, label in enumerate(labels, index - 1):
            label.setText(self._lines[row][1] if 0 <= row < len(self._lines) else "")

        if outgoing is not None and not outgoing.isNull():
            self._sync_content.layout().activate()
            incoming = _render_lyrics(self._sync_content)
            self._line_transition.begin(outgoing, incoming, 1 if index > previous else -1)
            self._sync_stack.setCurrentWidget(self._line_transition)
            self._line_animation.start()

    def _finish_line_transition(self) -> None:
        self._line_animation.stop()
        self._sync_stack.setCurrentWidget(self._sync_content)
        self._line_transition.outgoing = QPixmap()
        self._line_transition.incoming = QPixmap()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._sync_stack.currentWidget() is self._line_transition:
            self._finish_line_transition()
