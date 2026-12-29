"""Ввод приоритета в мастере и таблице альбома."""

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QLineEdit


class PriorityInput(QLineEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAccessibleName("Приоритет")
        self.setToolTip("Введите целое число от 1 до 99. Чем меньше среднее, тем выше альбом в списке.")
        # Пустую ячейку можно оставить без голоса. Для автора значение обязательно.
        self.setValidator(QRegularExpressionValidator(QRegularExpression("([1-9][0-9]?)?"), self))

    def value(self) -> int | None:
        return int(self.text()) if self.text() and self.hasAcceptableInput() else None
