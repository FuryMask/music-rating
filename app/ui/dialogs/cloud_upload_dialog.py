"""Connect an account and exchange records with the shared library."""

import json
import sqlite3
from time import monotonic, time
from uuid import UUID

from shiboken6 import isValid
from PySide6.QtCore import (
    QEvent, QPoint, QRect, QRegularExpression, QSettings, QThreadPool, QTimer, Qt, Signal, SignalInstance,
)
from PySide6.QtGui import QColor, QPainter, QPixmap, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QStackedWidget,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from app.services.cloud_library import CloudError, CloudLibrary, CloudSession, snapshot_library
from app.services.network_feedback import with_vpn_hint
from app.services.shared_library import (
    BASELINE, baseline, comparison_items, download_plan, member_avatars, member_names,
    unconfirmed_removals, upload_plan,
)
from app.services.windows_credentials import protect_secret, unprotect_secret
from app.store import STORE
from app.theme import BG_MAIN, themed_color
from app.ui.dialogs.exit_confirm_dialog import _make_blurred
from app.ui.widgets.glass import line_icon
from app.services.track_notes import TrackNotes
from app.ui.widgets.hoverable import HoverButton
from app.ui.dialogs.dialog_card import DialogCard
from app.ui.widgets.task_progress import TaskProgressBar

_SESSION_KEY = "CloudSession/current"
_SESSION_MIGRATED_KEY = "CloudSession/migrated"


