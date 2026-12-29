"""Главное окно, навигация по медиатеке и переключение страниц."""

import sqlite3

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QMainWindow,
    QVBoxLayout,
    QWidget,
)

from app.models import Album, Artist
from app.services.annual_recap import participant_years, recap_for_year, recap_records
from app.services.member_profiles import member_profiles
from app.services.backfill import ArtBackfiller
from app.services.cloud_library import CloudSession
from app.services.deezer import DeezerAlbum
from app.services.genius import GeniusAlbum
from app.services.music_catalog import MusicCatalog
from app.services.spotify import SpotifyAlbum
from app.services.updates import Updates, first_start_after_update
from app.services.yandex_music import YandexMusicAlbum
from app.services.ytmusic import YTMusicAlbum
from app.store import DATA_DIR, STORE
from app.ui.dialogs.album_import_progress import AlbumImportProgress
from app.ui.dialogs.cloud_upload_dialog import CloudUploadDialog
from app.ui.dialogs.create_choice_dialog import CreateChoiceOverlay
from app.ui.dialogs.delete_confirm_dialog import DeleteConfirmOverlay
from app.ui.dialogs.news_dialog import NewsDialog
from app.ui.dialogs.profile_dialog import ProfileOverlay
from app.ui.dialogs.rate_after_create_dialog import RateAfterCreateOverlay
from app.ui.dialogs.track_notes_dialog import TrackNotesDialog
from app.ui.pages import HomePage
from app.ui.pages.album_detail import AlbumDetailPage
from app.ui.pages.annual_recap import AnnualRecapOverlay
from app.ui.pages.artist_detail import ArtistDetailPage
from app.ui.pages.artist_editor import ArtistEditorPage
from app.ui.pages.collection_page import MODE_SUGGESTIONS, CollectionPage
from app.ui.pages.members import MemberPage, MembersPage
from app.ui.pages.create_album import CreateAlbumOverlay
from app.ui.pages.rate_album import RateAlbumOverlay
from app.ui.sidebar import Sidebar
from app.ui.top_bar import TopBar
from app.ui.widgets.drop_animation import pre_hide, run_drop_in
from app.ui.widgets.motion import fade_popup
from app.ui.widgets.page_stack import AnimatedStackedWidget
from app.ui.widgets.search_results import SearchResultsPanel
from app.ui.widgets.toast import KIND_ERROR, ToastManager, notify

