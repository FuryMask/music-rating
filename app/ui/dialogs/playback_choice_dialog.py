"""Select the desktop client before entering listening mode."""

from PySide6.QtCore import QEvent, QPoint, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.theme import BG_MAIN, themed_color
from app.ui.dialogs.exit_confirm_dialog import _make_blurred
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import fade_in


class PlaybackChoiceDialog(QDialog):
    selected = Signal(str)

    def __init__(self, parent) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Выбор приложения")
        self._background: QPixmap | None = None
        parent.installEventFilter(self)

        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        self.card = QWidget(self)
        self.card.setObjectName("dialogCard")
        self.card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.card.setFixedWidth(480)
        shell.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(22)
        title = QLabel("Выберите приложение для прослушивание музыки.", self.card)
        title.setWordWrap(True)
        title.setObjectName("warningTitle")
        layout.addWidget(title)

        buttons = QHBoxLayout()
        self.back_button = HoverButton("Назад", self.card)
        self.back_button.setObjectName("ghostButton")
        self.back_button.clicked.connect(self.reject)
        buttons.addWidget(self.back_button)
        buttons.addStretch(1)
        self.yandex_button = HoverButton("Я.Музыка", self.card)
        self.spotify_button = HoverButton("Spoify", self.card)
        self.spotify_button.setAccessibleName("Spotify")
        for key, button in (("yandex", self.yandex_button), ("spotify", self.spotify_button)):
            button.setObjectName("ghostButton")
            button.clicked.connect(lambda _, source=key: self._select(source))
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def _fit_parent(self) -> None:
        parent = self.parentWidget()
        self.setGeometry(QRect(parent.mapToGlobal(QPoint()), parent.size()))

    def open(self) -> None:
        if self.isVisible():
            return
        self._background = _make_blurred(self.parentWidget().grab())
        self._fit_parent()
        super().open()

    def eventFilter(self, watched, event) -> bool:
        if (watched is self.parentWidget() and self.isVisible()
                and event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.WindowStateChange)):
            self._fit_parent()
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_parent()
        QTimer.singleShot(0, self, self._refit_if_visible)
        self.back_button.setFocus()
        fade_in(self.card, 180)

    def _refit_if_visible(self) -> None:
        if self.isVisible():
            self._fit_parent()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._background = None

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        if self._background is not None:
            painter.drawPixmap(self.rect(), self._background)
        else:
            painter.fillRect(self.rect(), themed_color(BG_MAIN))
        painter.fillRect(self.rect(), QColor(0, 0, 0, 70))

    def _select(self, source: str) -> None:
        self.accept()
        self.selected.emit(source)
