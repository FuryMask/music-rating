"""Окно-совет о жёлтых/красных пометках автозаполнения.

По ТЗ: после окна-предупреждения (см. autofill_warning_dialog.py)
открывается ВТОРОЕ окно:

    Совет.                                     (синим цветом)
    Поля, выделенные жёлтым знаком, вероятнее всего заполнены верно.
    Поля, выделенные красным знаком, вероятнее всего заполнены
    неверно или же не могут быть заполнены автоматически вовсе.

Стиль — как у остальных внутриприложных окон: блюр-фон мастера +
плавное появление на месте. «Понятно» закрывает окно.
Esc обрабатывает мастер (см. create_album._handle_escape) — своего
шортката у окна нет, чтобы два Esc-обработчика не срабатывали сразу.
"""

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

CARD_SIZE = (460, 240)


class AutofillTipOverlay(QWidget):
    """Оверлей «Совет.» поверх заполненного мастера создания альбома."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("tipOverlay")
        self._bg: QPixmap | None = None

        self.card = DialogCard(self, CARD_SIZE)

        v = QVBoxLayout(self.card)
        v.setContentsMargins(24, 22, 24, 22)
        v.setSpacing(12)

        title = QLabel("Совет.", self.card)
        title.setObjectName("tipTitle")
        v.addWidget(title)

        body = QLabel(
            "Поля, выделенные жёлтым знаком, вероятнее всего заполнены "
            "верно.\n"
            "Поля, выделенные красным знаком, вероятнее всего заполнены "
            "неверно или же не могут быть заполнены автоматически вовсе.",
            self.card,
        )
        body.setObjectName("warningBody")
        body.setWordWrap(True)
        v.addWidget(body)

        v.addStretch(1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.btn_ok = HoverButton("Понятно", self.card)
        self.btn_ok.setObjectName("primaryButton")
        self.btn_ok.clicked.connect(self.close_overlay)
        buttons.addWidget(self.btn_ok)
        v.addLayout(buttons)

    # --- Открытие / закрытие ------------------------------------------------
    def open(self) -> None:
        parent = self.parentWidget()
        # Снимок ДО показа оверлея — иначе в кадр попал бы он сам
        self._bg = _make_blurred(parent.grab())
        self.setGeometry(parent.rect())

        self.show()
        self.raise_()
        self.btn_ok.setFocus()

    def close_overlay(self) -> None:
        self.hide()

    # --- Отрисовка и геометрия ----------------------------------------------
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
