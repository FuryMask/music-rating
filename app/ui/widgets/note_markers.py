"""Отметки над шкалой трека и всплывающая карточка с реакциями."""

from PySide6.QtCore import QEvent, QPoint, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QTextEdit, QVBoxLayout

from app.services.cloud_library import CloudError
from app.services.shared_library import shared_track_key
from app.services.track_notes import REACTIONS, TrackNote, time_label
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import fade_in


class NoteTimeButton(HoverButton):
    """Тайминг остаётся читаемым, даже когда перемотка недоступна."""

    def __init__(self, style: str) -> None:
        super().__init__(outline_radius=6)
        self.setObjectName(style)
        self.setAutoDefault(False)

    def set_time(self, seconds: int) -> None:
        self.setText(time_label(seconds))
        self.setAccessibleName(f"Перейти к {self.text()}")

    def set_available(self, available: bool) -> None:
        self.setEnabled(available)
        self.setCursor(Qt.CursorShape.PointingHandCursor if available else Qt.CursorShape.ArrowCursor)
        self.setToolTip("Перейти к этому моменту" if available else "Перемотка этого трека недоступна")


class _Marker(QPushButton):
    hovered = Signal()
    left = Signal()

    def __init__(self, parent, notes: list[TrackNote]) -> None:
        super().__init__(parent)
        self.notes = notes
        self.setObjectName("noteMarker")
        self.setFixedSize(12, 12)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"Заметки · {time_label(notes[0].position_s)} · {len(notes)}")

    def enterEvent(self, event) -> None:
        super().enterEvent(event)
        self.hovered.emit()

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self.left.emit()


