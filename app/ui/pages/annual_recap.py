"""Анимированный просмотр общих и личных итогов года."""

from math import ceil, sin, tau
from random import Random

from PySide6.QtCore import QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer, QVariantAnimation, Signal
from PySide6.QtGui import QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import (
    QAbstractButton, QFrame, QGraphicsOpacityEffect, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget,
)

from app.models import _stable_color
from app.services.annual_recap import AnnualRecap, RecapAlbum, RecapTrack
from app.theme import ACCENT, BG_MAIN, TEXT_MUTED, themed_color
from app.ui.widgets import art_cache
from app.ui.widgets.cover_view import CoverView
from app.ui.widgets.glass import line_icon
from app.ui.widgets.hoverable import HoverButton
from app.ui.widgets.motion import SmoothScrollArea, reduced_motion
from app.ui.widgets.recap_brand import LOGO_SIZE, brand_font, brand_outline, paint_brand
from app.ui.widgets.user_avatar import user_avatar_icon

CARDS = (
    ("Обложка итогов", ("",)),
    ("Год в цифрах", (
        "Именно столько было оценено альбомов за этот год",
        "Количество треков, удостоившихся оценки",
        "Всего активных участников",
    )),
    ("Что запомнилось больше всего", (
        "Этот альбом стал самым лучшим",
        "Треки, которые можно ставить на репит",
        "Эти исполнители поразили больше всего",
    )),
    ("Альбом, который объединил всех", ("Здесь все согласны лишь в одном",)),
    ("Самый спорный альбом", ("Кто-то говорит «Шедевр», кто-то с этим не согласен",)),
    ("Личное", ("У каждого всегда будут свои фавориты",)),
    ("", ("Раз уж заговорили о личном…",)),
    ("Твой год в цифрах", (
        "Столько альбомов ты оценил за этот год",
        "Столько треков получили твою оценку",
        "Столько участников оценивали альбомы вместе с тобой",
    )),
    ("Твоё любимое", (
        "Твой любимый альбом года",
        "Твои любимые треки года",
        "Твои любимые исполнители года",
    )),
    ("Открытие года", ("В этом году вы впервые увиделись здесь, но между вами уже что-то есть",)),
    ("Недооценённый альбом", ("Плохой альбом или другие участники не имеют вкуса?",)),
    ("Любимые треки", ("Весь год они были с тобой, ведь так?",)),
    ("Конец?", ("Это были все итоги нашего и твоего года. Надеюсь, что в следующем году их будет только больше.",)),
)
STEPS = tuple((card, step) for card, (_, captions) in enumerate(CARDS) for step in range(len(captions)))
FAVORITES_CARD = 5
BRIDGE_CARD = 6
PERSONAL_STATS = 7
PERSONAL_TOPS = 8
DISCOVERY_CARD = 9
UNDERRATED_CARD = 10
PERFECT_CARD = 11
FINAL_CARD = 12
CENTER = Qt.AlignmentFlag.AlignCenter

# В профиле зритель и автор оценок могут быть разными людьми.
MEMBER_CARDS = {
    PERSONAL_STATS: ("Год в цифрах", ("Оценено альбомов за год", "Оценено треков за год",
                                     "Участников с оценками на тех же альбомах")),
    PERSONAL_TOPS: ("Фавориты года", ("Любимый альбом года", "Любимые треки года", "Любимые исполнители года")),
    DISCOVERY_CARD: ("Открытие года", ("Впервые в оценках участника в этом году",)),
    UNDERRATED_CARD: ("Недооценённый альбом", ("Здесь оценка участника сильнее всего превысила среднюю оценку остальных",)),
    PERFECT_CARD: ("Любимые треки", ("Треки с высшей оценкой",)),
    FINAL_CARD: ("Конец?", ("До встречи в следующем году!",)),
}


def score_text(score: float) -> str:
    return f"{score:.1f}".replace(".", ",")


