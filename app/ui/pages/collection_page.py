"""Полные списки «Смотреть все» — открываются по плитке на главной.

Режимы (CollectionPage.show_mode):
  "recent"  — «Недавно оценённые»: оценённые альбомы начиная с
              последнего оценённого и до первого оценённого
              (rated_at по убыванию);
  "rated"   — «Оценённые альбомы»: альбомы с оценкой, новее — раньше;
  "unrated" — «Неоценённые альбомы»: альбомы без оценки, новее — раньше;
  "albums"  — «Альбомы»: вся медиатека, новее — раньше;
  "artists" — «Исполнители»: все исполнители базы, новее — раньше
              (как и с обычными альбомами).

Фильтры и сортировка запоминаются для каждого режима до закрытия приложения.
"""

from bisect import bisect_left
from collections.abc import Iterable
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QSpacerItem, QVBoxLayout, QWidget, QWidgetItem,
)

from app.models import Album, Artist, release_type_label
from app.store import STORE
from app.ui.pages.album_detail import BackButton
from app.ui.widgets.album_card import CARD_HEIGHT, CARD_SIZE, GRID_MARGIN_X, GRID_MARGIN_Y, AlbumCard
from app.ui.widgets.artist_card import ArtistCard
from app.ui.widgets.collection_filters import CollectionFilters
from app.ui.widgets.drop_animation import (
    CARD_OFFSET, CARD_REVEAL_MS, queue_card_entrance, queue_drop_in,
)
from app.ui.widgets.flow_layout import FlowLayout
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import SmoothScrollArea, reduced_motion

MODE_RECENT = "recent"
MODE_SUGGESTIONS = "suggestions"
MODE_RATED = "rated"
MODE_UNRATED = "unrated"
MODE_ALBUMS = "albums"
MODE_ARTISTS = "artists"

MODE_TITLES = {
    MODE_RECENT: "Недавно оценённые",
    MODE_SUGGESTIONS: "Стоит оценить",
    MODE_RATED: "Оценённые альбомы",
    MODE_UNRATED: "Неоценённые альбомы",
    MODE_ALBUMS: "Альбомы",
    MODE_ARTISTS: "Исполнители",
}


RATING_BANDS = [(9, "9 и выше"), (7, "7–8,9"), (4, "4–6,9"), (0, "0–3,9")]
ALBUM_COUNTS = [(5, "5 и больше"), (2, "От 2 до 4"), (1, "Один альбом"), (0, "Без альбомов")]


def _band(value: float, bands: list[tuple[int, str]]) -> int:
    return next(low for low, _ in bands if value >= low)


def _key(value: str) -> str:
    return value.strip().casefold()


def _choices(values: Iterable[str], any_label: str, missing: str, *, newest_first: bool = False):
    labels = {}
    for value in values:
        labels.setdefault(_key(value), value.strip())
    options = [(None, any_label)]
    for key in sorted(labels, reverse=newest_first):
        if key:
            options.append((key, labels[key]))
    if "" in labels:
        options.append(("", missing))
    return options


class _CardGrid(FlowLayout):
    """Резервирует размер целой карточки до её появления рядом с экраном."""

    def put_card(self, index: int, card: QWidget) -> None:
        slot = self._items[index]
        self.addChildWidget(card)
        self._items[index] = QWidgetItem(card)
        card.setGeometry(slot.geometry())
        card.show()

    def visible_indices(self, viewport: QWidget, extra_rows: int = 0) -> range:
        # Используем фактическую раскладку, в том числе после изменения ширины окна.
        top = self.parentWidget().mapFrom(viewport, QPoint()).y()
        margin = extra_rows * (CARD_HEIGHT + self.spacing())
        indices = range(self.count())
        start = bisect_left(indices, top - margin, key=lambda i: self.itemAt(i).geometry().bottom())
        end = bisect_left(indices, top + viewport.height() + margin,
                          key=lambda i: self.itemAt(i).geometry().top())
        return range(start, end)


