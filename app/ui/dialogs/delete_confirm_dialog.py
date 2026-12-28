"""Подтверждение удаления альбома или исполнителя.

Тот же стиль, что у остальных внутриприложных окон (см.
dialogs/autofill_warning_dialog.py):
  • фон оверлея — РАЗМЫТЫЙ снимок главного окна (grab + blur);
  • карточка (#dialogCard) плавно проявляется на месте.
  • заголовок красным (#dangerTitle), пояснение белым;
  • «Отмена» (ghost) и красная «Удалить» (#dangerButton).

Esc закрывает окно. Подтверждение отправляет сигнал confirmed главному окну.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from app.ui.dialogs.dialog_card import DialogCard
from app.ui.widgets.hoverable import HoverButton
from app.ui.dialogs.exit_confirm_dialog import _make_blurred

CARD_SIZE = (480, 240)


class DeleteConfirmOverlay(QWidget):
    """Оверлей подтверждения удаления над главным окном."""

    confirmed = Signal()  # «Удалить» — удаляем

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("confirmOverlay")
        self._bg: QPixmap | None = None

        self.card = DialogCard(self, CARD_SIZE)

        v = QVBoxLayout(self.card)
        v.setContentsMargins(24, 22, 24, 22)
        v.setSpacing(12)

        self.lbl_title = QLabel(self.card)
        self.lbl_title.setObjectName("dangerTitle")
        v.addWidget(self.lbl_title)

        body = QLabel("", self.card)
        body.setObjectName("warningBody")
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.PlainText)
        v.addWidget(body)
        self.lbl_body = body

        v.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.btn_cancel = HoverButton("Отмена", self.card)
        self.btn_cancel.setObjectName("ghostButton")
        self.btn_cancel.clicked.connect(self.close_overlay)
        buttons.addWidget(self.btn_cancel)
        buttons.addStretch(1)
        self.btn_delete = HoverButton("Удалить", self.card)
        self.btn_delete.setObjectName("dangerButton")
        self.btn_delete.clicked.connect(self._confirm)
        buttons.addWidget(self.btn_delete)
        v.addLayout(buttons)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(
            self.close_overlay
        )

    # --- Открытие / закрытие -----------------------------------------------
    def open(self, title: str, body: str) -> None:
        self.lbl_title.setText(title)
        self.lbl_body.setText(body)
        parent = self.parentWidget()
        # Снимок ДО показа оверлея — иначе в кадр попал бы он сам
        self._bg = _make_blurred(parent.grab())
        self.setGeometry(parent.rect())

        self.show()
        self.raise_()
        self.btn_cancel.setFocus()

    def close_overlay(self) -> None:
        self.hide()

    def _confirm(self) -> None:
        self.close_overlay()
        self.confirmed.emit()

    # --- Отрисовка и геометрия ---------------------------------------------
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        if self._bg is not None:
            painter.drawPixmap(self.rect(), self._bg)
        else:
            painter.fillRect(self.rect(), QColor("#141414"))
        painter.fillRect(self.rect(), QColor(0, 0, 0, 70))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self.card.recenter()

    def mousePressEvent(self, event) -> None:
        event.accept()