def label(text: str, role: str = "recapText", *, centered: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(role)
    widget.setWordWrap(True)
    if centered:
        widget.setAlignment(CENTER)
    return widget


class ProgressGrain(QAbstractButton):
    def __init__(self, title: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.fraction = 0.0
        self.setFixedSize(32, 24)
        self.setToolTip(title)
        self.setAccessibleName(title)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        grain = QRectF(3, 10, self.width() - 6, 4)
        color = themed_color(ACCENT)
        color.setAlphaF(0.42 if self.underMouse() or self.hasFocus() else 0.22)
        painter.setBrush(color)
        painter.drawRoundedRect(grain, 2, 2)
        painter.setClipRect(QRectF(grain.x(), grain.y(), grain.width() * self.fraction, grain.height()))
        painter.setBrush(themed_color(ACCENT))
        painter.drawRoundedRect(grain, 2, 2)


class FloatingParticipants(QWidget):
    def __init__(self, names: tuple[str, ...], avatars: dict[str, str], year: int) -> None:
        super().__init__()
        rng = Random(year)
        shuffled = list(names)
        rng.shuffle(shuffled)
        self._pills = []
        self._columns = min(3, len(names))
        self._tick = 0
        self.setMinimumHeight(ceil(len(names) / max(1, self._columns)) * 70)
        for name in shuffled:
            pill = QFrame(self)
            pill.setObjectName("recapTile")
            row = QHBoxLayout(pill)
            row.setContentsMargins(11, 6, 15, 6)
            icon = QLabel()
            icon.setPixmap(user_avatar_icon(name, avatars.get(name, ""), 30).pixmap(30))
            row.addWidget(icon)
            row.addWidget(label(name))
            pill.adjustSize()
            self._pills.append((pill, rng.uniform(-12, 12), rng.uniform(-7, 7), rng.random() * tau))
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._float)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not reduced_motion():
            self._timer.start()

    def hideEvent(self, event) -> None:
        self._timer.stop()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._float()

    def sizeHint(self) -> QSize:
        return QSize(740, self.minimumHeight())

    def _float(self) -> None:
        self._tick += 1
        for index, (pill, dx, dy, phase) in enumerate(self._pills):
            row, col = divmod(index, self._columns)
            count = min(self._columns, len(self._pills) - row * self._columns)
            x = self.width() * (col + 0.5) / count - pill.width() / 2 + dx
            y = row * 70 + 12 + dy + 5 * sin(self._tick / 25 + phase)
            pill.move(round(max(0, min(self.width() - pill.width(), x))), round(y))


class AnnualRecapOverlay(QWidget):
    close_requested = Signal()

    def __init__(self, recap: AnnualRecap, parent: QWidget) -> None:
        super().__init__(parent)
        self.recap = recap
        self.previous: AnnualRecap | None = None
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._menu_snapshot = QPixmap()
        self._backdrop = QPixmap()
        self._backdrop_key = None
        self._avatars: dict[str, str] = {}
        self.member_name = ""
        self._origin = QPointF()
        self._intro = 0.0
        self._step = self._target = 0
        self._number_from = self._number_to = recap.year
        self._number = float(recap.year)
        self._has_number = self._will_have_number = True
        self._number_alpha = 1.0
        self._transition_active = False
        self._entrance = QVariantAnimation(self, startValue=0.0, endValue=1.0)
        self._entrance.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._entrance.valueChanged.connect(self._draw_intro)
        self._entrance.finished.connect(self._show_navigation)
        self._change = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=520)
        self._change.valueChanged.connect(self._draw_transition)
        self._change.finished.connect(self._finish_transition)
        self._bridge_timer = QTimer(self, singleShot=True, interval=1350)
        self._bridge_timer.timeout.connect(lambda: self.advance(1))

        self.stage = SmoothScrollArea(self)
        self.stage.setFrameShape(QFrame.Shape.NoFrame)
        self.stage.setWidgetResizable(True)
        self.stage.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stage.setObjectName("recapScroll")
        self.stage.viewport().setObjectName("recapViewport")
        self.stage.viewport().setAutoFillBackground(False)
        self._opacity = QGraphicsOpacityEffect(self.stage, opacity=1.0)
        self.stage.setGraphicsEffect(self._opacity)
        self.heading = label("", "recapHeading", centered=True)
        self.heading.setParent(self)
        self._heading_opacity = QGraphicsOpacityEffect(self.heading, opacity=1.0)
        self.heading.setGraphicsEffect(self._heading_opacity)
        self._grains = QWidget(self)
        bar = QHBoxLayout(self._grains)
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(0)
        self.grains: dict[int, ProgressGrain] = {}
        for card, (title, _) in enumerate(CARDS):
            if card == BRIDGE_CARD:
                continue
            grain = ProgressGrain(title, self._grains)
            grain.clicked.connect(lambda checked=False, i=card: self.jump_to_card(i))
            self.grains[card] = grain
            bar.addWidget(grain)
        self.part_indicator = label("1/2", "recapMuted")
        bar.addSpacing(8)
        bar.addWidget(self.part_indicator)

        self.close_button = self._button("close", "Закрыть итоги", self.close_requested.emit)
        self.prev_button = self._button("back", "Предыдущий этап", lambda: self.advance(-1))
        self.next_button = self._button("arrow-right", "Следующий этап", lambda: self.advance(1))
        self.hide()

    def _button(self, icon: str, title: str, callback) -> HoverButton:
        button = HoverButton(parent=self, outline_radius=18)
        button.setObjectName("recapControl")
        button.setFixedSize(36, 36)
        button.setIcon(line_icon(icon, 17))
        button.setIconSize(QSize(17, 17))
        button.setToolTip(title)
        button.setAccessibleName(title)
        button.clicked.connect(callback)
        return button

    def open(self, origin: QPointF, avatars: dict[str, str], *, member_name: str = "") -> None:
        self.member_name = member_name
        for card, (title, _) in MEMBER_CARDS.items():
            caption = title if member_name else CARDS[card][0]
            self.grains[card].setToolTip(caption)
            self.grains[card].setAccessibleName(caption)
        self._origin = origin
        self._avatars = avatars
        self._step = self._target = 0
        self._intro = 0.0
        self._number = float(self.recap.year)
        self._number_alpha = 1.0
        self._transition_active = False
        self._opacity.setEnabled(False)
        self._heading_opacity.setEnabled(False)
        self.stage.hide()
        self.heading.hide()
        self._grains.hide()
        self.prev_button.hide()
        self.next_button.hide()
        self.close_button.hide()
        parent = self.parentWidget()
        self.setGeometry(parent.rect())
        motion = not reduced_motion()
        self._entrance.setDuration(300 if member_name else 690)
        if motion:
            # Снимок меню позволяет перекрыть его непрозрачным виджетом и
            # смешивать два готовых слоя вместо перерисовки карточек под ним.
            self._menu_snapshot = parent.grab()
        self._logo = brand_outline(brand_font(self.font(), LOGO_SIZE))
        self._cache_backdrop()
        self.show()
        self.raise_()
        self.setFocus()
        if member_name:
            self._step = self._target = STEPS.index((PERSONAL_STATS, 0))
            self._number = float(self._number_for(self._step) or 0)
            self._render_stage()
            if motion:
                self._opacity.setEnabled(True)
                self._heading_opacity.setEnabled(True)
                self._draw_intro(0.0)
        if not motion:
            self._draw_intro(1.0)
            self._show_navigation()
        else:
            self._entrance.start()

    def hideEvent(self, event) -> None:
        self._entrance.stop()
        self._change.stop()
        self._bridge_timer.stop()
        self._menu_snapshot = QPixmap()
        self._backdrop = QPixmap()
        self._backdrop_key = None
        if self.stage.isVisibleTo(self):
            self.stage.hide()
        super().hideEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_controls()
        self._position_stage()

    def _position_controls(self) -> None:
        self._grains.adjustSize()
        self._grains.move((self.width() - self._grains.width()) // 2, 23)
        self.heading.setGeometry(67, self._grains.geometry().bottom() + 6, max(0, self.width() - 134), 50)
        self.close_button.move(self.width() - 52, 18)
        self.prev_button.move(14, (self.height() - 36) // 2)
        self.next_button.move(self.width() - 50, (self.height() - 36) // 2)

    def _position_stage(self) -> None:
        width = min(1040, self.width() - 134)
        left = (self.width() - width) // 2
        card, stage = STEPS[self._step]
        if card in (1, PERSONAL_STATS) and stage < 2 and self._number_for(self._step) is not None:
            self.stage.setGeometry(left, round(self.height() * 0.23), width, 110)
        else:
            self.stage.setGeometry(left, 112, width, max(0, self.height() - 144))

    def _draw_intro(self, value: float) -> None:
        self._intro = value
        if self.member_name:
            self._opacity.setOpacity(value)
            self._heading_opacity.setOpacity(value)
        self.update()

    def _show_navigation(self) -> None:
        self._opacity.setEnabled(False)
        self._heading_opacity.setEnabled(False)
        self._menu_snapshot = QPixmap()
        self._update_progress()
        self._grains.show()
        self.prev_button.show()
        self.next_button.show()
        self.close_button.show()

    def _update_progress(self) -> None:
        card, stage = STEPS[self._target]
        personal = card > BRIDGE_CARD
        self._grains.setVisible(card != BRIDGE_CARD)
        part = "2/2" if personal else "1/2"
        if personal and self.member_name:
            name = self.part_indicator.fontMetrics().elidedText(self.member_name, Qt.TextElideMode.ElideRight, 180)
            part = f"{name} · {self.recap.year} · {part}"
        self.part_indicator.setWordWrap(False)
        self.part_indicator.setText(part)
        for index, button in self.grains.items():
            button.setVisible(personal == (index > BRIDGE_CARD))
            button.fraction = 1.0 if index < card else (stage + 1) / len(CARDS[index][1]) if index == card else 0.0
            button.update()
        self.prev_button.setEnabled(self._target > 0)
        self.next_button.setEnabled(self._target < len(STEPS) - 1)
        self._position_controls()

    def jump_to_card(self, index: int) -> None:
        self._go(STEPS.index((index, 0)))

    def advance(self, delta: int) -> None:
        target = self._target + delta
        if delta < 0 and target >= 0 and STEPS[target][0] == BRIDGE_CARD:
            target -= 1
        self._go(target)

    def _count(self, card: int, step: int, recap: AnnualRecap | None) -> int | None:
        if recap is None:
            return None
        if card == 1:
            return (recap.album_count, recap.track_count, len(recap.participants))[step]
        if card == PERSONAL_STATS and recap.personal is not None:
            personal = recap.personal
            return (personal.album_count, personal.track_count, len(personal.companions))[step]
        return None

    def _number_for(self, index: int) -> int | None:
        if index == 0:
            return self.recap.year
        card, step = STEPS[index]
        return self._count(card, step, self.recap) if step < 2 else None

    def _comparison(self, card: int, step: int) -> str:
        if self.recap.year == 2025:
            return ""
        current, previous = self._count(card, step, self.recap), self._count(card, step, self.previous)
        if current is None or previous is None:
            return ""
        diff = current - previous
        if not diff:
            return "Столько же, сколько в прошлом году"
        word = "больше" if diff > 0 else "меньше"
        return f"На {abs(diff)} {word}, чем в прошлом году"

    def _go(self, index: int) -> None:
        if self._intro < 1.0 or not 0 <= index < len(STEPS) or index == self._target:
            return
        self._bridge_timer.stop()
        self._change.stop()
        self._target = index
        self._update_progress()
        next_number = self._number_for(index)
        self._has_number = self._number_alpha
        self._will_have_number = next_number is not None
        self._number_from = self._number if self._has_number else 0
        self._number_to = self._number_from if next_number is None else next_number
        self._heading_opacity.setEnabled(not reduced_motion() and STEPS[self._step][0] != STEPS[index][0])
        if reduced_motion():
            self._draw_transition(1.0)
            self._finish_transition()
        else:
            self._transition_active = True
            self._opacity.setEnabled(True)
            self._change.start()

    def _draw_transition(self, value: float) -> None:
        if value >= 0.36 and self._step != self._target:
            self._step = self._target
            self._render_stage()
        opacity = 1.0 - value / 0.36 if value < 0.36 else (value - 0.36) / 0.64
        self._opacity.setOpacity(opacity)
        self._heading_opacity.setOpacity(opacity)
        eased = QEasingCurve(QEasingCurve.Type.InOutCubic).valueForProgress(value)
        self._number = self._number_from + (self._number_to - self._number_from) * eased
        self._number_alpha = (1 - value) * self._has_number + value * self._will_have_number
        self.update()

    def _finish_transition(self) -> None:
        self._transition_active = False
        self._opacity.setOpacity(1.0)
        self._opacity.setEnabled(False)
        self._heading_opacity.setOpacity(1.0)
        self._heading_opacity.setEnabled(False)
        if STEPS[self._step][0] == BRIDGE_CARD:
            self._bridge_timer.start()
        self.update()

    def _cache_backdrop(self) -> None:
        base, accent = themed_color(BG_MAIN), themed_color(ACCENT)
        ratio = self.devicePixelRatioF()
        key = (self.size(), ratio, base.rgba(), accent.rgba())
        if key == self._backdrop_key:
            return

        self._backdrop_key = key
        self._backdrop = QPixmap(self.size() * ratio)
        self._backdrop.setDevicePixelRatio(ratio)
        self._backdrop.fill(base)
        painter = QPainter(self._backdrop)
        w, h = self.width(), self.height()
        glow = QRadialGradient(QPointF(w * 0.52, h * 0.45), max(w, h) * 0.68)
        accent.setAlpha(21)
        glow.setColorAt(0, accent)
        accent.setAlpha(0)
        glow.setColorAt(1, accent)
        painter.fillRect(self.rect(), glow)
        painter.end()

    def paintEvent(self, event) -> None:
        self._cache_backdrop()
        painter = QPainter(self)
        w, h = self.width(), self.height()
        if not self._menu_snapshot.isNull() and self._intro < 1:
            painter.drawPixmap(self.rect(), self._menu_snapshot)
            painter.setOpacity(self._intro)
        painter.drawPixmap(0, 0, self._backdrop)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._number_alpha > 0 and self._intro > 0.5:
            painter.setOpacity(self._number_alpha * min(1.0, (self._intro - 0.5) * 2))
            painter.setPen(themed_color(ACCENT))
            size = round(min(138, w * 0.16, h * 0.22))
            painter.setFont(brand_font(self.font(), size))
            painter.drawText(QRectF(0, h * 0.56 - size * 0.2, w, size * 1.6), CENTER, str(round(self._number)))
            card, step = STEPS[self._step]
            comparison = self._comparison(card, step)
            if comparison and step < 2:
                painter.setOpacity(self._opacity.opacity())
                painter.setPen(themed_color(TEXT_MUTED))
                painter.setFont(brand_font(self.font(), 14))
                painter.drawText(QRectF(0, h * 0.56 + size * 1.14, w, 26), CENTER, comparison)
        if self._step == 0:
            t = self._intro
            center = self._origin * (1.0 - t) + QPointF(w / 2, h * 0.45) * t
            scale = 1.0 + (min(105, w * 0.105) / LOGO_SIZE - 1.0) * t
            opacity = self._opacity.opacity() if self._transition_active else 1.0
            painter.setOpacity(opacity)
            paint_brand(painter, center, self._logo, 0.32, scale)

    def _render_stage(self) -> None:
        self.stage.hide()
        previous = self.stage.takeWidget()
        if previous is not None:
            previous.deleteLater()
        self._position_stage()
        if not self._step:
            self.heading.hide()
            return
        card, step = STEPS[self._step]
        heading, captions = MEMBER_CARDS.get(card, CARDS[card]) if self.member_name else CARDS[card]
        self.heading.setText(heading)
        self.heading.setVisible(bool(heading))
        panel = QWidget()
        panel.setObjectName("recapStage")
        column = QVBoxLayout(panel)
        column.setContentsMargins(10, 4, 10, 8)
        column.setSpacing(12)
        column.addStretch(1)
        column.addWidget(label(captions[step], "recapHeading" if card == BRIDGE_CARD else "recapSubtitle", centered=True))
        if card == 1 and step == 2:
            self._participant_stats(column, card, self.recap.participants)
        elif card == 2 and step == 1:
            self._track_rows(column, self.recap.top_tracks, show_votes=True)
        elif card == 2 and step == 2:
            self._artist_rows(column, self.recap.top_artists)
        elif card in (2, 3, 4):
            album = {2: self.recap.best_album, 3: self.recap.agreement, 4: self.recap.debate}[card]
            column.addWidget(self._album_panel(album, show_spread=card != 2), 0, CENTER)
        elif card == FAVORITES_CARD:
            grid = QGridLayout()
            grid.setSpacing(12)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)
            for index, (name, score, album) in enumerate(self.recap.favorites):
                tile = self._ranking_row(album.title, ", ".join(album.artists), score, album=album, participant=name)
                row, col = divmod(index, 2)
                grid.addWidget(tile, row, col)
            column.addLayout(grid)
        elif PERSONAL_STATS <= card < FINAL_CARD:
            self._render_personal(column, card, step)
        column.addStretch(1)
        self.stage.setWidget(panel)
        self.stage.verticalScrollBar().setValue(0)
        self.stage.show()

    def _participant_stats(self, column: QVBoxLayout, card: int, names: tuple[str, ...]) -> None:
        column.addWidget(label(str(len(names)), "recapLargeScore", centered=True))
        comparison = self._comparison(card, 2)
        if comparison:
            column.addWidget(label(comparison, "recapMuted", centered=True))
        if names:
            participants = FloatingParticipants(names, self._avatars, self.recap.year)
            participants.setMaximumWidth(740)
            column.addWidget(participants, 0, Qt.AlignmentFlag.AlignHCenter)

    def _track_rows(self, column: QVBoxLayout, tracks: tuple[RecapTrack, ...], *, show_votes: bool = False) -> None:
        if not tracks:
            column.addWidget(label("Пока нет подходящих треков", "recapMuted", centered=True))
        for track in tracks:
            tile = self._ranking_row(track.title, "", track.score, track.votes if show_votes else ())
            tile.setToolTip(track.album)
            column.addWidget(tile)

    def _artist_rows(self, column: QVBoxLayout, artists: tuple[tuple[str, float], ...]) -> None:
        if not artists:
            column.addWidget(label("Пока нет подходящих исполнителей", "recapMuted", centered=True))
        for name, score in artists:
            column.addWidget(self._ranking_row(name, "", score))

    def _render_personal(self, column: QVBoxLayout, card: int, step: int) -> None:
        personal = self.recap.personal
        if personal is None:
            column.addWidget(label("Войди в профиль, чтобы увидеть свои итоги", "recapMuted", centered=True))
        elif card == PERSONAL_STATS and step == 2:
            self._participant_stats(column, card, personal.companions)
        elif card == PERSONAL_TOPS:
            if step == 0:
                pick = personal.best_album
                column.addWidget(self._album_panel(pick[0] if pick else None, show_spread=False,
                                                   personal_score=pick[1] if pick else None), 0, CENTER)
            elif step == 1:
                self._track_rows(column, personal.top_tracks)
            else:
                self._artist_rows(column, personal.top_artists)
        elif card == DISCOVERY_CARD:
            if personal.discovery:
                self._artist_rows(column, (personal.discovery,))
            else:
                column.addWidget(label("По доступным оценкам открытия года нет", "recapMuted", centered=True))
        elif card == UNDERRATED_CARD:
            pick = personal.underrated
            if pick:
                column.addWidget(self._album_panel(pick[0], show_spread=False, personal_score=pick[1],
                                                   other_votes=pick[2]), 0, CENTER)
            else:
                column.addWidget(label("Подходящего альбома за этот год нет", "recapMuted", centered=True))
        elif card == PERFECT_CARD:
            column.addWidget(label(f"Треков с оценкой 11  ·  {personal.perfect_count}", "recapScore", centered=True))
            self._track_rows(column, personal.perfect_tracks)

    @staticmethod
    def _cover(album: RecapAlbum, size: int) -> CoverView:
        cover = CoverView(letter=album.title[:1].upper(), color=_stable_color(album.title), radius=12)
        cover.setFixedSize(size, size)
        photo = art_cache.load_pixmap(album.cover)
        if photo is None and album.cover_data:
            photo = QPixmap()
            if not photo.loadFromData(album.cover_data):
                photo = None
        if photo is not None:
            cover.set_photo(photo)
        return cover

    @staticmethod
    def _votes(votes: tuple[tuple[str, float], ...]) -> QLabel:
        return label("   ·   ".join(f"{name} {score_text(score)}" for name, score in votes), "recapMuted")

    def _ranking_row(self, title: str, subtitle: str, score: float,
                     votes: tuple[tuple[str, float], ...] = (),
                     album: RecapAlbum | None = None, participant: str = "") -> QWidget:
        tile = QFrame()
        tile.setObjectName("recapTile")
        row = QHBoxLayout(tile)
        row.setContentsMargins(13, 6, 14, 6)
        row.setSpacing(12)
        if album is not None:
            row.addWidget(self._cover(album, 46))
        details = QVBoxLayout()
        details.setSpacing(2)
        if participant:
            details.addWidget(label(participant, "recapMuted"))
        details.addWidget(label(title, "recapTitle"))
        if subtitle:
            details.addWidget(label(subtitle, "recapMuted"))
        if votes:
            details.addWidget(self._votes(votes))
        row.addLayout(details, 1)
        row.addWidget(label(score_text(score), "recapScore"))
        return tile

    def _album_panel(self, album: RecapAlbum | None, *, show_spread: bool, personal_score: float | None = None,
                     other_votes: tuple[tuple[str, float], ...] = ()) -> QWidget:
        if album is None:
            return label("Недостаточно оценок для этой номинации", "recapMuted", centered=True)
        tile = QFrame()
        tile.setObjectName("recapTile")
        tile.setMaximumWidth(760)
        row = QHBoxLayout(tile)
        row.setContentsMargins(18, 18, 18, 18)
        row.setSpacing(22)
        row.addWidget(self._cover(album, 174), 0, Qt.AlignmentFlag.AlignVCenter)
        details = QVBoxLayout()
        details.setSpacing(7)
        details.addWidget(label(album.title, "recapAlbum"))
        details.addWidget(label(", ".join(album.artists), "recapSubtitle"))
        if personal_score is None:
            details.addWidget(label(score_text(album.score), "recapLargeScore"))
            details.addWidget(self._votes(album.votes))
        else:
            caption = "Оценка участника" if self.member_name else "Твоя оценка"
            details.addWidget(label(f"{caption}  {score_text(personal_score)}", "recapScore"))
            if other_votes:
                details.addWidget(label(f"Общая оценка  {score_text(album.score)}", "recapSubtitle"))
                details.addWidget(self._votes(other_votes))
        if show_spread:
            details.addWidget(label(f"Максимальный разрыв  {score_text(album.spread)}", "recapText"))
        row.addLayout(details, 1)
        return tile
