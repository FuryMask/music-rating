"""Окно «Вы успешно создали альбом, хотите оценить его сейчас?».

Появляется после сохранения нового альбома, когда пользователь
вернулся на главную (сигнал album_created ловит главное окно, см.
main_window._on_album_created). Стиль — как у остальных
внутриприложных окон: блюр-фон главной и плавное появление
карточки на месте. «Да» (primary) открывает мастер оценивания для
свежесозданного альбома (сигнал accepted), «Нет» (ghost) просто
закрывает окно.
"""

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from app.ui.dialogs.dialog_card import DialogCard
from app.ui.widgets.hoverable import HoverButton
from app.ui.dialogs.exit_confirm_dialog import _make_blurred

CARD_SIZE = (460, 210)


class RateAfterCreateOverlay(QWidget):
    """Оверлей «хотите оценить альбом сейчас?» после создания."""

    accepted = Signal()  # «Да» — открыть мастер оценивания

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("afterCreateOverlay")
        self._bg: QPixmap | None = None

        self.card = DialogCard(self, CARD_SIZE)

        v = QVBoxLayout(self.card)
        v.setContentsMargins(24, 22, 24, 22)
        v.setSpacing(12)

        title = QLabel("Альбом создан!", self.card)
        title.setObjectName("successTitle")
        v.addWidget(title)

        body = QLabel(
            "Вы успешно создали альбом, хотите оценить его сейчас?",
            self.card,
        )
        body.setObjectName("warningBody")
        body.setWordWrap(True)
        v.addWidget(body)

        v.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.btn_no = HoverButton("Нет", self.card)
        self.btn_no.setObjectName("ghostButton")
        self.btn_no.clicked.connect(self.close_overlay)
        buttons.addWidget(self.btn_no)
        buttons.addStretch(1)
        self.btn_yes = HoverButton("Да", self.card)
        self.btn_yes.setObjectName("primaryButton")
        self.btn_yes.clicked.connect(self._accept)
        buttons.addWidget(self.btn_yes)
        v.addLayout(buttons)

    # --- Открытие / закрытие ---------------------------------------------
    def open(self) -> None:
        parent = self.parentWidget()
        # Снимок ДО показа оверлея — иначе в кадр попал бы он сам
        self._bg = _make_blurred(parent.grab())
        self.setGeometry(parent.rect())
        self.show()
        self.raise_()
        self.btn_yes.setFocus()

    def close_overlay(self) -> None:
        self.hide()

    def _accept(self) -> None:
        self.close_overlay()
        self.accepted.emit()

    # --- Отрисовка и геометрия -------------------------------------------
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