@dataclass(eq=False)
class _Entry:
    item: Album | Artist
    genre: str
    rating: float | None
    albums: list[Album] = field(default_factory=list)
    card: QWidget | None = None

    def matches(self, filters: dict[str, str | int]) -> bool:
        if "genre" in filters and _key(self.genre) != filters["genre"]:
            return False
        if "rating" in filters:
            rating = filters["rating"]
            if rating == "rated":
                if self.rating is None:
                    return False
            elif rating == "unrated":
                if self.rating is not None:
                    return False
            elif self.rating is None or _band(self.rating, RATING_BANDS) != rating:
                return False

        if isinstance(self.item, Artist):
            return "count" not in filters or _band(len(self.albums), ALBUM_COUNTS) == filters["count"]

        album = self.item
        if "artist" in filters:
            names = album.artist_names or [""]
            if not any(_key(name) == filters["artist"] for name in names):
                return False
        if "year" in filters and _key(album.year) != filters["year"]:
            return False
        if "type" in filters and _key(release_type_label(album.release_type)) != filters["type"]:
            return False
        return "region" not in filters or _key(album.region) == filters["region"]


class CollectionPage(SmoothScrollArea):
    """Страница полного списка (режим — один из MODE_*)."""

    back_clicked = Signal()
    album_opened = Signal(object)   # Album — клик по карточке альбома
    suggest_requested = Signal()
    artist_opened = Signal(object)  # Artist — клик по карточке исполнителя

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("collectionPage")
        self.mode: str = MODE_ALBUMS  # текущий режим (для стека навигации)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        # Резервируем ширину полосы, чтобы фильтры не прыгали на короткой
        # выдаче. SlimScrollBar сам не рисует бегунок без прокрутки.
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        container = QWidget(self)
        container.setObjectName("collectionContent")  # фон-градиент (QSS)
        self.setWidget(container)

        root = QVBoxLayout(container)
        root.setContentsMargins(36, 28, 36, 24)
        root.setSpacing(20)

        # --- Кнопка «назад» + заголовок ---
        self.btn_back = BackButton(container)
        self.btn_back.clicked.connect(self.back_clicked.emit)
        head = QHBoxLayout()
        head.addWidget(self.btn_back)
        head.addSpacing(12)
        self.lbl_title = QLabel(container)
        self.lbl_title.setObjectName("detailTitle")
        head.addWidget(self.lbl_title)
        head.addStretch(1)
        root.addLayout(head)

        self.filters = CollectionFilters(container)
        self.filters.changed.connect(self._filters_changed)
        root.addWidget(self.filters)
        self._selection: dict[str, tuple[dict[str, str | int], bool]] = {}
        self._entries: list[_Entry] = []
        self._rows: list[_Entry] = []

        # --- Сетка карточек ---
        self.grid_holder = QWidget(container)
        self.grid = _CardGrid(self.grid_holder, spacing=16)
        self.grid.setContentsMargins(
            GRID_MARGIN_X, GRID_MARGIN_Y, GRID_MARGIN_X, GRID_MARGIN_Y
        )
        root.addWidget(self.grid_holder)

        self.lbl_empty = QLabel("Пока пусто", self.grid_holder)
        self.lbl_empty.setObjectName("emptyHint")
        self.lbl_empty.hide()

        root.addStretch(1)

        self.btn_suggest = HoverButton("Предложить", self)
        self.btn_suggest.setObjectName("primaryButton")
        self.btn_suggest.clicked.connect(self.suggest_requested.emit)
        self.btn_suggest.hide()

    def _position_suggest_button(self) -> None:
        button = self.btn_suggest
        button.adjustSize()
        button.move((self.width() - button.width()) // 2, self.height() - button.height() - 16)

    # --- Режимы ---
    def show_mode(self, mode: str) -> None:
        """Обновить содержимое и восстановить выбор для этого раздела."""
        self._selection[self.mode] = (self.filters.values(), self.filters.toggle.isChecked())
        self.mode = mode
        suggesting = mode == MODE_SUGGESTIONS
        self.btn_suggest.setVisible(suggesting)
        self.setViewportMargins(0, 0, 0, self.btn_suggest.sizeHint().height() + 30 if suggesting else 0)
        if suggesting:
            self._position_suggest_button()
        self.lbl_title.setText(MODE_TITLES.get(mode, ""))
        for row in self._entries:
            if row.card is not None:
                row.card.deleteLater()

        if mode == MODE_ARTISTS:
            discographies = STORE.artist_discographies()
            self._entries = []
            for artist in reversed(STORE.artists):
                albums = discographies.get(_key(artist.name), [])
                genre = artist.genre or STORE.discography_genre(albums)
                self._entries.append(_Entry(artist, genre, STORE.discography_rating(albums), albums))
        else:
            albums = ([a for a in STORE.albums if a.recommendation] if suggesting
                      else STORE.library_albums())
            if mode in (MODE_RECENT, MODE_RATED):
                albums = [a for a in albums if a.rating is not None]
            elif mode == MODE_UNRATED:
                albums = [a for a in albums if a.rating is None]
            date_field = "rated_at" if mode == MODE_RECENT else "created_at"
            albums = sorted(albums, key=lambda a: getattr(a, date_field) or "", reverse=True)
            self._entries = [_Entry(album, album.genre, album.rating) for album in albums]

        selected, expanded = self._selection.get(mode, ({}, False))
        self.filters.configure(self._filter_fields(), self._sort_options(), selected, expanded)
        self.filters.setVisible(bool(self._entries))
        self._render_results()
        if self.isVisible():
            self.play_drop_animation()

    def _filter_fields(self):
        genres = _choices((row.genre for row in self._entries), "Все жанры", "Без жанра")
        fields = [("genre", "Основной жанр" if self.mode == MODE_ARTISTS else "Жанр", genres)]
        if self.mode not in (MODE_UNRATED, MODE_SUGGESTIONS):
            ratings = [("all", "Все оценки")]
            if self.mode in (MODE_ALBUMS, MODE_ARTISTS):
                ratings.extend([("rated", "С оценкой"), ("unrated", "Без оценки")])
            ratings.extend(RATING_BANDS)
            fields.append(("rating", "Средняя оценка" if self.mode == MODE_ARTISTS else "Оценка", ratings))

        if self.mode == MODE_ARTISTS:
            fields.append(("count", "Число альбомов", [("all", "Все"), *reversed(ALBUM_COUNTS)]))
        else:
            albums = [row.item for row in self._entries]
            years = _choices((a.year for a in albums), "Все годы", "Без года", newest_first=True)
            artists = _choices((name for a in albums for name in a.artist_names or [""]),
                               "Все исполнители", "Без исполнителя")
            releases = _choices((release_type_label(a.release_type) for a in albums),
                                "Все типы", "Без типа")
            regions = _choices((a.region for a in albums), "Все регионы", "Без региона")
            fields.extend([("year", "Год выпуска", years), ("artist", "Исполнитель", artists),
                           ("type", "Тип релиза", releases), ("region", "Регион", regions)])
        return fields

    def _sort_options(self):
        default = "По дате оценки" if self.mode == MODE_RECENT else "По дате добавления"
        if self.mode == MODE_SUGGESTIONS:
            return [("default", "Приоритет ↑"), ("descending", "Приоритет ↓"),
                    ("date", default), ("name", "По алфавиту"), ("year", "По году выпуска")]
        options = [("default", default), ("name", "По алфавиту")]
        if self.mode != MODE_UNRATED:
            options.extend([("high", "Оценка ↓"), ("low", "Оценка ↑")])
        if self.mode == MODE_ARTISTS:
            options.append(("count", "Больше альбомов"))
        else:
            options.append(("year", "По году выпуска"))
        return options

    def _render_results(self) -> bool:
        """Обновить счётчик и проверить, изменились ли состав или порядок выдачи."""
        selected = self.filters.values()
        rows, pinned = [], []
        for row in self._entries:
            if isinstance(row.item, Album) and row.item.pinned_last:
                pinned.append(row)
            elif row.matches(selected):
                rows.append(row)
        order = selected.get("sort")
        if self.mode == MODE_SUGGESTIONS and order in (None, "default", "descending"):
            rows.sort(key=lambda row: row.item.recommendation.average, reverse=order == "descending")
        elif order == "name":
            rows.sort(key=lambda row: _key(row.item.name if self.mode == MODE_ARTISTS else row.item.title))
        elif order in ("high", "low"):
            direction = -1 if order == "high" else 1
            rows.sort(key=lambda row: (row.rating is None, direction * (row.rating or 0)))
        elif order == "count":
            rows.sort(key=lambda row: len(row.albums), reverse=True)
        elif order == "year":
            rows.sort(key=lambda row: row.item.year.strip(), reverse=True)

        rows.extend(pinned)
        self.filters.show_count(len(rows), len(self._entries))
        empty = "Пока нет предложений" if self.mode == MODE_SUGGESTIONS else "Пока пусто"
        self.lbl_empty.setText("Ничего не найдено" if self._entries else empty)
        if rows == self._rows and self.grid.count():
            return False
        self._rows = rows
        # Сразу задаём высоту всего списка. Чтение обложек с диска и создание
        # карточек за пределами экрана можно отложить до прокрутки.
        keep = {row.card for row in rows if row.card is not None}
        self.grid.setEnabled(False)
        try:
            while self.grid.count():
                widget = self.grid.takeAt(self.grid.count() - 1).widget()
                if widget is not None and widget not in keep:
                    widget.hide()
            for row in rows:
                if row.card is not None and not row.card.isHidden():
                    self.grid.addWidget(row.card)
                else:
                    self.grid.addItem(QSpacerItem(CARD_SIZE, CARD_HEIGHT))
            if not rows:
                self.grid.addWidget(self.lbl_empty)
                self.lbl_empty.show()
        finally:
            self.grid.setEnabled(True)
            self.grid.invalidate()
            self.grid_holder.updateGeometry()
        return True

    def _ensure_cards(self) -> None:
        if not self.isVisible() or not self._rows:
            return
        self.widget().layout().activate()
        self.grid.activate()
        # Один запасной ряд с каждой стороны для плавной прокрутки.
        indices = self.grid.visible_indices(self.viewport(), extra_rows=1)
        missing = [i for i in indices if self.grid.itemAt(i).widget() is None]
        if not missing:
            return
        self.grid.setEnabled(False)
        try:
            for index in missing:
                row = self._rows[index]
                if row.card is None:
                    if isinstance(row.item, Artist):
                        row.card = ArtistCard(row.item, self.grid_holder, albums=row.albums)
                        row.card.clicked.connect(self.artist_opened.emit)
                    else:
                        row.card = AlbumCard(row.item, self.grid_holder)
                        row.card.clicked.connect(self.album_opened.emit)
                self.grid.put_card(index, row.card)
        finally:
            self.grid.setEnabled(True)

    def _reveal_cards(self, *, filtered: bool = False) -> None:
        self._ensure_cards()
        if reduced_motion() or not self.isVisible():
            return
        indices = self.grid.visible_indices(self.viewport())
        cards = [self.grid.itemAt(i).widget() for i in indices]
        queue_card_entrance(self, cards, filtered=filtered)

    def _filters_changed(self) -> None:
        if self._render_results():
            self._reveal_cards(filtered=True)

    def play_drop_animation(self) -> None:
        """Заголовок и фильтры появляются вместе, видимые карточки — каскадом."""
        if not reduced_motion():
            controls = [self.btn_back, self.lbl_title, self.filters]
            if self.mode == MODE_SUGGESTIONS:
                controls.append(self.btn_suggest)
            queue_drop_in(self, controls,
                          ms=CARD_REVEAL_MS, offset=CARD_OFFSET, block_container=self.filters)
        self._reveal_cards()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.play_drop_animation()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self.mode == MODE_SUGGESTIONS:
            self._position_suggest_button()
        self._ensure_cards()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        self._ensure_cards()
