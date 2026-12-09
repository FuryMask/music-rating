"""Логотип и центрированный поиск в верхней полосе."""

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QWidget,
)

from app.ui.widgets.glass import line_icon, paint_glass
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.recap_brand import RecapBrand

TOP_BAR_HEIGHT = 64   # высота полосы
SEARCH_WIDTH = 440    # ширина поля поиска


class TopBar(QWidget):
    """Полоса сверху: логотип слева и поле поиска по центру."""

    def __init__(self, parent: QWidget | None = None, *, recap_year: int | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("topBar")
        self.setFixedHeight(TOP_BAR_HEIGHT)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(0)

        # --- Левая колонка: логотип ---
        self.logo = RecapBrand(recap_year, self)
        self.logo.setFixedSize(self.logo.sizeHint())
        mark = QLabel(self)
        mark.setObjectName("brandMark")
        mark.setFixedSize(34, 34)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setPixmap(line_icon("note", 21).pixmap(21))

        self.left_side = QWidget(self)
        self.left_side.setObjectName("topBarSide")
        left_layout = QHBoxLayout(self.left_side)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(10)
        left_layout.addWidget(mark)
        left_layout.addWidget(self.logo)
        left_layout.addStretch(1)
        self.cloud_button = HoverButton(parent=self, outline_radius=12)
        self.cloud_button.setObjectName("listenControl")
        self.cloud_button.setFixedSize(36, 36)
        self.cloud_button.setIcon(line_icon("update"))
        self.cloud_button.setIconSize(QSize(20, 20))
        self.cloud_button.setToolTip("Сравнить облачную и локальную базы")
        self.cloud_button.setAccessibleName(self.cloud_button.toolTip())
        side_width = max(self.logo.sizeHint().width() + 52, self.cloud_button.sizeHint().width() + 10)
        self.left_side.setFixedWidth(side_width)

        # --- Поле ввода (будущая строка поиска) ---
        self.search_input = QLineEdit(self)
        self.search_input.setObjectName("searchInput")
        self.search_input.setPlaceholderText("Найти альбом или исполнителя")
        self.search_input.setAccessibleName("Поиск по медиатеке")
        self.search_input.setFixedWidth(SEARCH_WIDTH)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.addAction(line_icon("search"), QLineEdit.ActionPosition.LeadingPosition)

        layout.addWidget(self.left_side)
        layout.addWidget(self.search_input, 1, Qt.AlignmentFlag.AlignCenter)
        right_side = QWidget(self)
        right_side.setFixedWidth(side_width)
        right_layout = QHBoxLayout(right_side)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addStretch(1)
        right_layout.addWidget(self.cloud_button)
        layout.addWidget(right_side)

    def paintEvent(self, event) -> None:
        paint_glass(self, 22)
