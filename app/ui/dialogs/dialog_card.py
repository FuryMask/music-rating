"""Общая карточка всплывающих окон. Фон за карточкой рисует сам диалог."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from app.ui.widgets.motion import fade_in, finish_fades


class DialogCard(QWidget):
    """Карточку с заданным размером центрируем сами, остальные размещает layout."""

    def __init__(self, parent: QWidget, size: tuple[int, int] | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("dialogCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._manual_center = size is not None
        if size is not None:
            self.setFixedSize(*size)

    def recenter(self) -> None:
        if self._manual_center:
            parent = self.parentWidget()
            self.move((parent.width() - self.width()) // 2, (parent.height() - self.height()) // 2)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not event.spontaneous():
            self.recenter()
            fade_in(self)

    def hideEvent(self, event) -> None:
        if not event.spontaneous():
            finish_fades(self)
        super().hideEvent(event)

    def reveal_content(self, *parts: QWidget) -> None:
        """Смена шага внутри уже открытого окна, без повторного затухания фона."""
        if self.isVisible() and self.graphicsEffect() is None:
            for part in parts:
                fade_in(part)