SEARCH_PANEL_GAP = 6  # просвет между полем поиска и панелью результатов
BACKFILL_DELAY_MS = 800  # запуск дозагрузки картинок после показа окна


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Music Rating")
        self.setMinimumSize(900, 600)  # чтобы узкое окно не ломало компоновку

        self._album_import_progress = AlbumImportProgress(self)
        self._overlay: CreateAlbumOverlay | None = None
        self._choice_overlay: CreateChoiceOverlay | None = None
        self._choice_proposer: tuple[str, str] | None = None
        self._delete_overlay: DeleteConfirmOverlay | None = None
        self._rate_overlay: RateAlbumOverlay | None = None
        self._after_create_overlay: RateAfterCreateOverlay | None = None
        self._profile_overlay: ProfileOverlay | None = None
        self._after_create_album: Album | None = None
        self._pending_delete: Album | Artist | None = None
        self._backfiller: ArtBackfiller | None = None
        # Стек навигации: каждый открытый экран запоминает, откуда он
        # открыт («шаг назад» вместо безусловного возврата на главную)
        self._nav_stack: list[tuple[str, object]] = []
        # Анимация «падения сверху» проигрывается один раз — при
        # первом показе окна (Task 31)
        self._drop_played = False

        # Тосты-уведомления (Task 31): менеджер главного окна; любые
        # диалоги/страницы показывают их через toast.notify(self, …)
        self.toasts = ToastManager(self)

        # Чистка осиротевших картинок (обложки удалённых альбомов и
        # прочий мусор в data/covers) — раз при старте (Task 31)
        STORE.prune_covers()

        central = QWidget(self)
        central.setObjectName("centralWidget")
        central.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCentralWidget(central)

        root = QVBoxLayout(central)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(12)

        # 1. Верхняя полоса с поиском
        self._recap_directory = DATA_DIR / "recaps"
        self._news_dialog = NewsDialog(self)
        self._cloud_upload = CloudUploadDialog(self)
        self._track_notes = TrackNotesDialog(self, self._cloud_upload)
        year = max(self._recap_records(), default=None)
        self.top_bar = TopBar(central, recap_year=year)
        self._annual_recap: AnnualRecapOverlay | None = None
        self.top_bar.logo.clicked.connect(self._open_annual_recap)
        self._cloud_upload.annual_recaps_changed.connect(self._refresh_recap_year)
        self._cloud_upload.library_downloaded.connect(self._on_cloud_downloaded)
        self._cloud_upload.members_changed.connect(self._on_cloud_members_changed)
        self._cloud_upload.session_changed.connect(self._on_cloud_session_changed)
        self._cloud_upload.sign_in_required.connect(self._cloud_upload.open_sign_in)
        self.top_bar.cloud_button.clicked.connect(self._compare_cloud_library)
        root.addWidget(self.top_bar)
        search_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        search_shortcut.activated.connect(self._focus_search)

        # 2. Тело: левая панель + рабочая зона
        body = QWidget(central)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        self.sidebar = Sidebar(body)
        self.sidebar.add_album_clicked.connect(self.open_create_choice)
        self.sidebar.news_clicked.connect(self.open_news)
        self.sidebar.profile_clicked.connect(self.open_profile)
        self.sidebar.cloud_upload_clicked.connect(self.open_cloud_upload)
        self.sidebar.destination_clicked.connect(self._open_destination)
        self.updates = Updates(self)
        self.sidebar.update_clicked.connect(self.updates.install)
        self.updates.available.connect(self.sidebar.set_update_state)
        self.updates.progress.connect(self._show_update_progress)
        self.updates.failed.connect(lambda message: notify(self, message, KIND_ERROR))
        self.updates.installer_started.connect(self.close)

        # Рабочая зона — стек страниц: главная, альбом, исполнитель,
        # полные списки «Смотреть все»
        self.pages = AnimatedStackedWidget(body)
        self.pages.setObjectName("contentArea")
        self.home_page = HomePage(self.pages)
        self.album_page = AlbumDetailPage(self.pages)
        self.artist_page = ArtistDetailPage(self.pages)
        self.artist_editor = ArtistEditorPage(self.pages)
        self.list_page = CollectionPage(self.pages)
        self.members_page = MembersPage(self.pages)
        self.member_page = MemberPage(self.pages)
        self.pages.addWidget(self.home_page)
        self.pages.addWidget(self.album_page)
        self.pages.addWidget(self.artist_page)
        self.pages.addWidget(self.artist_editor)
        self.pages.addWidget(self.list_page)
        self.pages.addWidget(self.members_page)
        self.pages.addWidget(self.member_page)
        self.members_page.back_clicked.connect(self._go_back)
        self.members_page.member_opened.connect(self._open_member)
        self.member_page.back_clicked.connect(self._go_back)
        self.member_page.album_opened.connect(self.open_album)
        self.member_page.recap_requested.connect(
            lambda year: self._open_recap_year(year, member_id=self.member_page.user_id)
        )

        self.home_page.album_opened.connect(self.open_album)
        self.home_page.artist_opened.connect(self.open_artist)
        self.home_page.view_all.connect(self.open_list)
        self.album_page.back_clicked.connect(self.close_album)
        self.album_page.delete_requested.connect(self._confirm_delete)
        self.album_page.edit_requested.connect(self._open_edit_album)
        self.album_page.rate_requested.connect(self.open_rate_album)
        self.album_page.album_notes_requested.connect(self._track_notes.open_album)
        self.album_page.notes_requested.connect(
            lambda album, index: self._track_notes.open_track(album, index, read_only=True)
        )
        self.album_page.artist_opened.connect(self.open_artist_by_name)
        self.artist_page.back_clicked.connect(self.close_artist)
        self.artist_page.album_opened.connect(self.open_album)
        self.artist_page.edit_requested.connect(self.open_artist_editor)
        self.artist_page.delete_requested.connect(self._confirm_delete)
        self.artist_editor.back_clicked.connect(self._go_back)
        self.artist_editor.artist_saved.connect(self._on_artist_saved)
        self.list_page.back_clicked.connect(self.close_list)
        self.list_page.album_opened.connect(self.open_album)
        self.list_page.suggest_requested.connect(lambda: self.open_create_choice(suggesting=True))
        self.list_page.artist_opened.connect(self.open_artist)
        body_layout.addWidget(self.sidebar)
        body_layout.addWidget(self.pages, 1)
        self.pages.currentChanged.connect(self._sync_destination)

        root.addWidget(body, 1)

        # 3. Панель результатов поиска (ребёнок окна — видна поверх
        #    рабочей зоны, но под полнооконным мастером)
        self.search_panel = SearchResultsPanel(self)
        self.search_panel.hide()
        self.search_panel.album_activated.connect(self._open_from_search)
        self.search_panel.artist_activated.connect(self._open_artist_from_search)

        input = self.top_bar.search_input
        input.textChanged.connect(self._on_search_text)
        input.returnPressed.connect(self.search_panel.hide)

        # Клики мимо панели/поля закрывают подсказку (фильтр на всё
        # приложение — виджеты страниц фокус у поля не забирают)
        QApplication.instance().installEventFilter(self)

        # Через мгновение после показа окна — дозагрузка картинок
        QTimer.singleShot(BACKFILL_DELAY_MS, self._start_art_backfill)

        # АНИМАЦИЯ ОТКРЫТИЯ: содержимое прячется ЕЩЁ ДО показа окна —
        # первый кадр окна рисуется уже прозрачным (если применять
        # эффект только после showEvent, первый кадр на Windows успевает
        # нарисоваться целиком, и анимация выглядит неприменённой).
        # «Падение» играется по первому показу (см. showEvent).
        self._drop_targets = [
            self.top_bar,
            self.sidebar,
            self.home_page.section_recent,
            self.home_page.section_rated,
            self.home_page.section_unrated,
            self.home_page.section_artists,
        ]
        pre_hide(self._drop_targets)

    def _recap_records(self) -> dict[int, list[dict]]:
        return recap_records(self._recap_directory, STORE.library_albums(), STORE.resolve,
                             self._cloud_upload.annual_recaps(), self._cloud_upload.rating_members())

    def _refresh_recap_year(self) -> None:
        records = self._recap_records()
        years = tuple(sorted(records, reverse=True))
        self._refresh_network(records)
        self.top_bar.logo.set_year(years[0] if years else None)
        if self._profile_overlay is not None:
            self._profile_overlay.set_recap_years(years)

    def _open_annual_recap(self) -> None:
        self._open_recap_year(None)

    def _open_recap_year(self, year: int | None, *, member_id: str | None = None) -> None:
        if self._any_overlay_visible():
            return
        records = self._recap_records()
        year = year if year is not None else max(records, default=None)
        if year not in records:
            return

        session = self._cloud_upload.catalog_session()
        member_name = ""
        if member_id is not None:
            member = self.member_page.members.get(member_id)
            if (self.pages.currentWidget() is not self.member_page or member is None
                    or member_id not in self._cloud_upload.rating_members()
                    or year not in participant_years(records, member_id, member.legacy_name)):
                return
            account = dict(account_id=member_id, display_name=member.legacy_name)
            member_name = member.name
        else:
            account = dict(account_id=session.user_id, display_name=self._cloud_display_name(session)) if session else {}
        recap = recap_for_year(self._recap_directory, records, year, **account)
        previous = (recap_for_year(self._recap_directory, records, year - 1, **account)
                    if year > 2025 and year - 1 in records else None)
        if self._annual_recap is None:
            self._annual_recap = AnnualRecapOverlay(recap, self.centralWidget())
            self._annual_recap.close_requested.connect(self._close_annual_recap)
        self._annual_recap.recap = recap
        self._annual_recap.previous = previous
        self.search_panel.hide()
        brand = self.top_bar.logo
        origin = QPointF(brand.mapTo(self.centralWidget(), QPoint(0, 0))) + brand.text_center()
        brand.title_visible = bool(member_name)
        brand.update()
        members = self._cloud_upload.rating_members()
        avatars = {members[key]: image for key, image in self._cloud_upload.avatars().items() if key in members}
        self._annual_recap.open(origin, avatars, member_name=member_name)

    def _open_recap_from_profile(self, year: int) -> None:
        if self._profile_overlay is not None:
            self._profile_overlay.close_overlay()
        self._open_recap_year(year)

    def _close_annual_recap(self) -> None:
        if self._annual_recap is None or not self._annual_recap.isVisible():
            return
        if not self._annual_recap.member_name:
            self._nav_stack.clear()
            if self.pages.currentWidget() is not self.home_page:
                self._show_home()
        self.top_bar.logo.title_visible = True
        self._annual_recap.hide()
        self.top_bar.logo.update()

    # --- Поиск: панель результатов ---
    def _focus_search(self) -> None:
        if self.top_bar.search_input.isEnabled() and not self._any_overlay_visible():
            self.top_bar.search_input.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def _on_search_text(self, text: str) -> None:
        if not text.strip():
            self.search_panel.hide()
            return
        self.search_panel.update_for(text)
        self._reposition_search_panel()
        self.search_panel.show_faded()
        self.search_panel.raise_()

    def _reposition_search_panel(self) -> None:
        """Панель строго под полем поиска, той же ширины."""
        field = self.top_bar.search_input
        top_left = field.mapTo(self, QPoint(0, 0))
        self.search_panel.setGeometry(
            top_left.x(),
            top_left.y() + field.height() + SEARCH_PANEL_GAP,
            field.width(),
            self.search_panel.height(),
        )

    def _open_from_search(self, album: Album) -> None:
        """Клик по строке альбома в результатах поиска."""
        self.search_panel.hide()
        self.top_bar.search_input.clear()
        self.open_album(album)

    def _open_artist_from_search(self, artist: Artist) -> None:
        """Клик по строке исполнителя в результатах поиска."""
        self.search_panel.hide()
        self.top_bar.search_input.clear()
        self.open_artist(artist)

    def eventFilter(self, obj, event) -> bool:
        # Фильтр стоит на QApplication и видит КАЖДОЕ событие, поэтому
        # сначала дешёвая проверка типа: иначе перестройка главной
        # (сотни событий) тратит время на питон-вызовы (Task 45)
        etype = event.type()
        if etype == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow():
            if ((obj.windowType() == Qt.WindowType.Popup and obj.objectName() != "comboPopup")
                    or obj.inherits("QTipLabel")):
                fade_popup(obj)
        if etype == QEvent.Type.KeyPress:
            if self._annual_recap is not None and self._annual_recap.isVisible() and (
                obj is self._annual_recap or isinstance(obj, QWidget) and self._annual_recap.isAncestorOf(obj)
            ):
                if event.key() == Qt.Key.Key_Escape:
                    self._close_annual_recap()
                    return True
                if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
                    self._annual_recap.advance(-1 if event.key() == Qt.Key.Key_Left else 1)
                    return True
            if event.key() != Qt.Key.Key_Escape:
                return False
            if QApplication.activePopupWidget() is not None:
                return False  # Сначала закрывается выпадающий список.
            # Esc в поле поиска: очистить ввод (панель закроется сама)
            if obj is self.top_bar.search_input:
                self.top_bar.search_input.clear()
                return True
            # Esc на страницах: НАЗАД (на шаг). Только когда не открыт
            # ни один оверлей — иначе Esc управляет им
            if not self._any_overlay_visible():
                current = self.pages.currentWidget()
                if current in (self.list_page, self.album_page,
                               self.artist_page, self.artist_editor, self.members_page, self.member_page):
                    self.search_panel.hide()
                    self._go_back()
                    return True
            return False
        if etype == QEvent.Type.MouseButtonPress \
                and self.search_panel.isVisible() \
                and isinstance(obj, QWidget):
            # Клик мимо панели и поля поиска — закрыть панель
            if not self._is_over_search_widgets(obj):
                self.search_panel.hide()
        return False

    def _any_overlay_visible(self) -> bool:
        """Открыт ли хоть один полнооконный оверлей?"""
        return any(
            overlay is not None and overlay.isVisible()
            for overlay in (
                self._overlay,             # мастер создания/редактирования
                self._choice_overlay,      # выбор способа создания
                self._delete_overlay,      # подтверждение удаления
                self._rate_overlay,        # мастер оценивания (локально)
                self._after_create_overlay,  # «оценить сейчас?»
                self._profile_overlay,     # профиль (вход/регистрация)
                self._cloud_upload,
                self._news_dialog,
                self._track_notes,
                self._annual_recap,
            )
        )

    def _is_over_search_widgets(self, widget: QWidget) -> bool:
        """Клик пришёлся на панель результатов или поле поиска?"""
        center = widget.mapToGlobal(widget.rect().center())
        for target in (self.search_panel, self.top_bar.search_input):
            if target.rect().contains(target.mapFromGlobal(center)):
                return True
        return False

    def open_cloud_upload(self) -> None:
        self.search_panel.hide()
        self._cloud_upload.open()

    def _compare_cloud_library(self) -> None:
        if self._any_overlay_visible() or self.pages.currentWidget() is self.artist_editor:
            return
        self.search_panel.hide()
        self._cloud_upload.compare()

    def _on_cloud_downloaded(self, skipped: int) -> None:
        self.home_page.refresh()
        self._refresh_recap_year()
        albums = {album.id: album for album in STORE.albums}
        artists = {artist.name: artist for artist in STORE.artists}
        self._nav_stack = [(page, albums.get(data.id, data) if isinstance(data, Album)
                            else artists.get(data.name, data) if isinstance(data, Artist) else data)
                           for page, data in self._nav_stack]
        if self.album_page.album is not None:
            self.album_page.set_album(albums.get(self.album_page.album.id, self.album_page.album))
        if self.artist_page.artist is not None:
            self.artist_page.set_artist(artists.get(self.artist_page.artist.name, self.artist_page.artist))
        if self.pages.currentWidget() is self.list_page:
            self.list_page.show_mode(self.list_page.mode)
        message = "Библиотека загружена из облака."
        if skipped:
            message += f" Сохранены локальные правки. Записей с отличиями: {skipped}."
        notify(self, message)

    def _on_cloud_members_changed(self, _members: dict[str, str]) -> None:
        self._on_cloud_session_changed(self._cloud_upload.catalog_session())

    def open_news(self) -> None:
        self.search_panel.hide()
        self._news_dialog.open()

    def start_cloud(self) -> None:
        self._cloud_upload.comparison_finished.connect(
            self._show_update_news, Qt.ConnectionType.SingleShotConnection
        )
        self._cloud_upload.start_monitoring()

    def _show_update_news(self) -> None:
        if self.isVisible() and first_start_after_update():
            self.open_news()

    def _cloud_display_name(self, session: CloudSession) -> str:
        return session.display_name or self._cloud_upload.members().get(session.user_id, "")

    def _on_cloud_session_changed(self, session: CloudSession | None) -> None:
        members = self._cloud_upload.rating_members()
        self.album_page.set_priority_members(members)
        avatars = self._cloud_upload.avatars()
        changed_albums = STORE.update_rater_names(members)
        if changed_albums:
            self.home_page.refresh()
        if self._rate_overlay is not None:
            self._rate_overlay.set_cloud_members(members, avatars)
        if self.album_page.album is not None and self.album_page.album.id in changed_albums:
            self.album_page.set_album(self.album_page.album)
        self._refresh_network()
        if self._profile_overlay is None or not self._profile_overlay.isVisible():
            return
        if session is None:
            self._profile_overlay.close_overlay()
        else:
            self._profile_overlay.set_account(
                session, self._cloud_display_name(session), avatars.get(session.user_id, ""),
            )

    def _open_member(self, user_id: str) -> None:
        if user_id in self._cloud_upload.rating_members():
            self._push_current()
            self._show_network(user_id)

    def _show_network(self, user_id: str = "", tab: int = 0, *, back: bool = False,
                      records: dict[int, list[dict]] | None = None) -> None:
        if self.pages.currentWidget() not in (self.members_page, self.member_page):
            self.search_panel.hide()
        members = member_profiles(self._cloud_upload.rating_members(), self._cloud_upload.avatars(),
                                  STORE.library_albums())
        if user_id in members:
            if records is None:
                records = self._recap_records()
            years = participant_years(records, user_id, members[user_id].legacy_name)
            self.member_page.set_member(members, user_id, years, tab)
            self._show_page(self.member_page, back=back)
        else:
            self.members_page.set_members(members)
            self._show_page(self.members_page, back=back)

    def _refresh_network(self, records: dict[int, list[dict]] | None = None) -> None:
        current = self.pages.currentWidget()
        if current is self.members_page:
            self._show_network()
        elif current is self.member_page:
            if self.member_page.user_id not in self._cloud_upload.rating_members():
                if self._annual_recap is not None and self._annual_recap.member_name:
                    self._close_annual_recap()
                self._go_back()
            else:
                self._show_network(self.member_page.user_id, self.member_page.tabs.checkedId(), records=records)

    # --- Навигация со стеком: каждый экран помнит, откуда открыт ---
    def _push_current(self) -> None:
        """Запомнить текущий экран как точку возврата (шаг назад)."""
        current = self.pages.currentWidget()
        if current is self.album_page and self.album_page.album is not None:
            self._nav_stack.append(("album", self.album_page.album))
        elif current is self.artist_page and \
                self.artist_page.artist is not None:
            self._nav_stack.append(("artist", self.artist_page.artist))
        elif current is self.list_page:
            self._nav_stack.append(("list", self.list_page.mode))
        elif current is self.members_page:
            self._nav_stack.append(("members", None))
        elif current is self.member_page:
            self._nav_stack.append(("member", (self.member_page.user_id, self.member_page.tabs.checkedId())))
        else:
            self._nav_stack.append(("home", None))

    def _go_back(self) -> None:
        """Вернуться на шаг назад (или на главную, если истории нет).

        Экраны при возврате перечитывают данные: база могла измениться
        (например, альбом удалён). Удалённый альбом в истории
        пропускается — возврат происходит дальше по стеку.

        Направление перехода — «назад» (Task 39): прежняя страница
        растворяется со сдвигом вправо, новая приходит слева.
        """
        while self._nav_stack:
            kind, obj = self._nav_stack.pop()
            if kind == "album" and any(a is obj for a in STORE.albums):
                self.album_page.set_album(obj)
                self._show_page(self.album_page, back=True)
                return
            if kind == "artist" and any(a is obj for a in STORE.artists):
                self.artist_page.set_artist(obj)
                self._show_page(self.artist_page, back=True)
                return
            if kind == "members":
                self._show_network(back=True)
                return
            if kind == "member" and obj[0] in self._cloud_upload.rating_members():
                self._show_network(*obj, back=True)
                return
            if kind == "list":
                self.list_page.show_mode(obj)
                self._show_page(self.list_page, back=True)
                return
            if kind == "home":
                break
        self._show_home()

    def _show_page(self, page: QWidget, back: bool = False) -> None:
        """Переключить страницу рабочей зоны с учётом направления.

        Вперёд (открытие) — снимок прежней страницы уезжает влево;
        назад — вправо. Анимацию выполняет AnimatedStackedWidget.
        """
        self.pages.set_direction(-1 if back else 1)
        self.pages.setCurrentWidget(page)
        self._sync_destination()

    def _show_update_progress(self, progress: int) -> None:
        release = self.updates.release
        if release is not None:
            self.sidebar.set_update_state(release.version, progress)

    def _sync_destination(self) -> None:
        current = self.pages.currentWidget()
        if current is self.home_page:
            destination = "home"
        elif current is self.list_page:
            destination = self.list_page.mode
        elif current in (self.members_page, self.member_page):
            destination = "members"
        else:
            destination = None
            for kind, value in reversed(self._nav_stack):
                if kind in ("members", "member"):
                    destination = "members"
                    break
                if kind in ("home", "list"):
                    destination = value if kind == "list" else "home"
                    break
        self.sidebar.set_destination(destination)

    def _open_destination(self, destination: str) -> None:
        current = self.pages.currentWidget()
        if destination == "home" and current is not self.home_page:
            self._nav_stack.clear()
            self.search_panel.hide()
            self._show_home()
        elif destination == "members":
            if current is self.member_page:
                self._go_back()
            elif current is not self.members_page:
                self._push_current()
                self._show_network()
        elif destination != "home" and (
            current is not self.list_page or self.list_page.mode != destination
        ):
            self.open_list(destination)
        self._sync_destination()

    def _show_home(self) -> None:
        """Главная: база могла измениться — обновляем.

        Возврат на главную — это всегда «назад»: снимок уходящей
        страницы уезжает вправо, карточки главной появляются каскадом.
        """
        self.home_page.refresh()
        self.home_page.play_entrance()
        self._show_page(self.home_page, back=True)

    def open_album(self, album: Album) -> None:
        self._push_current()
        self.search_panel.hide()
        self.album_page.set_priority_members(self._cloud_upload.rating_members())
        self.album_page.set_album(album)
        self.pages.setCurrentWidget(self.album_page)

    def close_album(self) -> None:
        """Выход со страницы альбома — на шаг назад."""
        self._go_back()

    def open_artist(self, artist: Artist) -> None:
        """Страница исполнителя: фото, имя, жанр, дискография."""
        self._push_current()
        self.search_panel.hide()
        self.artist_page.set_artist(artist)
        self.pages.setCurrentWidget(self.artist_page)

    def open_artist_by_name(self, name: str) -> None:
        """Клик по имени исполнителя на странице альбома."""
        artist = STORE.find_artist(name)
        if artist is not None:
            self.open_artist(artist)

    def close_artist(self) -> None:
        """Выход со страницы исполнителя — на шаг назад."""
        self._go_back()

    # --- Редактирование исполнителя (страница в рабочей зоне) ---------
    def open_artist_editor(self, artist: Artist | None) -> None:
        """«Редактировать» на странице исполнителя → его редактор.

        В отличие от альбома (полнооконный мастер) редактор занимает
        только основное поле: точка возврата — та же страница
        исполнителя (push в стек навигации).
        """
        if artist is None:
            return
        self.search_panel.hide()
        self._push_current()
        self.artist_editor.set_artist(artist)
        self.pages.setCurrentWidget(self.artist_editor)

    def _on_artist_saved(self, artist: Artist) -> None:
        """Исполнитель сохранён: обновить экраны и вернуться к нему.

        Объект Artist мутирует на месте (в том числе при
        переименовании), поэтому возврат по стеку — «(artist, obj)»
        — перечитает уже обновлённые данные.
        """
        self.home_page.refresh()
        self._go_back()

    def open_list(self, mode: str) -> None:
        """Открыть коллекцию из главной страницы или боковой панели."""
        self._push_current()
        self.search_panel.hide()
        # Область появления карточек определяется при выборе раздела.
        self.list_page.verticalScrollBar().setValue(0)
        self.list_page.show_mode(mode)
        self._show_page(self.list_page)

    def close_list(self) -> None:
        """Выход из «Смотреть все» — на шаг назад."""
        self._go_back()

    # --- Мастер создания альбома (полнооконный оверлей) ---
    def open_create_choice(self, *, suggesting: bool = False) -> None:
        """Открыть ручное создание, импорт по ссылке или поиск в каталоге."""
        self.search_panel.hide()
        self._choice_proposer = None
        if suggesting:
            session = self._cloud_upload.catalog_session()
            if session is None:
                self._cloud_upload.open_sign_in()
                return
            self._choice_proposer = (session.user_id, self._cloud_display_name(session) or "Участник")
        if self._choice_overlay is None:
            catalog = MusicCatalog(self._cloud_upload.catalog_session, self)
            self._choice_overlay = CreateChoiceOverlay(
                self, catalog=catalog, import_progress=self._album_import_progress,
            )
            self._choice_overlay.cloud_sign_in_requested.connect(self._cloud_upload.open_sign_in)
            self._choice_overlay.manual_requested.connect(
                lambda: self.open_create_album(proposer=self._choice_proposer)
            )
            self._choice_overlay.album_loaded.connect(self._open_auto_filled)
        self._choice_overlay.open()

    def open_create_album(self, *, proposer: tuple[str, str] | None = None) -> None:
        self.search_panel.hide()
        if self._overlay is None:
            self._overlay = CreateAlbumOverlay(self, import_progress=self._album_import_progress)
            self._overlay.album_created.connect(self._on_album_created)
            self._overlay.album_updated.connect(self._on_album_updated)
        self._overlay.reset(proposer=proposer)
        self._overlay.setGeometry(self.rect())
        self._overlay.show()
        self._overlay.raise_()

    def _open_auto_filled(
        self,
        data: DeezerAlbum | SpotifyAlbum | YTMusicAlbum | GeniusAlbum
        | YandexMusicAlbum,
    ) -> None:
        """Ссылка загрузилась: мастер с заполненными данными + предупреждение."""
        self.open_create_album(proposer=self._choice_proposer)
        self._overlay.apply_auto_fill(data)
        self._overlay.open_autofill_warning()

    # --- Удаление альбома или исполнителя ---
    def _confirm_delete(self, item: Album | Artist | None) -> None:
        if item is None:
            return
        self.search_panel.hide()
        if self._delete_overlay is None:
            self._delete_overlay = DeleteConfirmOverlay(self)
            self._delete_overlay.confirmed.connect(self._delete_selected)
        self._pending_delete = item
        if isinstance(item, Album):
            title = "Удалить альбом?"
            body = (f"«{item.title}» и его треки будут удалены из библиотеки. "
                    "Исполнители останутся в базе. Действие нельзя отменить.")
        else:
            title = "Удалить исполнителя?"
            body = (f"«{item.name}» будет удалён из локальной библиотеки и из списков "
                    "исполнителей альбомов и треков. Альбомы, треки и оценки сохранятся.")
        self._delete_overlay.open(title, body)

    def _delete_selected(self) -> None:
        item, self._pending_delete = self._pending_delete, None
        if isinstance(item, Album):
            try:
                STORE.delete_album(item)
            except sqlite3.Error:
                notify(self, "Не удалось удалить альбом из локальной базы.", KIND_ERROR)
                return
            self._nav_stack.clear()
            self._show_home()
        elif isinstance(item, Artist):
            try:
                STORE.delete_artist(item)
            except sqlite3.Error:
                notify(self, "Не удалось удалить исполнителя из локальной базы.", KIND_ERROR)
                return
            self.home_page.refresh()
            self._go_back()

    # --- Редактирование альбома (кнопка «Редактировать») ---
    def _open_edit_album(self, album: Album | None) -> None:
        """Мастер создания в режиме редактирования существующего альбома."""
        if album is None:
            return
        self.search_panel.hide()
        if self._overlay is None:
            self._overlay = CreateAlbumOverlay(self, import_progress=self._album_import_progress)
            self._overlay.album_created.connect(self._on_album_created)
            self._overlay.album_updated.connect(self._on_album_updated)
        self._overlay.open_for_edit(album)
        self._overlay.setGeometry(self.rect())
        self._overlay.show()
        self._overlay.raise_()

    def _on_album_updated(self, album: Album) -> None:
        """Альбом отредактирован: обновить главную и его страницу."""
        self.home_page.refresh()
        if (
            self.pages.currentWidget() is self.album_page
            and self.album_page.album is album
        ):
            self.album_page.set_album(album)

    def open_rate_album(self, album: Album | None) -> None:
        if album is None:
            return
        self.search_panel.hide()
        if self._rate_overlay is None:
            self._rate_overlay = RateAlbumOverlay(self, notes_dialog=self._track_notes)
            self._rate_overlay.album_rated.connect(self._on_album_rated)
            self._rate_overlay.notes_requested.connect(self._track_notes.open_track)
        if self._rate_overlay.resume_listening():
            return
        self._rate_overlay.set_cloud_members(self._cloud_upload.rating_members(), self._cloud_upload.avatars())
        self._rate_overlay.open_for(album)
        self._cloud_upload.poll()

    def _on_album_rated(self, album: Album) -> None:
        """Оценки сохранены: обновить главную и страницу альбома."""
        self.home_page.refresh()
        self._refresh_recap_year()
        if self.pages.currentWidget() is self.list_page:
            self.list_page.show_mode(self.list_page.mode)
        if (
            self.pages.currentWidget() is self.album_page
            and self.album_page.album is album
        ):
            self.album_page.set_album(album)

    def _offer_rate_after_create(self, album: Album) -> None:
        """После создания: «Вы успешно создали альбом, хотите оценить
        его сейчас?» — «Да» открывает мастер оценивания."""
        if self._after_create_overlay is None:
            self._after_create_overlay = RateAfterCreateOverlay(self)
            self._after_create_overlay.accepted.connect(self._rate_after_create)
        self._after_create_album = album
        self._after_create_overlay.open()

    def _rate_after_create(self) -> None:
        album = self._after_create_album
        self._after_create_album = None
        self.open_rate_album(album)

    # --- Профиль (вход / регистрация / аккаунт) ---
    def open_profile(self) -> None:
        """Кнопка профиля в сайдбаре — окно входа или карточки аккаунта."""
        self.search_panel.hide()
        session = self._cloud_upload.catalog_session()
        if session is None:
            self._cloud_upload.open_sign_in()
            return
        if self._profile_overlay is None:
            self._profile_overlay = ProfileOverlay(self)
            self._profile_overlay.logout_requested.connect(self._cloud_upload.logout)
            self._profile_overlay.display_name_requested.connect(self._cloud_upload.update_display_name)
            self._cloud_upload.display_name_finished.connect(self._profile_overlay.display_name_finished)
            self._profile_overlay.avatar_requested.connect(self._cloud_upload.update_avatar)
            self._cloud_upload.avatar_finished.connect(self._profile_overlay.avatar_finished)
            self._profile_overlay.db_imported.connect(self._on_db_imported)
            self._profile_overlay.recap_requested.connect(self._open_recap_from_profile)
            self._profile_overlay.transition_changed.connect(self._on_transition_changed)
        self._profile_overlay.set_recap_years(tuple(sorted(self._recap_records(), reverse=True)))
        self._profile_overlay.open(
            session, self._cloud_display_name(session), self._cloud_upload.avatars().get(session.user_id, ""),
        )

    def _on_transition_changed(self, seconds: int) -> None:
        if self._rate_overlay is not None:
            self._rate_overlay.set_transition_seconds(seconds)

    def _on_db_imported(self) -> None:
        """База импортирована (Task 30): обновить экраны.

        Локальное наполнение сменилось целиком: старые объекты Album
        недействительны (стек навигации очищается — возврат «по шагам»
        к ним не имеет смысла), показывается главная. Страницы альбома/исполнителя перечитываются при
        каждом открытии, поэтому отдельно их обновлять не нужно.
        """
        self._nav_stack.clear()
        self._show_home()
        self._refresh_recap_year()
        self._cloud_upload.poll()

    # --- Фоновая дозагрузка фото исполнителей с Deezer ---
    def _start_art_backfill(self) -> None:
        if self._backfiller is None:
            self._backfiller = ArtBackfiller(self)
            # Каждая скачанная картинка сразу появляется на главной
            self._backfiller.changed.connect(self.home_page.refresh)
        self._backfiller.start()

    def _on_album_created(self, album: Album) -> None:
        self.home_page.refresh()
        self._start_art_backfill()
        if album.recommendation:
            self.list_page.show_mode(MODE_SUGGESTIONS)
        else:
            self._offer_rate_after_create(album)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._annual_recap is not None and self._annual_recap.isVisible():
            self._annual_recap.setGeometry(self.centralWidget().rect())
        if self._overlay is not None and self._overlay.isVisible():
            self._overlay.setGeometry(self.rect())
        if self._choice_overlay is not None and self._choice_overlay.isVisible():
            self._choice_overlay.setGeometry(self.rect())
        if self._delete_overlay is not None and self._delete_overlay.isVisible():
            self._delete_overlay.setGeometry(self.rect())
        if self._rate_overlay is not None:
            self._rate_overlay.reposition_mini_player()
            if self._rate_overlay.isVisible():
                self._rate_overlay.setGeometry(self.rect())
        if self._after_create_overlay is not None \
                and self._after_create_overlay.isVisible():
            self._after_create_overlay.setGeometry(self.rect())
        if self._profile_overlay is not None \
                and self._profile_overlay.isVisible():
            self._profile_overlay.setGeometry(self.rect())
        if self.search_panel.isVisible():
            self._reposition_search_panel()

    def closeEvent(self, event) -> None:
        if self._rate_overlay is not None:
            self._rate_overlay._close_player()
        super().closeEvent(event)
        if event.isAccepted():
            self._cloud_upload.stop_monitoring()

    # --- Анимация открытия (Task 31) ---------------------------------------
    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._drop_played:
            self._drop_played = True
            # Дать компоновке пересчитаться после показа — затем
            # содержимое «падает» сверху с проявлением
            QTimer.singleShot(0, self._play_open_drop)

    def _play_open_drop(self) -> None:
        """Падение содержимого главного окна при его первом показе."""
        # Дожать отложенную компоновку (в т.ч. после асинхронного
        # maximize Windows): финальные позиции должны быть захвачены
        # настоящими, иначе падение уйдёт «не туда»
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        root_lay = self.layout()
        if root_lay is not None:
            root_lay.activate()
        run_drop_in(
            list(self._drop_targets),
            block_container=self.centralWidget(),
        )
