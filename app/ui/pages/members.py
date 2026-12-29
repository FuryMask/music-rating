"""Участники общей библиотеки и их публичные музыкальные профили."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar,
    QSizePolicy, QVBoxLayout, QWidget,
)

from app.models import AlbumRatings
from app.services.member_profiles import MemberProfile
from app.store import STORE
from app.ui.pages.album_detail import BackButton
from app.ui.widgets.album_card import AlbumCard, GRID_MARGIN_X, GRID_MARGIN_Y
from app.ui.widgets.drop_animation import queue_drop_in
from app.ui.widgets.flow_layout import FlowLayout
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import SmoothScrollArea
from app.ui.widgets.user_avatar import UserAvatar


def _label(text: str, style: str = "detailMeta") -> QLabel:
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    label.setObjectName(style)
    label.setWordWrap(True)
    return label


class _NameLabel(QLabel):
    """Длинные имена и названия не растягивают страницу по горизонтали."""

    def __init__(self, value: str = "", style: str = "memberName") -> None:
        super().__init__()
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setObjectName(style)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_value(value)

    def set_value(self, value: str) -> None:
        self.setAccessibleName(value)
        self._full_text = value
        self._fit()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        shown = self.fontMetrics().elidedText(self._full_text, Qt.TextElideMode.ElideRight, self.width())
        self.setText(shown)
        self.setToolTip(self._full_text if shown != self._full_text else "")


class _Portrait(UserAvatar):
    SIZE = 144


class _TileAvatar(UserAvatar):
    SIZE = 96


class _NetworkPage(SmoothScrollArea):
    back_clicked = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("networkPage")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        container = QWidget()
        self.setWidget(container)
        self.root = QVBoxLayout(container)
        self.root.setContentsMargins(32, 24, 32, 24)
        self.root.setSpacing(18)
        self.btn_back = BackButton(container)
        self.btn_back.clicked.connect(self.back_clicked.emit)
        self.root.addWidget(self.btn_back, 0, Qt.AlignmentFlag.AlignLeft)
        self.root.addStretch(1)
        self._body: QWidget | None = None

    def _replace_body(self) -> QVBoxLayout:
        if self._body is not None:
            self.root.removeWidget(self._body)
            self._body.hide()
            self._body.deleteLater()
        self._body = QWidget(self.widget())
        layout = QVBoxLayout(self._body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        self.root.insertWidget(self.root.count() - 1, self._body)
        self.verticalScrollBar().setValue(0)
        return layout


class MembersPage(_NetworkPage):
    member_opened = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.title = _label("Участники", "sectionTitle")
        self.root.insertWidget(1, self.title)
        self.tiles: dict[str, HoverButton] = {}

    def set_members(self, members: dict[str, MemberProfile]) -> None:
        layout = self._replace_body()
        self.tiles.clear()
        if not members:
            layout.addWidget(_label("Список участников пока недоступен. Попробуйте сверить базу с облаком."))
            return
        grid = FlowLayout(spacing=16)
        grid.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(grid)
        for uid, member in members.items():
            tile = HoverButton(outline_radius=16)
            tile.setObjectName("memberTile")
            tile.setFixedSize(160, 186)
            tile.setAccessibleName(member.name)
            tile.setToolTip(member.name)
            tile.clicked.connect(lambda checked=False, key=uid: self.member_opened.emit(key))
            column = QVBoxLayout(tile)
            column.setContentsMargins(9, 15, 9, 14)
            column.setSpacing(4)
            avatar = _TileAvatar()
            avatar.set_user(member.name, member.avatar)
            name = _label(member.name, "memberName")
            name.ensurePolished()
            name.setText(name.fontMetrics().elidedText(member.name, Qt.TextElideMode.ElideRight, 134))
            name.setWordWrap(False)
            count = _label(f"Оценок треков · {len(member.scores)}", "memberCaption")
            for child in (avatar, name, count):
                child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                column.addWidget(child, 0, Qt.AlignmentFlag.AlignCenter)
            grid.addWidget(tile)
            self.tiles[uid] = tile
        queue_drop_in(self, [self.btn_back, self.title, *self.tiles.values()], block_container=self)


class MemberPage(_NetworkPage):
    album_opened = Signal(object)
    recap_requested = Signal(int)
    ALBUMS, STATS, COMPATIBILITY = range(3)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.members: dict[str, MemberProfile] = {}
        self.user_id = ""
        self.years: tuple[int, ...] = ()
        self.header = QWidget()
        row = QHBoxLayout(self.header)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(24)
        self.avatar = _Portrait()
        row.addWidget(self.avatar)
        info = QVBoxLayout()
        info.setSpacing(6)
        self.name = _NameLabel(style="detailTitle")
        self.counts = _label("", "detailArtists")
        self.mean = _label("")
        info.addStretch()
        for label in (self.name, self.counts, self.mean):
            info.addWidget(label)
        info.addStretch()
        row.addLayout(info, 1)
        self.root.insertWidget(1, self.header)
        self.tabs = QButtonGroup(self)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for index, title in enumerate(("Альбомы", "Статистика", "Совместимость")):
            button = HoverButton(title)
            button.setObjectName("profileTab")
            button.setCheckable(True)
            self.tabs.addButton(button, index)
            buttons.addWidget(button)
        buttons.addStretch(1)
        self.tabs.idClicked.connect(self._select_tab)
        self._current_tab = -1
        self.root.insertLayout(2, buttons)

    def set_member(self, members: dict[str, MemberProfile], user_id: str,
                   years: tuple[int, ...], tab: int = ALBUMS) -> None:
        self.members, self.user_id, self.years = members, user_id, years
        member = members[user_id]
        self.avatar.set_user(member.name, member.avatar)
        self.name.set_value(member.name)
        self.counts.setText(f"Оценок треков · {len(member.scores)}     Альбомов · {len(member.albums)}")
        self.mean.setVisible(bool(member.scores))
        if member.scores:
            value = min(AlbumRatings.AVERAGE_CAP, sum(member.scores.values()) / len(member.scores))
            self.mean.setText(f"Средняя оценка · {value:.1f}")
        self.tabs.button(tab).setChecked(True)
        self._select_tab(tab, entering=True)

    def _select_tab(self, index: int, entering: bool = False) -> None:
        if not entering and index == self._current_tab:
            return
        self._current_tab = index
        layout = self._replace_body()
        member = self.members[self.user_id]
        if index == self.ALBUMS:
            widgets = self._albums(layout, member)
        elif index == self.STATS:
            widgets = self._stats(layout, member)
        else:
            widgets = self._compatibility(layout, member)
        if entering:
            widgets = [self.btn_back, self.header, *self.tabs.buttons(), *widgets]
        queue_drop_in(self, widgets, block_container=self)

    def _albums(self, layout: QVBoxLayout, member: MemberProfile) -> list[QWidget]:
        if not member.albums:
            layout.addWidget(_label("У участника пока нет оценённых альбомов."))
            return []
        title = _label("Оценённые альбомы", "sectionTitle")
        layout.addWidget(title)
        grid = FlowLayout(spacing=16)
        grid.setContentsMargins(GRID_MARGIN_X, GRID_MARGIN_Y, GRID_MARGIN_X, GRID_MARGIN_Y)
        layout.addLayout(grid)
        widgets = [title]
        for album, average in member.albums:
            card = AlbumCard(album, personal_rating=average)
            card.setToolTip(f"{album.artists_text} · Оценка участника {average:.1f}")
            card.clicked.connect(self.album_opened.emit)
            grid.addWidget(card)
            widgets.append(card)
        return widgets

    def _stats(self, layout: QVBoxLayout, member: MemberProfile) -> list[QWidget]:
        title = _label("Итоги года", "sectionTitle")
        layout.addWidget(title)
        widgets = [title]
        if self.years:
            years = FlowLayout(spacing=8)
            years.setContentsMargins(0, 0, 0, 0)
            layout.addLayout(years)
            for year in self.years:
                button = HoverButton(str(year))
                button.setObjectName("profileTab")
                button.setAccessibleName(f"Итоги {year} года · {member.name}")
                button.clicked.connect(lambda checked=False, y=year: self.recap_requested.emit(y))
                years.addWidget(button)
                widgets.append(button)
        else:
            layout.addWidget(_label("Опубликованных итогов с оценками участника пока нет."))
        if not member.albums:
            layout.addWidget(_label("Для статистики нужны оценки в медиатеке."))
            return widgets
        stats = STORE.user_stats(member.user_id, member.legacy_name)
        panel = QFrame()
        panel.setObjectName("memberPanel")
        grid = QGridLayout(panel)
        grid.setContentsMargins(20, 16, 20, 16)
        grid.setVerticalSpacing(14)
        grid.setHorizontalSpacing(18)
        grid.setColumnMinimumWidth(0, 195)
        grid.setColumnStretch(1, 1)
        for title, pair in (
            ("Любимый альбом", stats.favorite_album),
            ("Любимый исполнитель", stats.favorite_artist),
            ("Самая низкая оценка альбома", stats.least_favorite_album),
            ("Самая низкая оценка исполнителя", stats.least_favorite_artist),
            ("Самая частая оценка", (f"{stats.favorite_rating_count} из {stats.track_count}", stats.favorite_rating)
             if stats.favorite_rating is not None else None),
        ):
            if pair is None:
                continue
            row = grid.rowCount()
            name, score = pair
            grid.addWidget(_label(title), row, 0)
            grid.addWidget(_NameLabel(name), row, 1)
            grid.addWidget(_label(f"{score:.1f}", "memberValue"), row, 2)
        layout.addWidget(panel)
        widgets.append(panel)
        return widgets

    def _compatibility(self, layout: QVBoxLayout, member: MemberProfile) -> list[QWidget]:
        others = [other for other in self.members.values() if other.user_id != member.user_id]
        if not others:
            layout.addWidget(_label("Для сравнения нужен ещё один участник."))
            return []
        hint = _label("Учитываются только треки, которые оценили оба участника. "
                      "Чем ближе оценки, тем выше совместимость.")
        layout.addWidget(hint)
        widgets = [hint]
        rows = [(other, *member.compatibility(other)) for other in others]
        rows.sort(key=lambda item: (item[1] is None, -(item[1] or 0), -item[2]))
        for other, percent, count in rows:
            panel = QFrame()
            panel.setObjectName("memberPanel")
            row = QHBoxLayout(panel)
            row.setContentsMargins(16, 12, 16, 12)
            row.setSpacing(14)
            avatar = UserAvatar()
            avatar.set_user(other.name, other.avatar)
            row.addWidget(avatar)
            info = QVBoxLayout()
            info.setSpacing(5)
            info.addWidget(_NameLabel(other.name))
            info.addWidget(_label(f"Общих треков · {count}" if count else "Нет общих оценённых треков"))
            if percent is not None:
                bar = QProgressBar()
                bar.setObjectName("compatibilityBar")
                bar.setAccessibleName(f"Совместимость с участником {other.name}")
                bar.setTextVisible(False)
                bar.setFixedHeight(5)
                bar.setValue(percent)
                info.addWidget(bar)
            row.addLayout(info, 1)
            row.addWidget(_label(f"{percent}%" if percent is not None else "—", "memberValue"))
            layout.addWidget(panel)
            widgets.append(panel)
        return widgets
