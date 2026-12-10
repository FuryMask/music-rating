"""Индикатор ожидания и измеримого прогресса."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QProgressBar


class TaskProgressBar(QProgressBar):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("taskProgress")
        self.setAccessibleName("Прогресс операции")
        self.setFormat("%p%")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setFixedHeight(14)
        self.hide()

    def begin(self) -> None:
        self.setTextVisible(False)
        self.setRange(0, 0)
        self.show()

    def report(self, percent: int) -> None:
        self.setRange(0, 100)
        self.setValue(percent)
        self.setTextVisible(True)
        self.show()
