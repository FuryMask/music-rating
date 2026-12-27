"""Панель отбора и сортировки карточек медиатеки."""

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from app.ui.widgets.combo_box import DarkComboBox
from app.ui.widgets.glass import line_icon
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import FAST_MS, fade_in


class _Selector(DarkComboBox):
    def __init__(self, caption: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName(caption)
        self.setSizeAdjustPolicy(self.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMaxVisibleItems(12)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.currentTextChanged.connect(self.setToolTip)

    def set_options(self, choices: list[tuple[str | int | None, str]], selected: str | int | None) -> None:
        with QSignalBlocker(self):
            self.clear()
            for value, label in choices:
                self.addItem(label, value)
                self.setItemData(self.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
            self.setCurrentIndex(max(0, self.findData(selected)))
        self.setToolTip(self.currentText())

    def wheelEvent(self, event) -> None:
        # При прокрутке медиатеки случайно не меняем выбор под курсором.
        event.ignore()


class CollectionFilters(QWidget):
    changed = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("collectionFilters")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(14)
        bar = QHBoxLayout()
        bar.setSpacing(8)
        layout.addLayout(bar)

        self.toggle = HoverButton("Фильтры · 0", self)
        self.toggle.setObjectName("filterToggle")
        self.toggle.setIcon(line_icon("filters", 17))
        self.toggle.setIconSize(QSize(17, 17))
        self.toggle.setCheckable(True)
        # Оставляем место под счётчик, в том числе до первого выбора.
        self.toggle.setMinimumWidth(self.toggle.sizeHint().width())
        self.toggle.setText("Фильтры")
        self.toggle.toggled.connect(self._toggle_panel)
        bar.addWidget(self.toggle)
        self.reset = HoverButton("Сбросить", self)
        self.reset.setObjectName("filterReset")
        self.reset.clicked.connect(self._reset)
        bar.addWidget(self.reset)
        bar.addStretch()
        self.count = QLabel(self)
        self.count.setObjectName("stepHint")
        bar.addWidget(self.count)
        self.sort = _Selector("Сортировка", self)
        self.sort.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.sort.setFixedWidth(184)
        self.sort.currentIndexChanged.connect(self.changed)
        bar.addWidget(self.sort)

        self.panel = QWidget(self)
        self.panel.hide()
        self.grid = QGridLayout(self.panel)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(10)
        for column in range(3):
            self.grid.setColumnStretch(column, 1)
        layout.addWidget(self.panel)
        self.fields: dict[str, _Selector] = {}

    def configure(self, fields, sorting, selected: dict[str, str | int], expanded: bool) -> None:
        """Состав и значения фильтров задаёт открытый раздел."""
        while self.grid.count():
            field = self.grid.takeAt(0).widget()
            field.hide()
            field.deleteLater()
        self.fields.clear()
        for index, (key, caption, choices) in enumerate(fields):
            holder = QWidget(self.panel)
            layout = QVBoxLayout(holder)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(4)
            label = QLabel(caption, holder)
            label.setObjectName("fieldLabel")
            layout.addWidget(label)
            combo = _Selector(caption, holder)
            combo.set_options(choices, selected.get(key))
            combo.currentIndexChanged.connect(self.changed)
            label.setBuddy(combo)
            layout.addWidget(combo)
            self.fields[key] = combo
            self.grid.addWidget(holder, index // 3, index % 3)
        self.sort.set_options(sorting, selected.get("sort"))
        with QSignalBlocker(self.toggle):
            self.toggle.setChecked(expanded)
        self.panel.setVisible(expanded)

    def _toggle_panel(self, expanded: bool) -> None:
        self.panel.setVisible(expanded)
        if expanded:
            fade_in(self.panel, FAST_MS)

    def values(self) -> dict[str, str | int]:
        selected = {key: combo.currentData() for key, combo in self.fields.items()
                    if combo.currentIndex() > 0}
        if self.sort.currentIndex() > 0:
            selected["sort"] = self.sort.currentData()
        return selected

    def show_count(self, shown: int, total: int) -> None:
        active = sum(combo.currentIndex() > 0 for combo in self.fields.values())
        self.toggle.setText(f"Фильтры · {active}" if active else "Фильтры")
        self.reset.setVisible(bool(active or self.sort.currentIndex() > 0))
        self.count.setText(f"{shown} из {total}" if active else "")

    def _reset(self) -> None:
        for combo in (*self.fields.values(), self.sort):
            with QSignalBlocker(combo):
                combo.setCurrentIndex(0)
            combo.setToolTip(combo.currentText())
        self.changed.emit()
