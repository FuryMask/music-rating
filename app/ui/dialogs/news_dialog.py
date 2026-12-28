"""Лента описаний выпусков Music Rating."""

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLayout, QTextEdit, QVBoxLayout, QWidget,
)

from app.services.updates import ReleaseNews
from app.ui.dialogs.dialog_card import DialogCard
from app.ui.widgets.glass import line_icon
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import SmoothScrollArea, fade_in
from app.version import VERSION


class _NewsFeed(SmoothScrollArea):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAccessibleName("История обновлений")
        self.verticalScrollBar().valueChanged.connect(self._scrolled)

    def reset(self) -> None:
        self._news = ReleaseNews()
        content = QWidget()
        self._items = QVBoxLayout(content)
        self._items.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self._items.setContentsMargins(0, 0, 6, 0)
        self._items.setSpacing(12)
        self._items.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._more = HoverButton("Показать ещё", content)
        self._more.setObjectName("newsMore")
        self._more.setIcon(line_icon("chevron-down", 16))
        self._more.setAutoDefault(False)
        self._more.clicked.connect(self._show_more)
        self._items.addWidget(self._more, 0, Qt.AlignmentFlag.AlignHCenter)
        self.setWidget(content)
        self._append_page()
        # Size once, so adding older entries never moves the dialog.
        self.setFixedHeight(min(380, max(86, self._items.sizeHint().height())))
        self.verticalScrollBar().setValue(0)

    def _entry(self, version: str, text: str) -> QFrame:
        card = QFrame()
        card.setObjectName("newsEntry")
        block = QVBoxLayout(card)
        block.setContentsMargins(18, 14, 18, 16)
        block.setSpacing(8)
        heading = QLabel(f"Версия {version}")
        heading.setObjectName("newsVersion")
        block.addWidget(heading)
        # Let the feed handle scrolling, including over long URLs.
        body = QTextEdit()
        body.setObjectName("newsBody")
        body.setReadOnly(True)
        body.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.document().setDocumentMargin(0)
        body.setPlainText(text)
        width = self.parentWidget().width() - 112  # отступы диалога, записи и скроллбара
        body.setLineWrapMode(QTextEdit.LineWrapMode.FixedPixelWidth)
        body.setLineWrapColumnOrWidth(width)
        body.document().setTextWidth(width)
        body.setFixedHeight(round(body.document().size().height()) + 2)
        body.viewport().installEventFilter(self)
        block.addWidget(body)
        return card

    def _append_page(self) -> None:
        for version, text in self._news.next_page():
            card = self._entry(version, text)
            self._items.insertWidget(self._items.count() - 1, card)
            if self.isVisible() and self.parentWidget().graphicsEffect() is None:
                fade_in(card)

        self._more.setVisible(self._news.has_more())
        if self._items.count() == 1:
            empty = QLabel("Новостей пока нет")
            empty.setObjectName("stepHint")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setFixedHeight(86)
            self._items.insertWidget(0, empty)

    def _show_more(self) -> None:
        self.setFocus()
        bar = self.verticalScrollBar()
        target = bar.value() + self.height() // 2
        self._append_page()
        QTimer.singleShot(0, self, lambda: bar.setValue(target))

    def _scrolled(self, value: int) -> None:
        if (self.isVisible() and value > 0 and self.verticalScrollBar().maximum() - value <= 40
                and self._news.has_more()):
            self._append_page()

    def eventFilter(self, obj, event) -> bool:
        if event.type() == QEvent.Type.Wheel and isinstance(obj.parent(), QTextEdit):
            self.wheelEvent(event)
            return True
        return super().eventFilter(obj, event)

    def wheelEvent(self, event) -> None:
        # Three short entries may fit without a scrollbar.
        delta = event.pixelDelta().y() or event.angleDelta().y()
        if delta < 0 and self.verticalScrollBar().maximum() == 0 and self._news.has_more():
            self._show_more()
            event.accept()
            return
        super().wheelEvent(event)


class NewsDialog(QDialog):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Новости")
        parent.installEventFilter(self)
        shell = QVBoxLayout(self)
        self.card = DialogCard(self)
        self.card.setFixedWidth(560)
        shell.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(24, 20, 24, 22)
        layout.setSpacing(18)

        header = QHBoxLayout()
        header.setSpacing(12)
        icon = QLabel()
        icon.setPixmap(line_icon("news", 30).pixmap(30, 30))
        header.addWidget(icon)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Новости")
        title.setObjectName("newsHeading")
        titles.addWidget(title)
        version = QLabel(f"Установлена версия {VERSION}")
        version.setObjectName("stepHint")
        titles.addWidget(version)
        header.addLayout(titles, 1)
        self.close_button = HoverButton(parent=self.card, outline_radius=11)
        self.close_button.setObjectName("profileCloseButton")
        self.close_button.setFixedSize(34, 34)
        self.close_button.setIcon(line_icon("close"))
        self.close_button.setIconSize(QSize(20, 20))
        self.close_button.setAutoDefault(False)
        self.close_button.setAccessibleName("Закрыть новости")
        self.close_button.setToolTip("Закрыть")
        self.close_button.clicked.connect(self.reject)
        header.addWidget(self.close_button)
        layout.addLayout(header)
        self.feed = _NewsFeed(self.card)
        layout.addWidget(self.feed)
        self.finished.connect(self._release_feed)

    def _release_feed(self) -> None:
        content = self.feed.takeWidget()
        if content is not None:
            content.deleteLater()

    def open(self) -> None:
        if self.isVisible():
            return
        self.feed.reset()
        self._fit()
        super().open()
        self.feed.setFocus()
        QTimer.singleShot(0, self, self._fit)

    def _fit(self) -> None:
        parent = self.parentWidget()
        self.setGeometry(QRect(parent.mapToGlobal(QPoint()), parent.size()))

    def eventFilter(self, obj, event) -> bool:
        if obj is self.parentWidget() and self.isVisible() and event.type() in (
                QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange):
            self._fit()
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 130))
        painter.end()
