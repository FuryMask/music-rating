"""Предупреждение после автоматической загрузки альбома с Deezer.

По ТЗ: после открытия мастера с заполненными данными вылезает ещё
одно окно (по стилю — как при создании треков: блюр-фон мастера +
плавное появление на месте) с предупреждением об ошибках.

    Внимание!                                   (жёлтым цветом)
    Автоматическая загрузка может допускать ошибки, настоятельно
    рекомендуется проверить все данные.         (белым)

Кнопка «Понятно» закрывает окно и ОТКРЫВАЕТ СЛЕДУЮЩЕЕ — окно-совет
о жёлтых/красных пометках (см. dialogs/autofill_tip_dialog.py,
сигнал accepted). Esc закрывает предупреждение с тем же результатом
(порядок обрабатывает create_album._handle_escape).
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

CARD_SIZE = (440, 230)


class AutofillWarningOverlay(QWidget):
    """Оверлей-предупреждение поверх мастера создания альбома."""

    accepted = Signal()  # окно закрыто кнопкой — пора показать совет

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("warningOverlay")
        self._bg: QPixmap | None = None

        self.card = DialogCard(self, CARD_SIZE)

        v = QVBoxLayout(self.card)
        v.setContentsMargins(24, 22, 24, 22)
        v.setSpacing(12)

        title = QLabel("Внимание!", self.card)
        title.setObjectName("warningTitle")
        v.addWidget(title)

        body = QLabel(
            "Автоматическая загрузка может допускать ошибки, "
            "настоятельно рекомендуется проверить все данные.",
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
        self.btn_ok.clicked.connect(self._accept)
        buttons.addWidget(self.btn_ok)
        v.addLayout(buttons)

    def _accept(self) -> None:
        self.close_overlay()
        self.accepted.emit()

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