class NoteMarkers(QFrame):
    """Карточка живёт поверх плеера, отметки — рядом с ползунком, даже без перемотки."""

    _received = Signal(int, object)

    def __init__(self, player, slider, dialog) -> None:
        super().__init__(player)
        self.hide()
        self.setObjectName("notePopup")
        self.setFixedWidth(320)
        self.slider = slider
        self.timeline = slider.parentWidget()
        self._dialog = dialog
        self.account = dialog.account if dialog else None
        self._user = ""
        self._key = None
        self._generation = 0
        self._request = 0
        self._duration = 0
        self._notes = []
        self.dots = []
        self._anchor = None
        self._index = 0
        self._pinned = False
        self._refresh = QTimer(self, singleShot=True)
        self._refresh.timeout.connect(self._load)
        self._leave = QTimer(self, singleShot=True, interval=260)
        self._leave.timeout.connect(self.dismiss)
        self._received.connect(self._loaded, Qt.ConnectionType.QueuedConnection)
        if dialog:
            dialog.notes_changed.connect(self._changed)
            dialog.seek_requested.connect(self._seek)
            self.account.session_changed.connect(self._account_changed)
        slider.installEventFilter(self)
        self.timeline.installEventFilter(self)
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        header.setSpacing(5)
        self.time = NoteTimeButton("markerTime")
        self.time.clicked.connect(self._seek_current)
        header.addWidget(self.time)
        self.author = QLabel()
        self.author.setTextFormat(Qt.TextFormat.PlainText)
        self.author.setObjectName("markerAuthor")
        self.author.setMinimumWidth(1)
        header.addWidget(self.author, 1)
        self.prev = self._button(header, "‹", "Предыдущая заметка", lambda: self._show_note(-1))
        self.number = QLabel()
        self.number.setObjectName("markerHint")
        header.addWidget(self.number)
        self.next = self._button(header, "›", "Следующая заметка", lambda: self._show_note(1))
        self._button(header, "×", "Закрыть", self.dismiss)
        layout.addLayout(header)

        self.body = QTextEdit()
        self.body.setReadOnly(True)
        self.body.setFrameShape(QFrame.Shape.NoFrame)
        self.body.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        self.body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.body.document().setDocumentMargin(0)
        self.body.viewport().installEventFilter(self)
        self.body.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.body)
        self.hint = QLabel()
        self.hint.setObjectName("markerHint")
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        self.hint.setWordWrap(True)
        self.hint.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.hint)
        reactions = QHBoxLayout()
        self.buttons = {}
        for kind, emoji in REACTIONS.items():
            button = HoverButton(emoji, self, outline_radius=10)
            button.setObjectName("noteReaction")
            button.setCheckable(True)
            button.setFixedHeight(34)
            button.clicked.connect(lambda _, k=kind: self._react(k))
            reactions.addWidget(button, 1)
            self.buttons[kind] = button
        layout.addLayout(reactions)

    def _button(self, row, text, label, action):
        button = HoverButton(text, self, outline_radius=8)
        button.setObjectName("markerControl")
        button.setFixedSize(23, 23)
        button.setAccessibleName(label)
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    def set_track(self, album=None, index=-1) -> None:
        self._key = shared_track_key(album, index) if self.account and index >= 0 else None
        self._account_changed(self.account.catalog_session() if self.account else None, reset=True)

    def _account_changed(self, session, reset=False) -> None:
        user = session.user_id if session else ""
        if reset or self._user != user:
            self._user = user
            self._generation += 1
            self._refresh.stop()
            self._notes = []
            self._sync_seek()
            self._place_dots()
        self.resume()

    def _sync_seek(self) -> None:
        key = self._key if self._user and self.slider.isEnabled() else None
        self.time.set_available(key is not None)
        if self._dialog:
            self._dialog.set_seekable_track(key)

    def _seek_current(self) -> None:
        if self._anchor is not None:
            self._seek(self._key, self.note.position_s)

    def _seek(self, key, seconds: int) -> None:
        if not key or key != self._key or not self._user or not self.slider.isEnabled():
            return
        self.dismiss()
        # Тот же путь, что при перемотке стрелками, включая автопаузу.
        self.slider.setValue(seconds * 1000)

    def _load(self) -> None:
        if not self._key or not self._user or not self.parentWidget().isVisible():
            return
        if self.isVisible():
            self._refresh.start(5000)
            return
        api = self.account.notes_reader()
        if not api:
            self._refresh.start(5000)
            return
        self._generation += 1
        generation, key, report = self._generation, self._key, self._received.emit

        def read():
            try:
                notes = api.load(key)
            except CloudError:
                notes = None
            try:
                report(generation, notes)
            except RuntimeError:
                pass  # Плеер уже закрыт.

        QThreadPool.globalInstance().start(read)

    def _loaded(self, generation, notes) -> None:
        if generation != self._generation:
            return
        if notes is not None and notes != self._notes and not self.isVisible():
            self._notes = notes
            self._place_dots()
        self._refresh.start(30000)

    def _changed(self, key, notes) -> None:
        if self._key == key and self._user:
            self._generation += 1
            self._notes = list(notes)
            self._place_dots()
            self._refresh.start(30000)

    def resume(self) -> None:
        if self._key and self._user and self.parentWidget().isVisible():
            self._refresh.start(180)

    def set_duration(self, duration: int) -> None:
        self._duration = duration
        self._place_dots()

    def _place_dots(self) -> None:
        self.dismiss()
        for dot in self.dots:
            dot.hide()
            dot.deleteLater()
        self.dots.clear()
        if self._duration <= 0 or not self._notes:
            return
        groups = []
        span = max(1, self.slider.width() - 12)
        for note in self._notes:
            x = round(span * min(1, note.position_s * 1000 / self._duration))
            if not groups or x - groups[-1][0] >= 14:
                groups.append((x, []))
            groups[-1][1].append(note)
        for x, notes in groups:
            dot = _Marker(self.timeline, notes)
            dot.move(self.slider.x() + x, self.slider.y() - 5)
            dot.hovered.connect(lambda d=dot: self._preview(d))
            dot.left.connect(self._schedule_hide)
            dot.clicked.connect(lambda _, d=dot: self._open_dot(d))
            dot.show()
            dot.raise_()
            self.dots.append(dot)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.slider and event.type() == QEvent.Type.EnabledChange:
            self._sync_seek()
        elif watched is self.slider and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._place_dots()
        elif watched is self.timeline and event.type() == QEvent.Type.Move:
            if self.isVisible():
                self._fit()
        elif (event.type() == QEvent.Type.MouseButtonRelease and watched is self.body.viewport()
              and event.button() == Qt.MouseButton.LeftButton):
            self._open_reactions()
            return True
        return super().eventFilter(watched, event)

    def _preview(self, dot) -> None:
        self._leave.stop()
        if self._anchor is dot:
            return
        self._anchor = dot
        self._index = 0
        self._show_note(0)
        fade_in(self)
        self.show()
        self.raise_()

    def _open_dot(self, dot) -> None:
        self._preview(dot)
        self._open_reactions()

    def _show_note(self, step: int) -> None:
        self._request += 1
        self._pinned = False
        notes = self._anchor.notes
        self._index = (self._index + step) % len(notes)
        self.note = notes[self._index]
        for widget in (self.prev, self.number, self.next):
            widget.setVisible(len(notes) > 1)
        self.number.setText(f"{self._index + 1}/{len(notes)}")
        self.time.set_time(self.note.position_s)
        name = self.account.rating_members().get(self.note.author_id) or self.note.author_name
        self.author.setText(self.author.fontMetrics().elidedText(
            name, Qt.TextElideMode.ElideRight, 115 if len(notes) > 1 else 185))
        self.author.setToolTip(name)
        self.body.setPlainText(self.note.body)
        self.body.document().setTextWidth(self.width() - 50)
        self.body.setFixedHeight(min(122, round(self.body.document().size().height()) + 4))
        self.body.verticalScrollBar().setValue(0)
        for button in self.buttons.values():
            button.hide()
        self._hint("Нажмите, чтобы поставить реакцию")

    def _fit(self) -> None:
        self.layout().activate()
        self.setFixedHeight(self.layout().sizeHint().height())
        pos = self._anchor.mapTo(self.parentWidget(), QPoint(6, 0))
        left = max(8, min(pos.x() - self.width() // 2, self.parentWidget().width() - self.width() - 8))
        self.move(left, max(8, pos.y() - self.height() - 5))

    def _hint(self, message: str) -> None:
        self.hint.setText(message)
        self.hint.setVisible(bool(message))
        self._fit()

    def _schedule_hide(self) -> None:
        if not self._pinned:
            self._leave.start()

    def enterEvent(self, event) -> None:
        self._leave.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._schedule_hide()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        event.accept()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._open_reactions()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def dismiss(self) -> None:
        self._request += 1
        self._leave.stop()
        self._anchor = None
        self._pinned = False
        self.hide()

    def outside_press(self, widget) -> None:
        if (self.isVisible() and widget is not self and not self.isAncestorOf(widget)
                and widget is not self._anchor):
            self.dismiss()

    def _open_reactions(self) -> None:
        if self._pinned or not self._anchor:
            return
        self._pinned = True
        self._leave.stop()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._hint("Загрузка реакций…")
        note = self.note
        self._run(lambda api: api.reactions(note))

    def _react(self, kind) -> None:
        note = self.note
        active = self._user not in self._reactions[kind]
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        self._paint_reactions(busy=True)

        def update(api):
            api.set_reaction(note, kind, active)
            return api.reactions(note)

        self._run(update)

    def _run(self, operation) -> None:
        self._request += 1
        request = self._request

        def ready(reactions):
            if request == self._request:
                self._reactions = reactions
                self._paint_reactions()
                self._hint("")

        def failed(message):
            if request == self._request:
                self._pinned = False
                for button in self.buttons.values():
                    button.hide()
                self._hint(message + " Нажмите, чтобы повторить.")

        self.account.run_notes(self._user, operation, ready, failed)

    def _paint_reactions(self, busy=False) -> None:
        for kind, button in self.buttons.items():
            users = self._reactions[kind]
            button.setChecked(self._user in users)
            button.setEnabled(not busy)
            emoji = REACTIONS[kind]
            button.setText(f"{emoji}  {len(users)}" if users else emoji)
            action = "Убрать" if button.isChecked() else "Поставить"
            button.setToolTip(f"{action} реакцию {emoji}")
            button.setAccessibleName(button.toolTip())
            button.show()
