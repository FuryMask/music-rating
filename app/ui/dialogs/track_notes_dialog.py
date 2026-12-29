"""Облачные заметки к альбому и к отдельным моментам трека."""

from uuid import uuid4

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar,
    QSizePolicy, QTextEdit, QVBoxLayout, QWidget,
)

from app.models import Album
from app.services.shared_library import shared_album_notes_key, shared_track_key
from app.services.track_notes import MAX_BODY, TrackNote, parse_time, time_label
from app.ui.widgets.hoverable import HoverButton
from app.ui.dialogs.dialog_card import DialogCard
from app.ui.widgets.motion import SmoothScrollArea
from app.ui.widgets.note_markers import NoteTimeButton


def _label(text: str, style: str = "") -> QLabel:
    label = QLabel()
    label.setObjectName(style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    return label


def _button(layout, text, action, style="ghostButton"):
    button = HoverButton(text)
    button.setObjectName(style)
    button.setAutoDefault(False)
    button.clicked.connect(lambda: action())
    layout.addWidget(button)
    return button


class TrackNotesDialog(QDialog):
    notes_changed = Signal(object, object)
    seek_requested = Signal(object, int)

    def __init__(self, parent, account) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.account = account
        self._generation = 0
        self._writing = False
        self._seekable_track = None
        self._notes: list[TrackNote] = []
        self._page = None
        self._back = None
        parent.installEventFilter(self)

        shell = QVBoxLayout(self)
        self.card = DialogCard(self)
        self.card.setFixedWidth(560)
        shell.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        self.layout_card = QVBoxLayout(self.card)
        self.layout_card.setContentsMargins(26, 22, 26, 22)
        self.layout_card.setSpacing(12)
        self.heading = _label("", "notesHeading")
        self.track = _label("", "stepHint")
        self.track.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.layout_card.addWidget(self.heading)
        self.layout_card.addWidget(self.track)
        self.progress = QProgressBar()
        self.progress.setObjectName("taskProgress")
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(6)
        self.layout_card.addWidget(self.progress)
        self.status = _label("", "stepHint")
        self.status.setWordWrap(True)
        self.layout_card.addWidget(self.status)

    def open_album(self, album: Album) -> None:
        if album is None or self.isVisible():
            return
        title = "   ·   ".join(filter(None, (album.title, ", ".join(album.artist_names))))
        self._open(shared_album_notes_key(album), title, album_mode=True)

    def open_track(self, album: Album, index: int, position_ms: int = 0,
                   duration_ms: int = 0, *, read_only: bool = False) -> None:
        if self.isVisible() or not 0 <= index < len(album.tracks):
            return
        # Снимок до сетевого запроса: плеер может уйти на следующий трек.
        title = f"{index + 1:02d}   {album.tracks[index].title}   ·   {album.title}"
        self._open(shared_track_key(album, index), title, position_ms=position_ms,
                   duration_ms=duration_ms, read_only=read_only)

    def _open(self, key: tuple[str, str], title: str, *, album_mode: bool = False,
              position_ms: int = 0, duration_ms: int = 0, read_only: bool = False) -> None:
        self._album_mode = album_mode
        self.setWindowTitle("Заметки к альбому" if album_mode else "Заметки к треку")
        self._key = key
        self._position = max(0, position_ms // 1000)
        self._duration = max(0, duration_ms // 1000)
        self._read_only = read_only
        self._notes = []
        self.track.setToolTip(title)
        self.track.setText(self.track.fontMetrics().elidedText(title, Qt.TextElideMode.ElideRight, 500))
        self._fit()
        self._load()
        super().open()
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
        painter.fillRect(self.rect(), QColor(0, 0, 0, 120))
        painter.end()

    def reject(self) -> None:
        if self._writing:
            return
        if self._back is not None:
            self._back()
            return
        self._generation += 1
        super().reject()

    def _screen(self, title: str, *, back=None):
        self.heading.setText(title)
        self._back = back
        self.status.hide()
        self.progress.hide()
        if self._page is not None:
            self._page.hide()
            self.layout_card.removeWidget(self._page)
            self._page.deleteLater()
        self._page = QWidget(self.card)
        layout = QVBoxLayout(self._page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        self.layout_card.addWidget(self._page)
        self.card.reveal_content(self._page, self.heading)
        self._page.show()
        return layout

    def _actions(self, layout, primary="", action=None):
        row = QHBoxLayout()
        layout.addLayout(row)
        _button(row, "Назад" if self._back else "Закрыть", self.reject)
        row.addStretch()
        if action:
            return _button(row, primary, action, "primaryButton")

    def _message(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _run(self, action, done, *, writing=False) -> None:
        self._generation += 1
        request = self._generation
        self._writing = writing
        self._page.setEnabled(not writing)
        self.progress.show()
        self._message("Сохранение…" if writing else "Загрузка заметок…")

        def finish(result=None, error=""):
            if request != self._generation:
                return
            self._writing = False
            self._page.setEnabled(True)
            self.progress.hide()
            self._message(error)
            if not error:
                done(result)
            elif not writing:
                layout = self._screen(self.windowTitle())
                self._message(error)
                self._actions(layout, "Повторить", self._load)

        self.account.run_notes(self._user, action, finish, lambda error: finish(error=error))

    def _load(self) -> None:
        session = self.account.catalog_session()
        self._user = session.user_id if session else ""
        key = self._key
        layout = self._screen(self.windowTitle())
        self._actions(layout)
        if not session:
            self._message("Для доступа к заметкам войдите в Music Rating.")
            return
        self._run(lambda api: api.load(key), self._loaded)

    def _loaded(self, notes) -> None:
        self._notes = notes
        self.notes_changed.emit(self._key, self._notes)
        if not notes and not self._read_only:
            self._edit()
        else:
            self._list()

    def set_seekable_track(self, key: tuple[str, str] | None) -> None:
        self._seekable_track = key
        if self._page is not None and self.isVisible():
            for button in self._page.findChildren(NoteTimeButton):
                button.set_available(key == self._key)

    def _seek(self, seconds: int) -> None:
        if self._seekable_track == self._key:
            self.seek_requested.emit(self._key, seconds)
            self.reject()

    def _list(self) -> None:
        layout = self._screen(self.windowTitle())
        if self._notes:
            area = SmoothScrollArea()
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            content = QWidget()
            items = QVBoxLayout(content)
            items.setContentsMargins(0, 0, 6, 0)
            items.setSpacing(9)
            members = self.account.rating_members()
            for note in self._notes:
                box = QFrame()
                box.setObjectName("trackNote")
                block = QVBoxLayout(box)
                block.setContentsMargins(14, 10, 14, 12)
                header = QHBoxLayout()
                if not self._album_mode:
                    timing = NoteTimeButton("noteTime")
                    timing.set_time(note.position_s)
                    timing.set_available(self._key == self._seekable_track)
                    timing.clicked.connect(lambda _, seconds=note.position_s: self._seek(seconds))
                    header.addWidget(timing)
                author = _label(members.get(note.author_id) or note.author_name, "noteAuthor")
                author.setToolTip(author.text())
                author.setMinimumWidth(1)
                header.addWidget(author, 1)
                if not self._read_only and note.author_id == self._user:
                    _button(header, "Изменить", lambda n=note: self._edit(n), "noteAction")
                    _button(header, "Удалить", lambda n=note: self._confirm(n), "noteRemove")
                block.addLayout(header)
                # QTextEdit переносит и длинные ссылки без пробелов. Прокрутка
                # общая у списка, высоту текста берём из раскладки документа.
                message = QTextEdit()
                message.setObjectName("noteText")
                message.setFrameShape(QFrame.Shape.NoFrame)
                message.setReadOnly(True)
                message.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                message.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
                message.document().setDocumentMargin(0)
                message.setPlainText(note.body)
                message.setLineWrapMode(QTextEdit.LineWrapMode.FixedPixelWidth)
                text_width = self.card.width() - 98  # поля карточки, области прокрутки и заметки
                message.setLineWrapColumnOrWidth(text_width)
                message.document().setTextWidth(text_width)
                message.setFixedHeight(round(message.document().size().height()) + 2)
                block.addWidget(message)
                items.addWidget(box)
            items.addStretch()
            area.setWidget(content)
            area.setFixedHeight(min(260, max(102, content.sizeHint().height() + 10)))
            layout.addWidget(area)
        else:
            self._message("К этому альбому пока нет заметок." if self._album_mode
                          else "К этому треку пока нет заметок.")
        self._actions(layout, "Новая заметка", None if self._read_only else self._edit)

    def _edit(self, note: TrackNote | None = None) -> None:
        self._original = note
        self._note_id = note.id if note else str(uuid4())
        heading = "Изменить заметку" if note else "Новая заметка"
        if self._album_mode:
            heading += " к альбому"
        layout = self._screen(heading, back=self._list if self._notes else None)
        line = QHBoxLayout()
        self.time_input = None
        if self._album_mode:
            line.addWidget(_label("Комментарий", "fieldLabel"))
        else:
            line.addWidget(_label("Время", "fieldLabel"))
            self.time_input = QLineEdit(time_label(note.position_s if note else self._position))
            self.time_input.setAccessibleName("Время, минуты и секунды")
            self.time_input.setFixedWidth(92)
            self.time_input.setMaxLength(7)
            self.time_input.setAlignment(Qt.AlignmentFlag.AlignCenter)
            line.addWidget(self.time_input)
            line.addWidget(_label("мин:сек", "stepHint"))
        line.addStretch()
        self.counter = _label("", "stepHint")
        line.addWidget(self.counter)
        layout.addLayout(line)
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("noteEditor")
        self.editor.setAccessibleName("Комментарий")
        self.editor.setPlaceholderText("Что запомнилось в альбоме?" if self._album_mode
                                       else "Что запомнилось в этом моменте?")
        self.editor.setFixedHeight(130)
        self.editor.setPlainText(note.body if note else "")
        layout.addWidget(self.editor)
        self.save_button = self._actions(layout, "Сохранить", self._save)
        self.editor.textChanged.connect(self._validate)
        if self.time_input is not None:
            self.time_input.textChanged.connect(self._validate)
        self._validate()
        self.editor.setFocus()

    def _seconds(self) -> int:
        # В общей таблице позиция обязательна. Заметки к альбому сортируются по дате.
        return parse_time(self.time_input.text(), self._duration) if self.time_input is not None else 0

    def _validate(self) -> None:
        body = self.editor.toPlainText().strip()
        self.counter.setText(f"{len(body)} / {MAX_BODY}")
        try:
            self._seconds()
            error = "Сократите комментарий." if len(body) > MAX_BODY else ""
        except ValueError as exc:
            error = str(exc)
        self.save_button.setEnabled(bool(body) and not error)
        self._message(error)

    def _save(self) -> None:
        key, original, note_id = self._key, self._original, self._note_id
        body = self.editor.toPlainText().strip()
        position = self._seconds()
        self._run(lambda api: api.save(key, note_id, original, position, body),
                  self._saved, writing=True)

    def _confirm(self, note: TrackNote) -> None:
        layout = self._screen("Удалить заметку?", back=self._list)
        excerpt = " ".join(note.body.split())
        preview = _label(excerpt if self._album_mode else f"{time_label(note.position_s)}   ·   {excerpt}")
        preview.setMinimumWidth(1)
        preview.setText(preview.fontMetrics().elidedText(preview.text(), Qt.TextElideMode.ElideRight, 485))
        layout.addWidget(preview)
        self._actions(layout, "Удалить", lambda: self._run(
            lambda api: api.remove(note), self._deleted, writing=True))

    def _deleted(self, removed: TrackNote) -> None:
        self._notes = [n for n in self._notes if n.id != removed.id]
        self.notes_changed.emit(self._key, self._notes)
        self._list()

    def _saved(self, saved: TrackNote) -> None:
        self._notes = [n for n in self._notes if n.id != saved.id] + [saved]
        self._notes.sort(key=lambda n: (n.position_s, n.created_at, n.id))
        self.notes_changed.emit(self._key, self._notes)
        self._list()
        self._message("Заметка сохранена в облаке.")