class CloudUploadDialog(QDialog):
    _finished = Signal(object, object)
    _progress_changed = Signal(int)
    _poll_finished = Signal(object, object)
    _session_refreshed = Signal(object)
    comparison_finished = Signal()
    library_downloaded = Signal(int)
    members_changed = Signal(object)
    annual_recaps_changed = Signal()
    session_changed = Signal(object)
    display_name_finished = Signal(str)
    avatar_finished = Signal(str)
    sign_in_required = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle("Загрузка в облако")
        self._background: QPixmap | None = None
        self._cloud = CloudLibrary()
        self._session: CloudSession | None = None
        self._settings = QSettings(QSettings.defaultFormat(), QSettings.Scope.UserScope,
                                   "Music Rating", "Music Rating")
        self._members: dict[str, str] = {}
        self._member_avatars: dict[str, str] = {}
        self._annual_recaps: dict[int, list[dict]] = {}
        self._next_recap_poll = 0.0
        self._polling = False
        self._deferred_operation = None
        self._continuation = None
        self._failure_callback = None
        self._carry_out_upload = False
        self._action = "upload"
        self._auth_only = False
        self._compare_after_sign_in = False
        self._differences = []
        self.finished.connect(self._on_dialog_closed, Qt.ConnectionType.QueuedConnection)
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)
        self._progress_changed.connect(self._show_progress, Qt.ConnectionType.QueuedConnection)
        self._poll_finished.connect(self._on_polled, Qt.ConnectionType.QueuedConnection)
        self._session_refreshed.connect(self._save_session, Qt.ConnectionType.QueuedConnection)
        self._poll_timer = QTimer(self, interval=20000)
        self._poll_timer.timeout.connect(self.poll)

        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        self.card = DialogCard(self)
        self.card.setFixedWidth(510)
        shell.addWidget(self.card, 0, Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(14)
        self.confirm_title = QLabel("Переместить все локальные данные в облако?", self.card)
        self.confirm_title.setObjectName("warningTitle")
        self.confirm_title.setWordWrap(True)
        layout.addWidget(self.confirm_title)
        self.pages = QStackedWidget(self.card)
        layout.addWidget(self.pages)
        self.confirm = self._make_confirm()
        self.sign_in = self._make_sign_in()
        self.verify_email = self._make_verify_email()
        self.preview = self._make_preview()
        self.fetch_page = self._make_fetch_page()
        self.upload_success = self._make_upload_success()
        self.status = QLabel(self.card)
        self.status.setObjectName("warningBody")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.hide()
        layout.addWidget(self.status)
        self.progress = TaskProgressBar(self.card)
        layout.addWidget(self.progress)
        parent.installEventFilter(self)
        self._restore_session()

    def _make_confirm(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        text = QLabel("Локальная копия сохранится. Загруженные записи будут видны участникам общей библиотеки.", page)
        text.setObjectName("warningBody")
        text.setWordWrap(True)
        layout.addWidget(text)
        row = QHBoxLayout()
        self.no_button = self._button("Нет", self.reject, row)
        row.addStretch(1)
        self.preview_button = self._button("Предосмотр", lambda: self._start(upload=False), row)
        self.yes_button = self._button("Да", lambda: self._start(upload=True), row, primary=True)
        layout.addLayout(row)
        account_row = QHBoxLayout()
        self.account_button = self._button("Войти в аккаунт", self._cloud_account, account_row)
        account_row.addStretch(1)
        layout.addLayout(account_row)
        self.pages.addWidget(page)
        return page

    def _make_sign_in(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel("Войдите в облачный аккаунт Music Rating.", page)
        label.setObjectName("warningBody")
        layout.addWidget(label)
        form = QFormLayout()
        self.email = QLineEdit(page)
        self.password = QLineEdit(page)
        self.password_visibility = self.password.addAction(
            line_icon("eye"), QLineEdit.ActionPosition.TrailingPosition,
        )
        self.password_visibility.setCheckable(True)
        self.password_visibility.toggled.connect(self._set_password_visible)
        self._set_password_visible(False)
        form.addRow("Электронная почта", self.email)
        form.addRow("Пароль", self.password)
        layout.addLayout(form)
        self.password.returnPressed.connect(lambda: self._authenticate(register=False))
        row = QHBoxLayout()
        self._button("Назад", self._back_from_sign_in, row)
        row.addStretch(1)
        self._button("Создать аккаунт", lambda: self._authenticate(register=True), row)
        self._button("Войти", lambda: self._authenticate(register=False), row, primary=True)
        layout.addLayout(row)
        self.pages.addWidget(page)
        return page

    def _set_password_visible(self, visible: bool) -> None:
        self.password.setEchoMode(QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password)
        self.password_visibility.setIcon(line_icon("eye-off" if visible else "eye"))
        label = "Скрыть пароль" if visible else "Показать пароль"
        self.password_visibility.setText(label)
        self.password_visibility.setToolTip(label)

    def _make_upload_success(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.addStretch(1)
        self.upload_ok_button = self._button("Ок", self.accept, row, primary=True)
        self.pages.addWidget(page)
        return page

    def _make_verify_email(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.code_recipient = QLabel(page)
        self.code_recipient.setObjectName("warningBody")
        self.code_recipient.setTextFormat(Qt.TextFormat.PlainText)
        self.code_recipient.setWordWrap(True)
        layout.addWidget(self.code_recipient)
        form = QFormLayout()
        self.email_code = QLineEdit(page)
        self.email_code.setInputMethodHints(Qt.InputMethodHint.ImhDigitsOnly)
        self.email_code.setValidator(QRegularExpressionValidator(QRegularExpression("[0-9]{0,10}"), self.email_code))
        self.email_code.returnPressed.connect(self._confirm_email)
        form.addRow("Код из письма", self.email_code)
        layout.addLayout(form)
        row = QHBoxLayout()
        self._button("Назад", self._show_sign_in, row)
        row.addStretch(1)
        self._button("Выслать новый код", self._resend_code, row)
        self._button("Подтвердить", self._confirm_email, row, primary=True)
        layout.addLayout(row)
        self.pages.addWidget(page)
        return page

    def _make_preview(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget(page)
        self.tree.setAccessibleName("Данные, ожидающие загрузки")
        self.tree.setObjectName("cloudPreview")
        self.tree.setHeaderHidden(True)
        self.tree.setMaximumHeight(278)
        layout.addWidget(self.tree)
        row = QHBoxLayout()
        self._button("Назад", self._show_confirm, row)
        row.addStretch(1)
        self.preview_upload_button = self._button("Да", lambda: self._start(upload=True), row, primary=True)
        layout.addLayout(row)
        self.pages.addWidget(page)
        return page

    def _make_fetch_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.fetch_tree = QTreeWidget(page)
        self.fetch_tree.setAccessibleName("Различия между облачной и локальной базами")
        self.fetch_tree.setObjectName("cloudPreview")
        self.fetch_tree.setHeaderHidden(True)
        self.fetch_tree.setMaximumHeight(250)
        layout.addWidget(self.fetch_tree)
        row = QHBoxLayout()
        self.fetch_close_button = self._button("Закрыть", self.reject, row)
        row.addStretch(1)
        self.fetch_retry_button = self._button("Заново", self._retry_comparison, row, primary=True)
        self.fetch_preview_button = self._button("Предосмотр", self._preview_differences, row)
        self.fetch_download_button = self._button("Скачать", self.download, row, primary=True)
        layout.addLayout(row)
        self.pages.addWidget(page)
        return page

    def _button(self, text: str, action, row: QHBoxLayout, *, primary: bool = False) -> HoverButton:
        button = HoverButton(text, self.card)
        button.setObjectName("primaryButton" if primary else "ghostButton")
        button.clicked.connect(action)
        row.addWidget(button)
        return button

    def _set_status(self, text: str) -> None:
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def _show_confirm(self) -> None:
        self.password.clear()
        self.email_code.clear()
        self._set_status("")
        self.confirm_title.setText("Переместить все локальные данные в облако?")
        self.account_button.setVisible(self._session is None)
        self._show_page(self.confirm)
        self.no_button.setFocus()

    def _show_page(self, page: QWidget) -> None:
        for child in (self.confirm, self.preview, self.sign_in, self.verify_email,
                      self.fetch_page, self.upload_success):
            policy = QSizePolicy.Policy.Preferred if child is page else QSizePolicy.Policy.Ignored
            child.setSizePolicy(QSizePolicy.Policy.Preferred, policy)
        self.pages.setCurrentWidget(page)
        self.card.updateGeometry()
        self.card.reveal_content(self.confirm_title, page)

    def _show_sign_in(self) -> None:
        self.password_visibility.setChecked(False)
        self.email_code.clear()
        self._set_status("")
        self._show_page(self.sign_in)
        self.email.setFocus()

    def _show_email_confirmation(self) -> None:
        email = self.email.text().strip()
        self.password.clear()
        self.email_code.clear()
        self._set_status("")
        self.code_recipient.setText(f"Введите код подтверждения из письма на {email}.")
        self._show_page(self.verify_email)
        self.email_code.setFocus()

    def _fit_parent(self) -> None:
        parent = self.parentWidget()
        self.setGeometry(QRect(parent.mapToGlobal(QPoint()), parent.size()))

    def _refit_if_visible(self) -> None:
        if self.isVisible():
            self._fit_parent()

    def open(self, *, blur_background: bool = True) -> None:
        if self.isVisible():
            return
        self._auth_only = False
        self._show_confirm()
        self._open_prepared(blur_background)

    def _open_prepared(self, blur_background: bool) -> None:
        # Начальная страница должна определить высоту карточки до первого кадра.
        self._background = _make_blurred(self.parentWidget().grab()) if blur_background else None
        self._fit_parent()
        super().open()
        # При быстром повторном открытии Qt ещё хранит размер прошлого шага.
        self.layout().activate()

    def open_sign_in(self) -> None:
        if self.isVisible():
            return
        self.password.clear()
        self._auth_only = True
        self._compare_after_sign_in = False
        self._action = "connect"
        self.confirm_title.setText("Вход в Music Rating")
        self._show_sign_in()
        self._open_prepared(blur_background=True)

    def _back_from_sign_in(self) -> None:
        if self._auth_only:
            self.reject()
        else:
            self._show_confirm()

    def eventFilter(self, watched, event) -> bool:
        if (watched is self.parentWidget() and self.isVisible()
                and event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.WindowStateChange)):
            self._fit_parent()
            QTimer.singleShot(0, self._refit_if_visible)
        return super().eventFilter(watched, event)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._fit_parent()
        QTimer.singleShot(0, self._refit_if_visible)

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        self._background = None

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        if self._background is None:
            painter.fillRect(self.rect(), themed_color(BG_MAIN))
        else:
            painter.drawPixmap(self.rect(), self._background)
            painter.fillRect(self.rect(), QColor(0, 0, 0, 70))

    def reject(self) -> None:
        if self._continuation is None:
            self.password.clear()
            self.email_code.clear()
            super().reject()

    def _on_dialog_closed(self) -> None:
        # Дожидаемся обработки скачанной библиотеки. При повторном входе
        # диалог уже открыт заново, а сверка ещё не завершена.
        if not self.isVisible() and self.pages.currentWidget() is self.fetch_page:
            self.comparison_finished.emit()

    def _show_progress(self, percent: int) -> None:
        if self._continuation is not None:
            self.progress.report(percent)

    def _emit_from_worker(self, signal: SignalInstance, *args) -> None:
        """Скрытый диалог продолжает работу, уничтоженному результат уже не нужен."""
        if not isValid(self):
            return
        try:
            signal.emit(*args)
        except RuntimeError:
            # GUI-поток мог удалить объект Qt между проверкой и отправкой.
            if isValid(self):
                raise

    def _progress_reporter(self):
        previous = -1

        def report(done: int, total: int) -> None:
            nonlocal previous
            # Последний шаг выполняется в GUI-потоке при записи SQLite.
            percent = done * 100 // (total + 1)
            if percent != previous:
                previous = percent
                self._emit_from_worker(self._progress_changed, percent)

        return report

    def _run(self, status: str, operation, continuation, *, on_error=None) -> None:
        self._continuation = continuation
        self._failure_callback = on_error
        self.progress.begin()
        self.pages.setEnabled(False)
        self._set_status(status)

        def execute() -> None:
            if not isValid(self):
                return
            try:
                result = operation()
            except CloudError as error:
                self._emit_from_worker(self._finished, None, error)
            except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError):
                self._emit_from_worker(self._finished, None, CloudError("Не удалось подготовить данные библиотеки."))
            else:
                self._emit_from_worker(self._finished, result, None)

        if self._polling:
            self._deferred_operation = execute
        else:
            QThreadPool.globalInstance().start(execute)

    def _on_finished(self, result, error) -> None:
        continuation, self._continuation = self._continuation, None
        failure_callback, self._failure_callback = self._failure_callback, None
        self.progress.hide()
        self.pages.setEnabled(True)
        if error is not None:
            if error.expired:
                self._save_session(None)
                self._set_members({})
            if error.code == "email_not_confirmed":
                self._show_email_confirmation()
            if failure_callback is None:
                self._set_status(str(error))
            else:
                failure_callback(str(error))
            return
        self._set_status("")
        continuation(result)

    def _start(self, *, upload: bool) -> None:
        if self._continuation is not None:
            return
        self._carry_out_upload = upload
        self._action = "upload"
        if upload and self._session is None:
            self._show_sign_in()
            return
        previous = baseline(STORE)
        removals = STORE.rating_removals()

        def prepare():
            if self._session is None:
                return snapshot_library(STORE), {}, None, {}
            session = self._active_session()
            status = self._cloud.shared_status(session, download=True)
            pending, acknowledged, album_ids, sent_hashes = upload_plan(STORE, status, previous, removals=removals)
            if upload:
                self._cloud.shared_upload(session, pending, progress=self._progress_reporter())
                acknowledged.update(sent_hashes)
            return pending, acknowledged, status, album_ids

        status = "Загружаем данные в Supabase…" if upload else "Готовим список данных…"
        self._run(status, prepare, self._prepared)

    def _prepared(self, result) -> None:
        items, acknowledged, status, album_ids = result
        if status is not None:
            members = member_names(status)
            self._set_members(members, member_avatars(status))
            try:
                pending_removals = unconfirmed_removals(STORE.rating_removals(), album_ids, members, acknowledged)
                receipts = {**baseline(STORE), **acknowledged}
                mapped = {album_id: cloud_id for album_id, cloud_id in album_ids.items()
                          if f"album:{cloud_id}" in receipts}
                STORE.record_cloud_upload(BASELINE, json.dumps(receipts), mapped, removals=pending_removals)
            except sqlite3.Error:
                self._set_status("Не удалось сохранить состояние облачной загрузки в локальной базе.")
                return
        if self._carry_out_upload and items:
            self.confirm_title.setText("Данные успешно загружены")
            self._show_page(self.upload_success)
            self._set_status(f"Обновлено записей в облаке: {len(items)}.")
            self.upload_ok_button.setFocus()
        else:
            self._show_preview(items, status is not None)
        if self._carry_out_upload:
            self.poll()

    def _fill_tree(self, tree: QTreeWidget, items) -> None:
        tree.clear()
        groups = (({"album"}, "Альбомы"), ({"artist"}, "Исполнители"), ({"rating", "summary"}, "Оценки альбомов"))
        for kinds, title in groups:
            labels = [item.label for item in items if item.kind in kinds]
            section = QTreeWidgetItem(tree, [f"{title} ({len(labels)})"])
            section.addChildren([QTreeWidgetItem([label]) for label in labels])
            section.setExpanded(bool(labels))

    def _show_preview(self, items, checked_online: bool) -> None:
        self._fill_tree(self.tree, items)
        self.preview_upload_button.setEnabled(bool(items))
        if not items:
            self._set_status("Нет данных, ожидающих загрузки.")
        elif not checked_online:
            self._set_status("Показаны локальные записи. Перед загрузкой проверим облако.")
        self._show_page(self.preview)

    def _authenticate(self, *, register: bool) -> None:
        if self._continuation is not None:
            return
        email, password = self.email.text().strip(), self.password.text()
        if "@" not in email or not password:
            self._set_status("Введите электронную почту и пароль.")
            return
        self.password.clear()
        self._run("Подключаемся к Supabase…",
                  lambda: self._cloud.authenticate(email, password, register=register),
                  self._registered if register else self._authenticated)

    def _registered(self, session: CloudSession | None) -> None:
        if session is None:
            self._show_email_confirmation()
            return
        self._account_ready(session, "Аккаунт создан. Нажмите «Да», чтобы начать загрузку.")

    def _authenticated(self, session: CloudSession) -> None:
        self._account_ready(session, "Вы вошли в облачный аккаунт.")
        if self._action == "upload":
            self._start(upload=True)

    def _account_ready(self, session: CloudSession, message: str) -> None:
        self._save_session(session)
        if self._auth_only:
            self.accept()
            if self._compare_after_sign_in:
                self._compare_after_sign_in = False
                QTimer.singleShot(0, self, self.compare)
                return
        else:
            self._show_confirm()
            self._set_status(message)
        QTimer.singleShot(0, self.poll)

    def _cloud_account(self) -> None:
        self._action = "connect"
        self._show_sign_in()

    def logout(self) -> None:
        if self._polling:
            self._deferred_operation = self._disconnect
        else:
            self._disconnect()

    def _disconnect(self) -> None:
        session = self._session
        self._save_session(None)
        self._set_members({})
        self.sign_in_required.emit()
        if session is not None and session.access_token:
            def revoke() -> None:
                try:
                    self._cloud.sign_out(session)
                except CloudError:
                    pass

            QThreadPool.globalInstance().start(revoke)

    def _restore_session(self) -> None:
        key = _SESSION_KEY
        encrypted = self._settings.value(key, "", type=str)
        if not encrypted and not self._settings.value(_SESSION_MIGRATED_KEY, False, type=bool):
            key = f"CloudSession/{STORE.legacy_cloud_profile()}"
            if key != _SESSION_KEY:
                encrypted = self._settings.value(key, "", type=str)
        if encrypted:
            try:
                data = json.loads(unprotect_secret(encrypted))
                refresh = data["refresh_token"]
                if not isinstance(refresh, str) or not refresh:
                    raise ValueError
                self._session = CloudSession(str(UUID(data["user_id"])), "", refresh,
                                             email=data.get("email", ""), display_name=data.get("display_name", ""),
                                             created_at=data.get("created_at", ""))
                if key != _SESSION_KEY:
                    self._settings.setValue(_SESSION_KEY, encrypted)
                    self._settings.remove(key)
            except (OSError, TypeError, ValueError, KeyError):
                self._settings.remove(key)
        if not self._settings.value(_SESSION_MIGRATED_KEY, False, type=bool):
            self._settings.setValue(_SESSION_MIGRATED_KEY, True)
            self._settings.sync()

    def _save_session(self, session: CloudSession | None) -> None:
        previous_id = self._session.user_id if self._session is not None else None
        self._session = session
        if session is None or session.user_id != previous_id:
            self._set_members({})
            self._next_recap_poll = 0.0
            self._set_annual_recaps({})
        if session is None:
            self._settings.remove(_SESSION_KEY)
        elif session.refresh_token:
            try:
                data = json.dumps({"user_id": session.user_id, "refresh_token": session.refresh_token,
                                   "email": session.email, "display_name": session.display_name,
                                   "created_at": session.created_at})
                self._settings.setValue(_SESSION_KEY, protect_secret(data))
            except (OSError, ValueError):
                self._settings.remove(_SESSION_KEY)
        self._settings.sync()
        self.account_button.setVisible(session is None)
        self.session_changed.emit(session)

    def _active_session(self) -> CloudSession:
        session = self._session
        if session is None:
            raise CloudError("Войдите в облачный аккаунт.", expired=True)
        renewed = self._cloud.renew(session)
        if renewed is not session:
            self._emit_from_worker(self._session_refreshed, renewed)
        return renewed

    def _set_members(self, members: dict[str, str], avatars: dict[str, str] | None = None) -> None:
        avatars = avatars or {}
        if members != self._members or avatars != self._member_avatars:
            self._members = members
            self._member_avatars = avatars
            self.members_changed.emit(members)

    def avatars(self) -> dict[str, str]:
        return dict(self._member_avatars)

    def members(self) -> dict[str, str]:
        return dict(self._members)

    def annual_recaps(self) -> dict[int, list[dict]]:
        return self._annual_recaps

    def _set_annual_recaps(self, snapshots: dict[int, list[dict]]) -> None:
        if snapshots != self._annual_recaps:
            self._annual_recaps = snapshots
            self.annual_recaps_changed.emit()

    def rating_members(self) -> dict[str, str]:
        members = self.members()
        if self._session is not None and self._session.display_name:
            members[self._session.user_id] = self._session.display_name
        return members

    def update_display_name(self, display_name: str) -> None:
        if self._continuation is not None or self._deferred_operation is not None:
            self.display_name_finished.emit("Дождитесь окончания текущей операции и повторите попытку.")
            return

        def saved(session: CloudSession) -> None:
            self._save_session(session)
            self.display_name_finished.emit("")
            self.poll()

        self._run("Сохраняем имя…", lambda: self._cloud.update_display_name(self._active_session(), display_name),
                  saved, on_error=self.display_name_finished.emit)

    def update_avatar(self, image: str) -> None:
        if self._continuation is not None or self._deferred_operation is not None:
            self.avatar_finished.emit("Дождитесь окончания текущей операции и повторите попытку.")
            return

        def save() -> str:
            session = self._active_session()
            self._cloud.save_profile_avatar(session, image)
            return session.user_id

        def saved(user_id: str) -> None:
            if self._session is not None and self._session.user_id == user_id:
                self._set_members(self._members, {**self._member_avatars, user_id: image})
            self.avatar_finished.emit("")

        self._run("Сохраняем аватар…", save, saved, on_error=self.avatar_finished.emit)

    def notes_reader(self) -> TrackNotes | None:
        """Для фонового чтения без блокировки диалога и параллельного обновления токена."""
        session = self._session
        if session is None:
            return None
        if not session.access_token or (session.expires_at and session.expires_at <= time() + 30):
            self.poll()
            return None
        return TrackNotes(self._cloud, session)

    def run_notes(self, user_id: str, action, done, failed) -> None:
        """Общий с синхронизацией доступ к обновлению сеанса Supabase."""
        if self._continuation is not None:
            failed("Дождитесь завершения операции с облаком.")
            return

        def operation():
            session = self._active_session()
            if session.user_id != user_id:
                raise CloudError("Аккаунт изменился. Откройте заметки заново.")
            return action(TrackNotes(self._cloud, session))

        self._run("", operation, done, on_error=failed)

    def catalog_session(self) -> CloudSession | None:
        return self._session

    def start_monitoring(self) -> None:
        self._poll_timer.start()
        self.compare()

    def stop_monitoring(self) -> None:
        self._poll_timer.stop()

    def poll(self) -> None:
        if self._polling or self._continuation is not None:
            return
        if self._session is None:
            return
        self._polling = True
        now = monotonic()
        load_recaps = now >= self._next_recap_poll
        if load_recaps:
            self._next_recap_poll = now + (300 if self._annual_recaps else 60)

        def check() -> None:
            if not isValid(self):
                return
            recaps = None
            try:
                session = self._active_session()
                if not isValid(self):
                    return
                try:
                    status = self._cloud.shared_status(session)
                except CloudError as error:
                    if error.code != "PT403" or not isValid(self):
                        raise
                    try:
                        avatar = self._cloud.profile_avatar(session)
                    except CloudError as avatar_error:
                        if avatar_error.expired:
                            raise
                        avatar = self._member_avatars.get(session.user_id, "")
                    directory = {}, {session.user_id: avatar} if avatar else {}
                    recaps = {}
                else:
                    directory = member_names(status), member_avatars(status)
                    if load_recaps and isValid(self):
                        try:
                            recaps = self._cloud.annual_recaps(session)
                        except CloudError as error:
                            if error.expired:
                                raise
            except CloudError as error:
                self._emit_from_worker(self._poll_finished, None, error)
            else:
                self._emit_from_worker(self._poll_finished, (session.user_id, directory, recaps), None)

        QThreadPool.globalInstance().start(check)

    def _on_polled(self, result, error) -> None:
        self._polling = False
        if error is not None:
            if error.expired:
                self._save_session(None)
                self._set_members({})
                self.sign_in_required.emit()
            elif error.code == "PT403":
                self._set_members({})
            if self.isVisible() and self._action == "connect" and self._continuation is None:
                self._set_status(str(error))
        else:
            user_id, directory, recaps = result
            if self._session is not None and self._session.user_id == user_id:
                self._set_members(*directory)
                if recaps is not None:
                    self._set_annual_recaps(recaps)
        operation, self._deferred_operation = self._deferred_operation, None
        if operation is not None:
            if self._continuation is None:
                operation()
            else:
                QThreadPool.globalInstance().start(operation)

    def compare(self) -> None:
        if not self.parentWidget().isVisible() or self.isVisible() or self._continuation is not None:
            return
        if self._session is None:
            self.open_sign_in()
            self._compare_after_sign_in = True
            return
        self._auth_only = False
        self._start_comparison()
        self._open_prepared(blur_background=False)

    def _show_comparison(self, title: str, *, close: bool = False, retry: bool = False,
                         different: bool = False) -> None:
        self.confirm_title.setText(title)
        self.fetch_tree.hide()
        self.fetch_close_button.setVisible(close)
        self.fetch_retry_button.setVisible(retry)
        self.fetch_preview_button.setVisible(different)
        self.fetch_download_button.setVisible(different)
        self._show_page(self.fetch_page)

    def _start_comparison(self) -> None:
        self._action = "compare"
        self._differences = []
        self._show_comparison("Сравнивание...")
        previous = baseline(STORE)
        removals = STORE.rating_removals()

        def prepare():
            status = self._cloud.shared_status(self._active_session(), download=True)
            members = member_names(status)
            return comparison_items(STORE, status, members, previous, removals=removals), members, member_avatars(status)

        self._run("", prepare, self._compared, on_error=self._comparison_failed)

    def _retry_comparison(self) -> None:
        if self._session is None:
            self.reject()
            self.compare()
        else:
            self._start_comparison()

    def _compared(self, result) -> None:
        self._differences, members, avatars = result
        self._set_members(members, avatars)
        if self._differences:
            self._show_comparison("Базы не совпадают", different=True)
            self.fetch_preview_button.setFocus()
        else:
            self._show_comparison("Базы совпадают", close=True)
            self.fetch_close_button.setFocus()
        self.poll()

    def _comparison_failed(self, message: str) -> None:
        self._show_comparison("Не удалось сравнить базы", close=True, retry=True)
        self._set_status(with_vpn_hint(message))

    def _preview_differences(self) -> None:
        self._fill_tree(self.fetch_tree, self._differences)
        self.fetch_tree.show()

    def download(self) -> None:
        if self._continuation is not None or not self._differences:
            return
        self._show_comparison("Загрузка библиотеки из облака")
        previous = baseline(STORE)
        removals = STORE.rating_removals()

        def prepare():
            session = self._active_session()
            status = self._cloud.shared_status(session, download=True)
            plan = download_plan(self._cloud, session, STORE, status, previous,
                                 removals=removals, progress=self._progress_reporter())
            return (member_names(status), member_avatars(status)), plan

        self._run("Скачиваем библиотеку и изображения…", prepare, self._downloaded,
                  on_error=self._download_failed)

    def _download_failed(self, message: str) -> None:
        self._show_comparison("Не удалось скачать библиотеку", close=True, retry=True)
        self._set_status(message)

    def _downloaded(self, result) -> None:
        directory, (albums, artists, receipts, skipped) = result
        try:
            STORE.apply_cloud_library(albums, artists, {BASELINE: json.dumps(receipts)})
        except sqlite3.Error:
            self._download_failed("Не удалось записать библиотеку в локальную базу. Повторите загрузку.")
            return
        self.accept()
        self._set_members(*directory)
        self.library_downloaded.emit(skipped)
        self.poll()

    def _confirm_email(self) -> None:
        code = self.email_code.text().strip()
        if self._continuation is not None:
            return
        if len(code) < 6:
            self._set_status("Введите полный код из письма.")
            return
        email = self.email.text().strip()
        self._run("Подтверждаем почту…",
                  lambda: self._cloud.confirm_email(email, code),
                  lambda session: self._account_ready(session, "Почта подтверждена. Нажмите «Да», чтобы начать загрузку."))

    def _resend_code(self) -> None:
        if self._continuation is not None:
            return
        email = self.email.text().strip()

        def sent(_result) -> None:
            self.email_code.clear()
            self.email_code.setFocus()
            self._set_status("Запрошено новое письмо. Введите код из самого свежего письма.")

        self._run("Запрашиваем новый код…", lambda: self._cloud.resend_confirmation(email), sent)
