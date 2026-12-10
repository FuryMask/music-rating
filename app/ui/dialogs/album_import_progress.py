"""Всплывающее окно загрузки данных и изображений альбома."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from app.ui.widgets.motion import fade_in
from app.ui.widgets.task_progress import TaskProgressBar


class AlbumImportProgress(QWidget):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("albumImportOverlay")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.card = QWidget(self)
        self.card.setObjectName("dialogCard")
        self.card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.card.setFixedWidth(420)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        self.title = QLabel(self.card)
        self.title.setObjectName("dialogTitle")
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.title)
        self.progress = TaskProgressBar(self.card)
        layout.addWidget(self.progress)
        root = QVBoxLayout(self)
        root.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        parent.installEventFilter(self)
        self.hide()

    def open(self, title: str, *, measured: bool = False) -> None:
        first_show = not self.isVisible()
        self.title.setText(title)
        if measured:
            self.progress.report(0)
        else:
            self.progress.begin()
        self.setGeometry(self.parentWidget().rect())
        self.show()
        self.raise_()
        if first_show:
            fade_in(self.card)

    def report(self, percent: int) -> None:
        self.progress.report(percent)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.parentWidget() and event.type() == QEvent.Type.Resize and self.isVisible():
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)

    def mousePressEvent(self, event) -> None:
        event.accept()
