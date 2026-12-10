"""Выбор ручного создания альбома, импорта по ссылке или поиска в каталоге."""

from operator import itemgetter

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QPoint,
    QSize,
    Qt,
    QUrl,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QKeySequence,
    QPainter,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.models import AlbumSearchResult, release_type_label
from app.services import deezer, genius, spotify, ytmusic, yandex_music
from app.services.deezer import DeezerAlbum, DeezerError
from app.services.genius import GeniusAlbum, GeniusError
from app.services.music_catalog import CatalogError, MusicCatalog
from app.services.search import NO_MATCH, SHORT_QUERY_LENGTH, match_rank, normalize_search
from app.services.spotify import SpotifyAlbum, SpotifyError
from app.services.yandex_music import YandexMusicAlbum, YandexMusicError
from app.services.ytmusic import YTMusicAlbum, YTMusicError
from app.store import STORE
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.scroll_bar import install_slim_scrollbars
from app.ui.widgets.task_progress import TaskProgressBar
from app.ui.widgets.toast import KIND_ERROR, notify
from app.ui.dialogs.album_import_progress import AlbumImportProgress
from app.ui.dialogs.exit_confirm_dialog import _make_blurred

CARD_SIZE = (460, 380)
CHOICE_BUTTON_WIDTH = 280  # кнопки выбора — фиксированной ширины по центру
SEARCH_PAGE = 2
SEARCH_TITLES = {"spotify": "Поиск в Spotify", "yandex": "Поиск в Яндекс Музыке"}
RISE_MS = 320            # подъём с низа + проявление
BLUR_RADIUS = 26         # сила блюра фона (как в диалоге трека)

NOT_LINK_MSG = (
    "Это не ссылка на альбом Deezer, Spotify, YouTube Music, "
    "Genius или Яндекс Музыки. Примеры: "
    "https://www.deezer.com/album/123456, "
    "https://open.spotify.com/album/4LH4d3cOWNNsVw41Gqt2kv, "
    "https://music.youtube.com/playlist?list=OLAK5uy_…, "
    "https://genius.com/albums/Artist/Album, "
    "https://music.yandex.ru/album/123456"
)


def detect_provider(link: str) -> str:
    """Провайдер ссылки: 'deezer' | 'spotify' | 'ytmusic' | 'genius' |
    'yandex' | '' (не распознана)."""
    text = link.strip()
    if not text:
        return ""
    if text.casefold().startswith("spotify:album:"):
        return "spotify"
    if "://" not in text:
        text = "https://" + text
    host = QUrl(text).host().casefold()
    if "spotify" in host:
        return "spotify"
    if "deezer" in host:
        return "deezer"
    if "youtube" in host or host == "youtu.be":
        return "ytmusic"
    if host == "genius.com" or host.endswith(".genius.com"):
        return "genius"
    if yandex_music.is_yandex_music_host(host):
        return "yandex"
    return ""



