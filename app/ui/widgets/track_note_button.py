"""Заголовок трека и кнопка заметок для обеих таблиц."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy

from app.ui.widgets.glass import line_icon
from app.ui.widgets.hoverable import HoverButton


def add_track_title(layout: QHBoxLayout, title: str, action=None) -> None:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(title)
    if action is None:
        label.setObjectName("rateHeadTitle")
        layout.addWidget(label, 1)
        return
    label.setObjectName("trackRowTitle")
    label.setToolTip(title)
    label.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(1)
    layout.addWidget(label)
    button = HoverButton(outline_radius=8)
    button.setObjectName("trackNoteButton")
    button.setFixedSize(28, 28)
    button.setIcon(line_icon("memo", 17))
    button.setIconSize(QSize(17, 17))
    button.setToolTip("Заметки к треку")
    button.setAccessibleName(f"Заметки к треку «{title}»")
    button.clicked.connect(action)
    layout.addWidget(button)
    layout.addStretch(1)