class CreateChoiceOverlay(QWidget):
    """Выбор создания вручную, импорта по ссылке или поиска в каталоге."""

    manual_requested = Signal()       # «Создать вручную»
    album_loaded = Signal(object)     # данные альбома — загрузка удалась
    cloud_sign_in_requested = Signal()

    def __init__(self, parent: QWidget, *, catalog: MusicCatalog | None = None,
                 import_progress: AlbumImportProgress | None = None) -> None:
        super().__init__(parent)
        self._catalog = catalog
        self._import_progress = import_progress or AlbumImportProgress(self)
        self.setObjectName("choiceOverlay")
        self._bg: QPixmap | None = None
        self._loading = False
        self._dup_link: str | None = None  # ссылка уже созданного альбома
        self._search_provider = "spotify"

        self.card = QWidget(self)
        self.card.setObjectName("dialogCard")
        self.card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.card.setFixedSize(*CARD_SIZE)

        self._fx = QGraphicsOpacityEffect(self.card)
        self._fx.setOpacity(1.0)
        self.card.setGraphicsEffect(self._fx)

        card_v = QVBoxLayout(self.card)
        card_v.setContentsMargins(24, 22, 24, 22)
        card_v.setSpacing(12)

        self.pages = QStackedWidget(self.card)
        card_v.addWidget(self.pages)
        self.pages.addWidget(self._make_choice_page())
        self.pages.addWidget(self._make_link_page())
        self.pages.addWidget(self._make_search_page())
        self.progress = TaskProgressBar(self.card)
        card_v.addWidget(self.progress)

        QShortcut(QKeySequence(Qt.Key.Key_Escape), self).activated.connect(
            self.handle_escape
        )

    # ==================================================================
    # Страница 0: выбор способа
    # ==================================================================
    def _make_choice_page(self) -> QWidget:
        page = QWidget(self.card)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)

        title = QLabel("Создание альбома", page)
        title.setObjectName("dialogTitle")
        v.addWidget(title)

        subtitle = QLabel("Как создадим новый альбом?", page)
        subtitle.setObjectName("emptyHint")
        v.addWidget(subtitle)

        v.addSpacing(6)

        # Кнопки НЕ на всю ширину карточки, а фиксированной ширины
        # по центру: растянутые на всю карточку, при ховере (+10 %)
        # они вырастали за её скруглённые края
        self.btn_manual = HoverButton("Создать вручную", page)
        self.btn_manual.setObjectName("choiceButton")
        self.btn_manual.setFixedWidth(CHOICE_BUTTON_WIDTH)
        self.btn_manual.clicked.connect(self._choose_manual)
        v.addWidget(self.btn_manual, 0, Qt.AlignmentFlag.AlignHCenter)

        self.btn_auto = HoverButton("Создать автоматически", page)
        self.btn_auto.setObjectName("choiceButton")
        self.btn_auto.setFixedWidth(CHOICE_BUTTON_WIDTH)
        self.btn_auto.clicked.connect(self._choose_auto)
        v.addWidget(self.btn_auto, 0, Qt.AlignmentFlag.AlignHCenter)

        self.btn_spotify = HoverButton("Найти в Spotify", page)
        self.btn_spotify.setObjectName("choiceButton")
        self.btn_spotify.setFixedWidth(CHOICE_BUTTON_WIDTH)
        self.btn_spotify.clicked.connect(lambda: self._choose_search("spotify"))
        v.addWidget(self.btn_spotify, 0, Qt.AlignmentFlag.AlignHCenter)

        self.btn_yandex = HoverButton("Найти в Яндекс Музыке", page)
        self.btn_yandex.setObjectName("choiceButton")
        self.btn_yandex.setFixedWidth(CHOICE_BUTTON_WIDTH)
        self.btn_yandex.clicked.connect(lambda: self._choose_search("yandex"))
        v.addWidget(self.btn_yandex, 0, Qt.AlignmentFlag.AlignHCenter)

        v.addStretch(1)

        cancel_row = QHBoxLayout()
        # Сдвиг «Отмена» чуть левее и выше: при ховер-росте (+10 %)
        # кнопка не должна добираться до невидимых границ карточки
        # (справа/снизу она слегка «пропадает»)
        cancel_row.setContentsMargins(0, 0, 12, 10)
        cancel_row.addStretch(1)
        self.btn_cancel = HoverButton("Отмена", page)
        self.btn_cancel.setObjectName("ghostButton")
        self.btn_cancel.clicked.connect(self.close_overlay)
        cancel_row.addWidget(self.btn_cancel)
        v.addLayout(cancel_row)
        return page

    # ==================================================================
    # Страница 1: ссылка на альбом Deezer
    # ==================================================================
    def _make_link_page(self) -> QWidget:
        page = QWidget(self.card)
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(12)

        title = QLabel("Автоматическое создание", page)
        title.setObjectName("dialogTitle")
        v.addWidget(title)

        caption = QLabel(
            "Вставьте ссылку на альбом Deezer, Spotify, YouTube Music, "
            "Genius или Яндекс Музыки:",
            page,
        )
        caption.setObjectName("fieldLabel")
        caption.setWordWrap(True)
        v.addWidget(caption)

        self.input_link = QLineEdit(page)
        self.input_link.setPlaceholderText(
            "https://www.deezer.com/album/123456"
        )
        self.input_link.textChanged.connect(self._on_link_changed)
        self.input_link.returnPressed.connect(self._try_load)
        v.addWidget(self.input_link)

        # Ход загрузки (приглушённая надпись — индикатор процесса,
        # а не уведомление: ошибки уходят в тосты, Task 31)
        self.lbl_status = QLabel("", page)
        self.lbl_status.setObjectName("emptyHint")
        self.lbl_status.hide()
        v.addWidget(self.lbl_status)

        v.addStretch(1)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        # Кнопки не должны упираться в невидимые границы страницы:
        # страница (QStackedWidget) обрезает детей по своим границам,
        # и при ховер-росте (+10 %) у «Назад» срезался ЛЕВЫЙ край
        # (она стоит вплотную к границе, х = 0), а «Загрузить» без
        # правого поля резался бы справа. Отступы 10/12 дают запас;
        # нижнее поле 10 приподнимает ряд от нижней границы
        buttons.setContentsMargins(10, 0, 12, 10)
        self.btn_back = HoverButton("← Назад", page)
        self.btn_back.setObjectName("ghostButton")
        self.btn_back.clicked.connect(self._back_to_choice)
        buttons.addWidget(self.btn_back)
        buttons.addStretch(1)
        self.btn_load = HoverButton("Загрузить", page)
        self.btn_load.setObjectName("primaryButton")
        self.btn_load.setEnabled(False)
        self.btn_load.clicked.connect(self._try_load)
        buttons.addWidget(self.btn_load)
        v.addLayout(buttons)
        return page

    def _make_search_page(self) -> QWidget:
        page = QWidget(self.card)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)

        self.lbl_search_title = QLabel(page)
        self.lbl_search_title.setObjectName("dialogTitle")
        layout.addWidget(self.lbl_search_title)

        fields = QHBoxLayout()
        fields.setContentsMargins(0, 0, 8, 0)
        fields.setSpacing(10)
        self.input_search_query = QLineEdit(page)
        self.input_search_query.setPlaceholderText("Название альбома или исполнитель")
        self.input_search_query.setAccessibleName("Поиск альбомов")
        self.input_search_query.setMaxLength(spotify.SEARCH_QUERY_LIMIT)
        fields.addWidget(self.input_search_query, 1)
        self.btn_search = HoverButton("Найти", page)
        self.btn_search.setObjectName("primaryButton")
        self.btn_search.setEnabled(False)
        fields.addWidget(self.btn_search)
        layout.addLayout(fields)

        self.search_results = QListWidget(page)
        self.search_results.setObjectName("catalogResults")
        self.search_results.setAccessibleName("Найденные альбомы")
        self.search_results.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.search_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        install_slim_scrollbars(self.search_results)
        layout.addWidget(self.search_results, 1)

        self.lbl_search_status = QLabel(page)
        self.lbl_search_status.setObjectName("emptyHint")
        self.lbl_search_status.setWordWrap(True)
        self.lbl_search_status.hide()
        layout.addWidget(self.lbl_search_status)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(10, 0, 12, 10)
        self.btn_search_back = HoverButton("← Назад", page)
        self.btn_search_back.setObjectName("ghostButton")
        self.btn_search_back.clicked.connect(self._back_to_choice)
        buttons.addWidget(self.btn_search_back)
        buttons.addStretch(1)
        self.btn_search_load = HoverButton("Загрузить", page)
        self.btn_search_load.setObjectName("primaryButton")
        self.btn_search_load.setEnabled(False)
        buttons.addWidget(self.btn_search_load)
        layout.addLayout(buttons)

        self.input_search_query.textChanged.connect(self._on_search_query_changed)
        self.input_search_query.returnPressed.connect(self._try_search)
        self.btn_search.clicked.connect(self._try_search)
        self.search_results.currentItemChanged.connect(self._sync_search_state)
        self.search_results.itemActivated.connect(lambda _item: self._load_search_result())
        self.btn_search_load.clicked.connect(self._load_search_result)
        return page

    # ==================================================================
    # Поведение
    # ==================================================================
    def _choose_manual(self) -> None:
        self.close_overlay()
        self.manual_requested.emit()

    def _choose_auto(self) -> None:
        self._show_error("")
        self._show_dup("")
        self.pages.setCurrentIndex(1)
        self.input_link.setFocus()

    def _choose_search(self, provider: str) -> None:
        if provider != self._search_provider:
            self._search_provider = provider
            self.input_search_query.clear()
            self._on_search_query_changed()
        self.lbl_search_title.setText(SEARCH_TITLES[provider])
        self.pages.setCurrentIndex(SEARCH_PAGE)
        self.input_search_query.setFocus()

    def _back_to_choice(self) -> None:
        if self._loading:
            return
        self._show_error("")
        self._show_dup("")
        self.input_link.clear()
        self.pages.setCurrentIndex(0)

    def _on_search_query_changed(self) -> None:
        self.search_results.clear()
        self.lbl_search_status.hide()
        self._sync_search_state()

    def _selected_search_album(self) -> AlbumSearchResult | None:
        item = self.search_results.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item is not None else None

    def _sync_search_state(self, *_args) -> None:
        album = self._selected_search_album()
        self.btn_search.setEnabled(not self._loading and bool(self.input_search_query.text().strip()))
        self.btn_search_load.setEnabled(
            not self._loading and album is not None and STORE.find_album_by_source(self._source_id(album)) is None
        )

    def _try_search(self) -> None:
        query = self.input_search_query.text().strip()
        if self._loading or not query or self.pages.currentIndex() != SEARCH_PAGE:
            return

        is_spotify = self._search_provider == "spotify"
        catalog = self._available_catalog() if is_spotify else None
        local = is_spotify and spotify.load_credentials() is not None
        if is_spotify and not self._has_spotify_access(catalog, local):
            return

        self.search_results.clear()
        self._set_loading(True, SEARCH_TITLES[self._search_provider] + "…")
        try:
            results = (self._spotify_request(spotify.search_albums, query, catalog, local)
                       if is_spotify else yandex_music.search_albums(query))
        except (SpotifyError, CatalogError, YandexMusicError) as error:
            results = None
            if self.isVisible():
                self._show_error(str(error))
        finally:
            self._set_loading(False)

        if results is None or not self.isVisible():
            return
        normalized_query = normalize_search(query)
        ranked = [
            (min(match_rank(normalized_query, name) for name in (album.title, *album.artists)), album)
            for album in results
        ]
        for rank, album in sorted(ranked, key=itemgetter(0)):
            if len(normalized_query) <= SHORT_QUERY_LENGTH and rank == NO_MATCH:
                continue
            source_id = self._source_id(album)
            details = [", ".join(album.artists), album.year, release_type_label(album.release_type)]
            if STORE.find_album_by_source(source_id) is not None:
                details.insert(0, "В медиатеке")
            subtitle = " · ".join(filter(None, details))
            item = QListWidgetItem(f"{album.title}\n{subtitle}" if subtitle else album.title)
            item.setSizeHint(QSize(0, 46))
            item.setToolTip(item.text())
            item.setData(Qt.ItemDataRole.UserRole, album)
            self.search_results.addItem(item)
        if self.search_results.count():
            self.search_results.setFocus()
        else:
            self.lbl_search_status.setText("Ничего не найдено.")
            self.lbl_search_status.show()

    def _load_search_result(self) -> None:
        if self.pages.currentIndex() != SEARCH_PAGE:
            return
        album = self._selected_search_album()
        if album is None:
            return
        if STORE.find_album_by_source(self._source_id(album)) is not None:
            self._show_dup("Кажется, этот альбом уже создан.")
            self._sync_search_state()
            return
        if self._search_provider == "spotify":
            link = f"spotify:album:{album.album_id}"
        else:
            link = f"https://music.yandex.ru/album/{album.album_id}"
        self._load_link(link)

    def _source_id(self, album: AlbumSearchResult) -> str:
        return f"{self._search_provider}:{album.album_id}"

    def _on_link_changed(self, *_args) -> None:
        """Текст ссылки меняется: блокировка «уже создан» снимается."""
        if self._dup_link is not None and \
                self.input_link.text().strip() != self._dup_link:
            self._dup_link = None
            self._show_dup("")
        self._sync_load_state()

    def _sync_load_state(self, *_args) -> None:
        text = self.input_link.text().strip()
        blocked = self._dup_link is not None and text == self._dup_link
        self.btn_load.setEnabled(
            bool(text) and not self._loading and not blocked
        )

    def _show_error(self, text: str) -> None:
        """Ошибка загрузки по ссылке — красный тост (Task 31).

        Пустая строка — сброс перед новой попыткой: показывать нечего.
        """
        if text:
            notify(self, text, KIND_ERROR)

    def _show_dup(self, text: str) -> None:
        """Сообщение «этот альбом уже создан» — красный тост (Task 31)."""
        if text:
            notify(self, text, KIND_ERROR)

    def _available_catalog(self) -> MusicCatalog | None:
        return self._catalog if self._catalog is not None and self._catalog.available() else None

    @staticmethod
    def _spotify_request(operation, value: str, catalog: MusicCatalog | None, local_keys: bool):
        if catalog is not None:
            try:
                return operation(value, catalog=catalog)
            except CatalogError:
                if not local_keys:
                    raise
        return operation(value)

    def _has_spotify_access(self, catalog: MusicCatalog | None, local_keys: bool) -> bool:
        if catalog is not None or local_keys:
            return True
        if self._catalog is not None:
            self.cloud_sign_in_requested.emit()
        else:
            self._show_error("Войдите в облачный аккаунт Music Rating для доступа к Spotify.")
        return False

    def _set_loading(self, loading: bool, message: str = "") -> None:
        self._loading = loading
        if loading and message:
            self.progress.begin()
        else:
            self.progress.hide()
        status = self.lbl_search_status if self.pages.currentIndex() == SEARCH_PAGE else self.lbl_status
        status.setText(message)
        status.setVisible(loading and bool(message))
        for widget in (self.btn_back, self.input_link, self.btn_search_back, self.input_search_query, self.search_results):
            widget.setEnabled(not loading)
        self._sync_load_state()
        self._sync_search_state()

    def _try_load(self) -> None:
        self._load_link(self.input_link.text().strip())

    def _load_link(self, link: str) -> None:
        if self._loading or not link:
            return
        # Ссылка уже созданного альбома: запрещаем и повторную загрузку
        # (Enter в поле обходит заблокированную кнопку)
        if link == self._dup_link:
            self._show_dup("Кажется, этот альбом уже создан.")
            return
        provider = detect_provider(link)
        catalog = self._available_catalog()
        local_spotify = provider == "spotify" and spotify.load_credentials() is not None
        spotify_catalog = catalog if provider == "spotify" else None
        if provider == "spotify" and not self._has_spotify_access(spotify_catalog, local_spotify):
            return
        status_texts = {
            "spotify": "Загрузка альбома со Spotify…",
            "ytmusic": "Загрузка альбома с YouTube Music…",
            "genius": "Загрузка альбома с Genius…",
            "yandex": "Загрузка альбома с Яндекс Музыки…",
        }
        self._set_loading(True)
        self._import_progress.open(status_texts.get(provider, "Загрузка альбома с Deezer…"))
        try:
            data: DeezerAlbum | SpotifyAlbum | YTMusicAlbum | GeniusAlbum | YandexMusicAlbum | None = None
            error_text = ""
            try:
                if provider == "spotify":
                    data = self._spotify_request(spotify.load_album_from_link, link, spotify_catalog, local_spotify)
                elif provider == "deezer":
                    data = deezer.load_album_from_link(link)
                elif provider == "ytmusic":
                    data = ytmusic.load_album_from_link(link)
                elif provider == "genius":
                    data = genius.load_album_from_link(link, catalog=catalog) if catalog else genius.load_album_from_link(link)
                elif provider == "yandex":
                    data = yandex_music.load_album_from_link(link)
                else:
                    error_text = NOT_LINK_MSG
            except (
                DeezerError, SpotifyError, YTMusicError, GeniusError,
                YandexMusicError, CatalogError,
            ) as exc:
                error_text = str(exc)

            if not self.isVisible():
                return
            if data is None:
                self._show_error(error_text or "Не удалось загрузить альбом.")
                return
            # Защита от дублей: альбом, созданный по этой ссылке, уже есть
            # (ссылка запоминается за альбомом по id источника)
            if STORE.find_album_by_source(data.album_id) is not None:
                self._dup_link = link
                self._show_dup("Кажется, этот альбом уже создан.")
                self._sync_load_state()
                return
            self.input_link.clear()
            self.close_overlay()
            self.album_loaded.emit(data)
        finally:
            self._set_loading(False)
            self._import_progress.hide()

    # ==================================================================
    # Открытие / закрытие (блюр-фон + подъём карточки, как в треке)
    # ==================================================================
    def open(self) -> None:
        if self._loading:
            return
        parent = self.parentWidget()
        # Снимок ДО показа оверлея — иначе в кадр попал бы он сам
        self._bg = _make_blurred(parent.grab())
        self.setGeometry(parent.rect())

        self._dup_link = None
        self.lbl_status.hide()
        self.input_link.clear()
        self.input_search_query.clear()
        self._on_search_query_changed()
        self.pages.setCurrentIndex(0)
        self._set_loading(False)

        self.show()
        self.raise_()

        target = QPoint(
            (self.width() - CARD_SIZE[0]) // 2,
            (self.height() - CARD_SIZE[1]) // 2,
        )
        self._fx.setOpacity(0.0)
        self.card.move(target.x(), self.height() + 8)

        pos_anim = QPropertyAnimation(self.card, b"pos", self.card)
        pos_anim.setDuration(RISE_MS)
        pos_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        pos_anim.setStartValue(self.card.pos())
        pos_anim.setEndValue(target)
        fade_anim = QPropertyAnimation(self._fx, b"opacity", self.card)
        fade_anim.setDuration(RISE_MS)
        fade_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        fade_anim.setStartValue(0.0)
        fade_anim.setEndValue(1.0)
        group = QParallelAnimationGroup(self.card)
        group.addAnimation(pos_anim)
        group.addAnimation(fade_anim)

        self.card.show()
        group.start(QParallelAnimationGroup.DeletionPolicy.DeleteWhenStopped)
        self.btn_manual.setFocus()

    def close_overlay(self) -> None:
        self.card.hide()
        self.hide()

    def handle_escape(self) -> None:
        if not self.isVisible():
            return  # Esc не должен управлять спрятанным окном
        if self._loading:
            return  # идёт загрузка — Esc игнорируем
        if self.pages.currentIndex() in (1, SEARCH_PAGE):
            self._back_to_choice()
            return
        self.close_overlay()

    # ==================================================================
    # Отрисовка и геометрия
    # ==================================================================
    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        if self._bg is not None:
            painter.drawPixmap(self.rect(), self._bg)
        else:
            painter.fillRect(self.rect(), QColor("#141414"))
        # лёгкое затемнение — карточка читается контрастнее
        painter.fillRect(self.rect(), QColor(0, 0, 0, 70))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.isVisible():
            self.card.move(
                (self.width() - CARD_SIZE[0]) // 2,
                (self.height() - CARD_SIZE[1]) // 2,
            )
            self._fx.setOpacity(1.0)

    def mousePressEvent(self, event) -> None:
        # Клик по фону ничего не делает (закрытие — по кнопкам/Esc)
        event.accept()
