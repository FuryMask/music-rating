"""Хранилище данных приложения — SQL (SQLite).

База — SQLite-файл Music Rating/library.db в папке «Документы».
    artists       — исполнители (имя — ключ, порядок хранения = position)
    albums        — альбомы (id, оценка, даты, source_id ссылки Deezer)
    album_artists — исполнители альбома (список artist_names по порядку)
    album_tracks  — треки альбома (по порядку)
    track_artists — исполнители каждого трека (по порядку)
    album_raters  — участники конкретного альбома (столбцы оценок)
    track_ratings — оценки треков участниками [трек][участник]

Порядок строк хранится в колонке position: «новые — раньше» в списках
и дискографиях строится по порядку вставки, как раньше. Каждое
изменение сразу пишется в базу (одна транзакция на изменение).

ОБЛОЖКИ И ФОТО: при добавлении копируются в covers/ рядом с базой.
Относительные пути хранятся в формате «data/covers/<имя>» для
совместимости с архивами прежних версий. Прежний JSON (library.json) при
первом запуске с SQL-версией автоматически переносится в базу
(см. _migrate_legacy_json) — библиотека пользователя не теряется.

Интерфейс для интерфейса приложения: find_*/add_*/names (исполнители),
add_album/rate_album (альбомы), find_album_by_source (альбом, созданный
по ссылке Deezer), artist_average_rating (средняя оценка исполнителя),
artist_albums/artist_main_genre (дискография и основной жанр для его
страницы).

Исполнители НЕЗАВИСИМЫ от альбомов: delete_album убирает только
альбом — исполнители (и авторы, и фиты) остаются в базе.

Новая библиотека изначально пуста.
"""

import json
import os
import random
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
import zlib
from collections import defaultdict
from contextlib import ExitStack, closing
from copy import copy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from app.models import (
    Album,
    AlbumDraft,
    AlbumRatings,
    Recommendation,
    Artist,
    ArtistDraft,
    TrackDraft,
    UserStats,
    release_type_label,
)

from app.services.rater_identity import merge_rater_columns


def _data_directory() -> Path:
    override = os.environ.get("MUSICRATING_DATA_DIR")
    if override:
        return Path(override).expanduser().resolve()
    documents = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    return (Path(documents) if documents else Path.home() / "Documents") / "Music Rating"


DATA_DIR = _data_directory()
COVERS_DIR = DATA_DIR / "covers"
DB_FILE = DATA_DIR / "library.db"       # база SQL
LIBRARY_FILE = DATA_DIR / "library.json"  # прежний формат (для переноса)
RATING_REMOVALS = "rating-removals"

# Имя базы внутри экспортного ZIP-архива (см. export_library)
EXPORT_DB_ENTRY = "library.db"
EXPORT_COVERS_PREFIX = "covers/"
# Обязательные таблицы базы Music Rating (проверка при импорте)
REQUIRED_TABLES = {"meta", "artists", "albums", "album_tracks"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artists (
    position    INTEGER NOT NULL,
    name        TEXT PRIMARY KEY,
    genre       TEXT NOT NULL DEFAULT '',
    photo_path  TEXT,
    avatar_path TEXT
);

CREATE TABLE IF NOT EXISTS albums (
    position   INTEGER NOT NULL,
    id         TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    year       TEXT NOT NULL DEFAULT '',
    genre      TEXT NOT NULL DEFAULT '',
    region     TEXT NOT NULL DEFAULT 'RU',
    cover_path TEXT,
    rating     REAL,
    rated_at   TEXT,
    created_at TEXT NOT NULL DEFAULT '',
    source_id  TEXT NOT NULL DEFAULT '',
    cloud_id   TEXT NOT NULL DEFAULT '',
    release_type TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS album_artists (
    album_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    name     TEXT NOT NULL,
    PRIMARY KEY (album_id, position)
);

CREATE TABLE IF NOT EXISTS album_tracks (
    album_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    title    TEXT NOT NULL,
    PRIMARY KEY (album_id, position)
);

CREATE TABLE IF NOT EXISTS track_artists (
    album_id       TEXT NOT NULL,
    track_position INTEGER NOT NULL,
    position       INTEGER NOT NULL,
    name           TEXT NOT NULL,
    PRIMARY KEY (album_id, track_position, position)
);

CREATE TABLE IF NOT EXISTS album_raters (
    album_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    name     TEXT NOT NULL,
    cloud_user_id TEXT,
    PRIMARY KEY (album_id, position)
);

CREATE TABLE IF NOT EXISTS track_ratings (
    album_id       TEXT NOT NULL,
    track_position INTEGER NOT NULL,
    rater_position INTEGER NOT NULL,
    value          REAL,
    PRIMARY KEY (album_id, track_position, rater_position)
);
"""


class MusicStore:
    """База исполнителей и альбомов (SQL) с сохранением на диск."""

    def __init__(self) -> None:
        self.artists: list[Artist] = []
        self.albums: list[Album] = []
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(DB_FILE)
        self._ensure_schema()
        # Прежний library.json переносится в SQL-базу один раз
        self._migrate_legacy_json()
        self._load()
        if self._meta_get("seeded") is None:
            self._meta_set("seeded", "1")

    def _ensure_schema(self) -> None:
        """Дополнить старую базу и удалить локальные учётные записи."""
        self._conn.executescript(SCHEMA)
        cols = {
            row[1] for row in self._conn.execute(
                "PRAGMA table_info(artists)"
            )
        }
        if "avatar_path" not in cols:
            self._conn.execute(
                "ALTER TABLE artists ADD COLUMN avatar_path TEXT"
            )
            self._conn.commit()
        for table, column, definition in (
            ("albums", "cloud_id", "TEXT NOT NULL DEFAULT ''"),
            ("albums", "release_type", "TEXT NOT NULL DEFAULT ''"),
            ("albums", "excluded_tracks", "TEXT NOT NULL DEFAULT '[]'"),
            ("albums", "recommendation", "TEXT"),
            ("album_raters", "cloud_user_id", "TEXT"),
        ):
            if column not in {row[1] for row in self._conn.execute(f"PRAGMA table_info({table})")}:
                self._conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        self._conn.commit()
        if self._conn.execute("SELECT 1 FROM albums WHERE release_type = '' AND source_id <> '' LIMIT 1").fetchone():
            from app.services.annual_recap import known_release_types

            types = known_release_types(DATA_DIR / "recaps")
            if types:
                with self._conn:
                    self._conn.executemany(
                        "UPDATE albums SET release_type = ? WHERE source_id = ? AND release_type = ''",
                        ((kind, source_id) for source_id, kind in types.items()),
                    )
        # Keep only the old settings key for migrating an encrypted cloud session.
        if self._conn.execute("SELECT 1 FROM sqlite_master WHERE name IN ('users', 'raters')").fetchone():
            secure_delete = self._conn.execute("PRAGMA secure_delete").fetchone()[0]
            self._conn.execute("PRAGMA secure_delete = ON")
            try:
                with self._conn:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO meta (key, value) "
                        "SELECT 'legacy_cloud_profile', value FROM meta WHERE key = 'current_user_id'"
                    )
                    self._conn.execute("DELETE FROM meta WHERE key = 'current_user_id'")
                    self._conn.execute("DROP TABLE IF EXISTS users")
                    self._conn.execute("DROP TABLE IF EXISTS raters")
            finally:
                self._conn.execute(f"PRAGMA secure_delete = {secure_delete}")

    # --- Мета (служебные флаги инициализации) -----------------------------
    def _meta_get(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return row[0] if row is not None else None

    def _meta_set(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO meta (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self._conn.commit()

    def legacy_cloud_profile(self) -> str:
        return self._meta_get("legacy_cloud_profile") or "guest"

    def cloud_state(self, key: str) -> str | None:
        return self._meta_get(f"cloud_sync:{key}")

    def rating_removals(self) -> dict[str, list[list[str | None]]]:
        try:
            state = json.loads(self.cloud_state(RATING_REMOVALS) or "{}")
        except ValueError:
            return {}
        if not isinstance(state, dict):
            return {}
        return {key: [entry for entry in entries if isinstance(entry, list) and len(entry) == 2
                      and isinstance(entry[0], str) and (entry[1] is None or isinstance(entry[1], str))]
                for key, entries in state.items() if isinstance(entries, list)}

    def record_cloud_upload(self, key: str, value: str, album_ids: dict[str, str],
                            *, removals: dict | None = None) -> None:
        with self._conn:
            self._conn.executemany("UPDATE albums SET cloud_id = ? WHERE id = ?",
                                   [(cloud_id, album_id) for album_id, cloud_id in album_ids.items()])
            state = {key: value}
            if removals is not None:
                state[RATING_REMOVALS] = json.dumps(removals, ensure_ascii=False)
            self._conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?) "
                                   "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                   [(f"cloud_sync:{name}", data) for name, data in state.items()])
        for album in self.albums:
            if album.id in album_ids:
                album.cloud_id = album_ids[album.id]

    def apply_cloud_library(self, albums: list[Album], artists: list[Artist], state: dict[str, str]) -> None:
        previous = self.albums, self.artists
        self.albums, self.artists = albums, artists
        try:
            self._save(state)
        except sqlite3.Error:
            self.albums, self.artists = previous
            raise

    def update_rater_names(self, members: dict[str, str]) -> set[str]:
        if not members:
            return set()
        changes = []
        for album in self.albums:
            if album.ratings is None:
                continue
            merged = merge_rater_columns(album.ratings, members)
            if (merged.rater_names != album.ratings.rater_names or merged.values != album.ratings.values
                    or any(merged.rater_id(i) != album.ratings.rater_id(i)
                           for i in range(len(merged.rater_names)))):
                changes.append((album, album.ratings, album.rating))
                album.ratings = merged
                album.rating = merged.album_average()
        if not changes:
            return set()
        try:
            self._save({})
        except sqlite3.Error:
            for album, ratings, score in changes:
                album.ratings, album.rating = ratings, score
            return set()
        return {album.id for album, _, _ in changes}

    def user_stats(self, user_id: str, display_name: str) -> UserStats:
        """Статистика для вкладки «Статистика» окна профиля.

        rated_count — альбомы, где пользователь заполнил хоть одну
        клетку. Любимый альбом — наивысшая СРЕДНЯЯ ПОЛЬЗОВАТЕЛЯ
        этому альбому (при равенстве — оценённый позже); самый
        нелюбимый — зеркально, наинизшая средняя (при равенстве —
        тоже оценённый позже). Любимый исполнитель — наивысшая
        средняя оценка пользователя его трекам, самый нелюбимый —
        наинизшая (учитываются все треки оценённых альбомов, включая
        фиты; при равенстве средней — у кого больше оценённых
        треков, далее — алфавитно). Любимая оценка — значение,
        которое пользователь выставляет ЧАЩЕ ВСЕГО (при равенстве
        частоты — бо́льшее значение). Средние капятся на 10, как и
        всюду в приложении.
        """
        stats = UserStats()
        best_album: tuple[float, str, Album] | None = None   # (ср, дата, ал)
        worst_album: tuple[float, str, Album] | None = None
        artist_values: dict[str, list[float]] = {}
        rating_counts: dict[float, int] = {}
        for album in self.albums:
            ratings = album.ratings
            if ratings is None:
                continue
            column = next((i for i in range(len(ratings.rater_names)) if ratings.rater_id(i) == user_id), None)
            if column is None:
                column = next((i for i, name in enumerate(ratings.rater_names)
                               if ratings.rater_id(i) is None and name.casefold() == display_name.casefold()), None)
            if column is None:
                continue
            filled = [
                row[column] for row in ratings.values
                if column < len(row) and row[column] is not None
            ]
            if not filled:
                continue
            stats.rated_count += 1
            average = min(AlbumRatings.AVERAGE_CAP,
                          round(sum(filled) / len(filled), 1))
            rated_at = album.rated_at or ""
            stats.last_rated_at = max(stats.last_rated_at or "", rated_at) or None
            if (
                best_album is None
                or average > best_album[0]
                # «при равенстве — оценённый позже»; оценка в ту же
                # секунду — позже созданный (порядок итерации)
                or (average == best_album[0]
                    and rated_at >= best_album[1])
            ):
                best_album = (average, rated_at, album)
            if (
                worst_album is None
                or average < worst_album[0]
                or (average == worst_album[0]
                    and rated_at >= worst_album[1])
            ):
                worst_album = (average, rated_at, album)
            for value in filled:
                key = round(value, 1)
                rating_counts[key] = rating_counts.get(key, 0) + 1
            for t_index, track in enumerate(album.tracks):
                if t_index >= len(ratings.values):
                    continue
                value = ratings.values[t_index][column]
                if value is None:
                    continue
                for artist in track.artists:
                    artist_values.setdefault(artist.name, []).append(value)
        if best_album is not None:
            stats.favorite_album = (best_album[2].title, best_album[0])
        if worst_album is not None:
            stats.least_favorite_album = (
                worst_album[2].title, worst_album[0]
            )
        if rating_counts:
            # чаще всего; при равной частоте — бо́льшая оценка
            stats.favorite_rating = max(
                rating_counts.items(), key=lambda item: (item[1], item[0])
            )[0]
        if artist_values:
            def capped_mean(values: list[float]) -> float:
                return min(AlbumRatings.AVERAGE_CAP,
                           round(sum(values) / len(values), 1))

            # «алфавитно первый» при max — инвертированное имя, при
            # min — прямое; «больше треков» и там и там выигрывает
            name, values = max(
                artist_values.items(),
                key=lambda item: (
                    capped_mean(item[1]),
                    len(item[1]),
                    [-ord(ch) for ch in item[0].casefold()],
                ),
            )
            stats.favorite_artist = (name, capped_mean(values))
            name, values = min(
                artist_values.items(),
                key=lambda item: (
                    capped_mean(item[1]),
                    -len(item[1]),
                    [ord(ch) for ch in item[0].casefold()],
                ),
            )
            stats.least_favorite_artist = (name, capped_mean(values))
        return stats

    # --- Пути ---
    def resolve(self, path: str | None) -> Path | None:
        """Путь из базы → локальный файл. Поддерживает пути старых архивов."""
        if not path:
            return None
        p = Path(path)
        if p.is_absolute():
            return p
        if p.parts and p.parts[0] == "data":
            p = Path(*p.parts[1:])
        return DATA_DIR / p

    def _import_image(self, source: str | None) -> str | None:
        """Скопировать выбранную картинку в data/covers/ (путь относительно корня).

        Относительные пути от сервисов раскрываются через папку библиотеки.
        """
        if not source:
            return None
        src = self.resolve(source)
        if src is None or not src.is_file():
            return None
        try:
            COVERS_DIR.mkdir(parents=True, exist_ok=True)
            suffix = src.suffix.lower() or ".jpg"
            name = f"{uuid.uuid4().hex}{suffix}"
            shutil.copy2(src, COVERS_DIR / name)
        except OSError:
            return None  # не смогли скопировать — обойдёмся заглушкой
        return f"data/covers/{name}"

    # --- Чистка осиротевших картинок ---------------------------------------
    def _referenced_image_names(self) -> set[str]:
        """Имена файлов из data/covers, на которые ссылается база.

        Ссылки — обложки альбомов, фото и аватары-обложки исполнителей
        (в базе хранятся ОТНОСИТЕЛЬНЫЕ пути «data/covers/<имя>»).
        Аватар учитывается, даже если он ещё не попадал в базу: выбор
        происходит в памяти (см. artist_avatar_path) — файл нельзя
        считать мусором, пока на него смотрит хотя бы исполнитель.
        """
        names: set[str] = set()
        for album in self.albums:
            if album.cover_path:
                names.add(Path(album.cover_path).name)
        for artist in self.artists:
            if artist.photo_path:
                names.add(Path(artist.photo_path).name)
            if artist.avatar_path:
                names.add(Path(artist.avatar_path).name)
        return names

    def prune_covers(self) -> int:
        """Удалить из data/covers файлы, на которые не ссылается база.

        Осиротевшие картинки появляются, когда альбом удалён (файл
        обложки раньше оставался), при замене обложки/фото при
        редактировании и после импорта чужой базы (старые картинки
        новой базе не нужны). Возвращает число удалённых файлов;
        любые ошибки диска молча пропускаются — чистка не должна
        ронять операции с базой.
        """
        removed = 0
        try:
            if not COVERS_DIR.is_dir():
                return 0
            referenced = self._referenced_image_names()
            # После ошибки записи в памяти могут быть более новые пути.
            # Сохраняем также файлы, на которые ещё ссылается база на диске.
            for (path,) in self._conn.execute(
                "SELECT cover_path FROM albums UNION ALL SELECT photo_path FROM artists "
                "UNION ALL SELECT avatar_path FROM artists"
            ):
                if path:
                    referenced.add(Path(path).name)
            for image in sorted(COVERS_DIR.iterdir()):
                if not image.is_file():
                    continue
                if image.name in referenced:
                    continue
                try:
                    image.unlink()
                    removed += 1
                except OSError:
                    continue
        except (OSError, sqlite3.Error):
            return removed
        return removed

    # --- Исполнители ---
    def find_artist(self, name: str) -> Artist | None:
        """Найти исполнителя по имени (без учёта регистра)."""
        low = name.strip().casefold()
        for artist in self.artists:
            if artist.name.casefold() == low:
                return artist
        return None

    def add_artist(self, name: str, genre: str = "",
                   photo_path: str | None = None) -> Artist | None:
        """Добавить исполнителя; дубликаты игнорируются (вернётся None)."""
        if self.find_artist(name) is not None:
            return None
        artist = Artist(
            name=name.strip(),
            genre=genre,
            photo_path=self._import_image(photo_path),
        )
        self.artists.append(artist)
        self._save()
        return artist

    def artist_names(self) -> list[str]:
        """Имена всех исполнителей — для автодополнения поиска."""
        return [a.name for a in self.artists]

    def artist_avatar_path(self, artist: Artist, *, albums: list[Album] | None = None) -> str | None:
        """Картинка для показа вместо заглушки: фото ИЛИ аватар.

        Если у исполнителя нет своего фото и релизов из Яндекс Музыки,
        аватаром может стать обложка одного из его альбомов. Она выбирается
        и запоминается в базе — новые альбомы и перезапуски её не
        меняют. Файл обложки мог исчезнуть (удалён с диска) — тогда
        выбирается заново. Нет ни фото, ни альбомов с обложками —
        None (интерфейс покажет заглушку с буквой).
        """
        if artist.photo_path:
            return artist.photo_path
        if albums is None:
            albums = self.artist_albums(artist.name)
        if any(album.source_id.startswith("yandex:") for album in albums):
            return None
        if artist.avatar_path is not None:
            resolved = self.resolve(artist.avatar_path)
            if resolved is not None and resolved.is_file():
                return artist.avatar_path
            artist.avatar_path = None  # файл пропал — выберем другой
        covers: list[str] = []
        for album in albums:
            if not album.cover_path:
                continue
            resolved = self.resolve(album.cover_path)
            if resolved is not None and resolved.is_file():
                covers.append(album.cover_path)
        if not covers:
            return None
        artist.avatar_path = random.choice(covers)
        self._save_artist_images(artist)
        return artist.avatar_path

    def update_artist(
        self,
        artist: Artist,
        name: str,
        genre: str = "",
        photo_src: str | None = None,
        clear_photo: bool = False,
    ) -> Artist:
        """Редактирование исполнителя (страница «Редактировать»).

        Имя — ключ ссылок: переименование синхронизирует artist_names
        альбомов и исполнителей треков (фиты), оценки и порядок не
        трогаются. Жанр — указанный вручную: artist_main_genre теперь
        вернёт его (а не подсчёт по альбомам); пустая строка снова
        включает автоподсчёт. Фото: photo_src — новый файл
        (копируется в data/covers), clear_photo — убрать текущее
        (аватар-обложка при этом выбирается заново).
        """
        old_name = artist.name
        new_name = name.strip()
        if new_name.casefold() != old_name.casefold():
            existing = self.find_artist(new_name)
            if existing is not None and existing is not artist:
                return artist  # занято — вызывающий проверяет заранее
        renamed = new_name != old_name
        artist.name = new_name
        artist.genre = genre.strip()
        if clear_photo:
            artist.photo_path = None
            artist.avatar_path = None
        elif photo_src:
            imported = self._import_image(photo_src)
            if imported is not None:
                artist.photo_path = imported
        if renamed:
            low_old = old_name.casefold()
            for album in self.albums:
                album.artist_names = [
                    new_name if n.casefold() == low_old else n
                    for n in album.artist_names
                ]
                for track in album.tracks:
                    track.artists = [
                        ArtistDraft(
                            name=new_name
                            if a.name.casefold() == low_old
                            else a.name,
                            genre=a.genre,
                            photo_path=a.photo_path,
                            existing=True,
                        )
                        for a in track.artists
                    ]
        self._save()
        # Фото могло быть заменено/убрано — прежний файл мог осиротеть
        self.prune_covers()
        return artist

    def delete_artist(self, artist: Artist) -> None:
        """Удалить исполнителя и связи с ним, сохранив альбомы и оценки."""
        if not any(candidate is artist for candidate in self.artists):
            return
        name = artist.name
        with self._conn:
            self._conn.execute("DELETE FROM album_artists WHERE name = ?", (name,))
            self._conn.execute("DELETE FROM track_artists WHERE name = ?", (name,))
            self._conn.execute("DELETE FROM artists WHERE name = ?", (name,))

        self.artists = [candidate for candidate in self.artists if candidate is not artist]
        for album in self.albums:
            album.artist_names[:] = [credit for credit in album.artist_names if credit != name]
            for track in album.tracks:
                track.artists[:] = [credit for credit in track.artists if credit.name != name]
        self.prune_covers()

    def library_albums(self) -> list[Album]:
        """Альбомы, доступные в медиатеке, поиске и дискографиях."""
        return [album for album in self.albums if album.recommendation is None]

    def artist_discographies(self) -> dict[str, list[Album]]:
        """Собрать дискографии для полного списка за один проход по медиатеке."""
        by_name: dict[str, list[Album]] = {}
        for album in reversed(self.library_albums()):
            for key in {name.strip().casefold() for name in album.artist_names}:
                by_name.setdefault(key, []).append(album)
        return by_name

    def artist_albums(self, name: str) -> list[Album]:
        """Дискография исполнителя: альбомы, где он автор или соавтор.

        Учитываются только имена в artist_names альбома; участие в
        треках чужих альбомов (фиты) дискографию НЕ наполняет.
        Новые альбомы — раньше.
        """
        name_key = name.strip().casefold()
        return [
            album for album in reversed(self.library_albums())
            if any(credit.strip().casefold() == name_key for credit in album.artist_names)
        ]

    def artist_main_genre(self, name: str) -> str:
        """Основной жанр исполнителя для его страницы.

        Если жанр указан при создании — возвращается он. Если НЕ
        указан, жанр определяется автоматически: жанр, которого
        среди альбомов исполнителя (автор/соавтор, без фитов)
        больше всего; при равенстве — жанр первого альбома.
        Нет ни заданного жанра, ни альбомов — пустая строка
        (на странице покажется «—»).
        """
        artist = self.find_artist(name)
        if artist is not None and artist.genre:
            return artist.genre
        return self.discography_genre(self.artist_albums(name))

    @staticmethod
    def discography_genre(albums: list[Album]) -> str:
        counts: dict[str, int] = {}
        for album in reversed(albums):
            if album.genre:
                counts[album.genre] = counts.get(album.genre, 0) + 1
        if not counts:
            return ""
        best = max(counts.values())
        for genre, count in counts.items():
            if count == best:
                return genre
        return ""

    def artist_average_rating(self, name: str) -> float | None:
        """Средняя оценка альбомов исполнителя.

        Учитываются оценки альбомов из дискографии автора или соавтора.
        Если оценённых альбомов нет, возвращается None.
        """
        return self.discography_rating(self.artist_albums(name))

    @staticmethod
    def discography_rating(albums: list[Album]) -> float | None:
        values = [album.rating for album in reversed(albums) if album.rating is not None]
        if not values:
            return None
        return round(sum(values) / len(values), 1)

    # --- Альбомы ---
    def _apply_imported_artists(self, draft: AlbumDraft) -> None:
        """Добавить исполнителей и портреты перед общей записью альбома."""
        by_name = {artist.name.casefold(): artist for artist in self.artists}
        for credit in draft.artist_credits():
            name = credit.name.strip()
            if not name:
                continue
            key = name.casefold()
            artist = by_name.get(key)
            if artist is None and not credit.existing:
                artist = Artist(
                    name=name, genre=credit.genre,
                    photo_path=self._import_image(credit.photo_path),
                )
                self.artists.append(artist)
                by_name[key] = artist
            elif (artist is not None and credit.existing
                  and not artist.photo_path and credit.photo_path):
                artist.photo_path = self._import_image(credit.photo_path)

    def add_album(self, draft: AlbumDraft, *, save_imported_artists: bool = False,
                  recommendation: Recommendation | None = None) -> Album:
        """Сохранить альбом и, при подтверждении импорта, его исполнителей."""
        album = Album(
            title=draft.title,
            year=draft.year,
            genre=draft.genre,
            region=draft.region,
            cover_path=self._import_image(draft.cover_path),
            artist_names=[a.name for a in draft.artists],
            tracks=[
                TrackDraft(
                    title=t.title,
                    artists=[
                        ArtistDraft(
                            name=a.name,
                            genre=a.genre,
                            photo_path=a.photo_path,
                            existing=True,
                        )
                        for a in t.artists
                    ],
                )
                for t in draft.tracks
            ],
            id=uuid.uuid4().hex,
            created_at=datetime.now().isoformat(timespec="seconds"),
            source_id=draft.source_id,
            release_type=release_type_label(draft.release_type),
            recommendation=recommendation,
        )
        artist_count = len(self.artists)
        old_photos = [(a, a.photo_path) for a in self.artists] if recommendation and save_imported_artists else []
        if save_imported_artists:
            self._apply_imported_artists(draft)
        self.albums.append(album)
        try:
            self._save({} if recommendation else None)
        except sqlite3.Error:
            self.albums.pop()
            del self.artists[artist_count:]
            for artist, photo in old_photos:
                artist.photo_path = photo
            raise
        return album

    def find_album_by_source(self, source_id: str) -> Album | None:
        """Альбом, созданный по этой ссылке Deezer (по id альбома).

        Ссылки вида «…/album/123», «…/ru/album/123» и короткие
        ведут к ОДНОМУ id — сравнение по нему надёжнее сравнения
        текста ссылки. None — альбом по такой ссылке ещё не создавали.
        """
        if not source_id:
            return None
        for album in self.albums:
            if album.source_id == source_id:
                return album
        return None

    def set_priority(self, album: Album, member_id: str, value: int | None) -> None:
        current = album.recommendation
        if current is None or not any(a is album for a in self.albums):
            raise ValueError("Альбом больше не в списке предложений")
        votes = dict(current.priorities)
        if value is None:
            votes.pop(member_id, None)
        else:
            votes[member_id] = value
        updated = Recommendation(current.author_id, current.author_name, votes)
        if updated == current:
            return
        with self._conn:
            result = self._conn.execute("UPDATE albums SET recommendation = ? WHERE id = ? AND rating IS NULL",
                                        (json.dumps(updated.payload()), album.id))
            if not result.rowcount:
                raise ValueError("Альбом больше не в списке предложений")
        album.recommendation = updated

    def rate_album(self, album: Album, rater_names: list[str],
                   values: list[list[float | None]], *, rater_ids: list[str | None] | None = None,
                   preserve_other_raters: bool = False, track_removals: bool = False,
                   excluded_tracks: set[int] | None = None) -> AlbumRatings:
        """Сохранить оценки альбома из мастера оценивания.

        rater_names — участники по столбцам; values — матрица
        [трек][участник] (None — пустая клетка, 11 — секретная).
        Средняя альбома пишется в album.rating (показывается в
        карточках и на странице альбома), момент — в rated_at
        («Недавно оценённые» поднимают альбом наверх). Возвращает
        сохранённый AlbumRatings (он же album.ratings).
        """
        ratings = AlbumRatings(
            rater_names=list(rater_names),
            values=[list(row) for row in values],
            rated_at=datetime.now().isoformat(timespec="microseconds"),
            rater_ids=list(rater_ids or ()),
        )
        if preserve_other_raters and (previous := album.ratings) is not None:
            selected = {ratings.rater_id(i) or name.casefold() for i, name in enumerate(rater_names)}
            selected_names = {name.casefold() for name in rater_names}
            ratings.rater_ids = [ratings.rater_id(i) for i in range(len(rater_names))]
            for i, name in enumerate(previous.rater_names):
                rater_id = previous.rater_id(i)
                if (rater_id or name.casefold()) in selected or (rater_id is None and name.casefold() in selected_names):
                    continue
                ratings.rater_names.append(name)
                ratings.rater_ids.append(rater_id)
                for row, old_row in zip(ratings.values, previous.values):
                    row.append(old_row[i])
        selected_exclusions = album.excluded_tracks if excluded_tracks is None else excluded_tracks
        excluded = {index for index in selected_exclusions if type(index) is int and 0 <= index < len(values)}
        for index in excluded:
            ratings.values[index] = [None] * len(ratings.rater_names)
        old_rating = album.ratings, album.rating, album.rated_at, album.excluded_tracks
        old_recommendation = album.recommendation
        album.excluded_tracks = excluded
        state = self._rating_removal_state(album, ratings) if track_removals else None
        album.rating = ratings.album_average()
        if album.rating is not None:
            album.recommendation = None
        album.ratings = ratings if album.rating is not None or not track_removals else None
        album.rated_at = ratings.rated_at if album.rating is not None or not track_removals else None
        try:
            self._save({} if old_recommendation and state is None else state)
        except sqlite3.Error:
            album.ratings, album.rating, album.rated_at, album.excluded_tracks = old_rating
            album.recommendation = old_recommendation
            raise
        return ratings

    def _rating_removal_state(self, album: Album, new: AlbumRatings) -> dict[str, str]:
        pending = self.rating_removals()
        removed = pending.pop(album.id, [])
        active_ids = set()
        active_names = set()
        for index, name in enumerate(new.rater_names):
            if new.participant_average(index) is not None:
                active_ids.add(new.rater_id(index))
                active_names.add(name.casefold())
        if album.ratings is not None:
            for index, name in enumerate(album.ratings.rater_names):
                if album.ratings.participant_average(index) is not None:
                    entry = [name, album.ratings.rater_id(index)]
                    if entry not in removed:
                        removed.append(entry)
        removed = [[name, user_id] for name, user_id in removed
                   if (user_id not in active_ids if user_id else name.casefold() not in active_names)]
        if removed:
            pending[album.id] = removed
        return {RATING_REMOVALS: json.dumps(pending, ensure_ascii=False)}

    def update_album(self, album: Album, draft: AlbumDraft) -> Album:
        """Редактирование альбома (кнопка «Редактировать»).

        Обновляет поля и списки СУЩЕСТВУЮЩЕГО альбома: id, даты
        (created_at) и source_id сохраняются. Если менялся ТРЕКЛИСТ (состав или
        порядок треков), сохранённые оценки треков теряют смысл —
        они сбрасываются (album.ratings/rating/rated_at), альбом снова
        «не оценён»; при правке только шапки/обложки/исполнителей
        оценки остаются.
        """
        old_tracks = [(t.title, [a.name for a in t.artists])
                      for t in album.tracks]
        new_tracks = [(t.title, [a.name for a in t.artists])
                      for t in draft.tracks]
        tracks_changed = old_tracks != new_tracks

        album.title = draft.title
        album.year = draft.year
        album.genre = draft.genre
        album.release_type = release_type_label(draft.release_type)
        album.region = draft.region
        album.artist_names = [a.name for a in draft.artists]
        album.tracks = [
            TrackDraft(
                title=t.title,
                artists=[
                    ArtistDraft(
                        name=a.name,
                        genre=a.genre,
                        photo_path=a.photo_path,
                        existing=True,
                    )
                    for a in t.artists
                ],
            )
            for t in draft.tracks
        ]
        # Обложка: импортируем только НОВЫЙ файл (путь в черновике —
        # прежний относительный путь альбома или свежевыбранный файл)
        if draft.cover_path and draft.cover_path != album.cover_path:
            imported = self._import_image(draft.cover_path)
            if imported is not None:
                album.cover_path = imported
        if tracks_changed:
            album.excluded_tracks.clear()
            album.ratings = None
            album.rating = None
            album.rated_at = None
        self._save()
        # Обложка могла быть заменена — прежний файл мог осиротеть
        self.prune_covers()
        return album

    def set_album_cover(self, album: Album, cover_path: str) -> None:
        """Записать альбому обложку (путь от корня) и сохранить базу."""
        album.cover_path = cover_path
        self._save()
        self.prune_covers()  # прежняя обложка могла осиротеть

    def update_artist_photo(self, artist: Artist, photo_path: str) -> None:
        """Записать исполнителю фото (путь от корня) и сохранить базу."""
        artist.photo_path = photo_path
        self._save_artist_images(artist)

    def _save_artist_images(self, artist: Artist) -> None:
        """Изменение картинки не требует перезаписи альбомов и оценок."""
        try:
            with self._conn:
                self._conn.execute(
                    "UPDATE artists SET photo_path = ?, avatar_path = ? WHERE name = ?",
                    (artist.photo_path, artist.avatar_path, artist.name),
                )
        except sqlite3.Error:
            # Как и в _save, при недоступном диске оставляем изменение в памяти.
            pass

    def delete_album(self, album: Album) -> None:
        """Удалить альбом из базы (кнопка «Удалить» на его странице).

        Исполнители НЕ удаляются вместе с альбомом: они независимы
        от своих альбомов. Альбом исчез из библиотеки — а исполнители
        (и авторы, и фиты в треках) остались: их можно найти через
        поиск, а их дискография просто станет короче.
        """
        if not any(a is album for a in self.albums):
            return
        with self._conn:
            for table in ("track_ratings", "album_raters", "track_artists", "album_tracks", "album_artists"):
                self._conn.execute(f"DELETE FROM {table} WHERE album_id = ?", (album.id,))
            self._conn.execute("DELETE FROM albums WHERE id = ?", (album.id,))
            pending = self.rating_removals()
            if pending.pop(album.id, None) is not None:
                self._conn.execute(
                    "UPDATE meta SET value = ? WHERE key = ?",
                    (json.dumps(pending, ensure_ascii=False), f"cloud_sync:{RATING_REMOVALS}"),
                )
        self.albums = [a for a in self.albums if a is not album]
        # Файл обложки больше не нужен: он ссылался только на этот
        # альбом (аватары других исполнителей могли ссылаться на него —
        # они проверяются при чистке, чужие файлы не трогаются)
        self.prune_covers()

    # --- Чтение / запись SQL ---------------------------------------------
    def _load(self, *, validating: bool = False) -> None:
        """Прочитать каждую таблицу один раз, сохраняя порядок внутри альбома."""
        read = self._conn.execute
        artists = [
            Artist(name=name, genre=genre, photo_path=photo, avatar_path=avatar)
            for name, genre, photo, avatar in read(
                "SELECT name, genre, photo_path, avatar_path FROM artists ORDER BY position"
            )
        ]
        names = defaultdict(list)
        for album_id, name in read(
            "SELECT album_id, name FROM album_artists ORDER BY album_id, position"
        ):
            names[album_id].append(name)

        track_artists = defaultdict(list)
        for album_id, t_pos, name in read(
            "SELECT album_id, track_position, name FROM track_artists "
            "ORDER BY album_id, track_position, position"
        ):
            track_artists[album_id, t_pos].append(ArtistDraft(name=name, existing=True))
        tracklists = defaultdict(list)
        for album_id, t_pos, title in read(
            "SELECT album_id, position, title FROM album_tracks ORDER BY album_id, position"
        ):
            tracklists[album_id].append(TrackDraft(
                title=title, artists=track_artists.pop((album_id, t_pos), [])
            ))

        raters = defaultdict(list)
        for album_id, name, user_id in read(
            "SELECT album_id, name, cloud_user_id FROM album_raters ORDER BY album_id, position"
        ):
            raters[album_id].append((name, user_id))
        grids = {}
        for album_id, t_pos, r_pos, value in read(
            "SELECT album_id, track_position, rater_position, value FROM track_ratings"
        ):
            if validating and (not 0 <= t_pos < len(tracklists[album_id])
                               or not 0 <= r_pos < len(raters[album_id])
                               or (value is not None and not 0 <= value <= 11)):
                raise ValueError("Некорректная оценка трека")
            if value is None:
                continue
            if album_id not in grids:
                grids[album_id] = [[None] * len(raters[album_id]) for _ in tracklists[album_id]]
            grid = grids[album_id]
            if 0 <= t_pos < len(grid) and 0 <= r_pos < len(grid[t_pos]):
                grid[t_pos][r_pos] = value

        albums = []
        for row in read(
            "SELECT id, title, year, genre, region, cover_path, rating, "
            "rated_at, created_at, source_id, cloud_id, release_type, excluded_tracks, recommendation FROM albums ORDER BY position"
        ):
            (album_id, title, year, genre, region, cover_path,
             rating, rated_at, created_at, source_id, cloud_id, release_type, excluded_tracks, recommendation) = row
            artist_names = names[album_id]
            tracks = tracklists[album_id]
            excluded = json.loads(excluded_tracks)
            if validating and (not isinstance(excluded, list) or any(
                type(index) is not int or not 0 <= index < len(tracks) for index in excluded
            )):
                raise ValueError("Некорректный список исключённых треков")
            album_raters = raters[album_id]
            grid = grids.get(album_id, [])
            ratings = None
            if tracks and album_raters and any(
                v is not None for row in grid for v in row
            ):
                ratings = AlbumRatings(
                    rater_names=[name for name, _ in album_raters],
                    values=grid,
                    rated_at=rated_at or "",
                    rater_ids=[rater_id for _, rater_id in album_raters],
                )
            albums.append(Album(
                title=title,
                year=year,
                genre=genre,
                region=region,
                cover_path=cover_path,
                artist_names=artist_names,
                tracks=tracks,
                id=album_id,
                rating=rating,
                rated_at=rated_at,
                created_at=created_at,
                source_id=source_id,
                ratings=ratings,
                cloud_id=cloud_id,
                release_type=release_type_label(release_type),
                excluded_tracks=set(excluded),
                recommendation=(Recommendation.from_payload(json.loads(recommendation))
                                if recommendation and rating is None else None),
            ))
        self.artists, self.albums = artists, albums

    def _save(self, cloud_state: dict[str, str] | None = None) -> None:
        """Переписать базу целиком одним изменением (одна транзакция).

        Библиотека небольшая (десятки альбомов), полная перезапись
        проще и надёжнее точечных UPDATE: порядок строк и состав
        списков гарантированно совпадают с памятью.
        """
        try:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM track_artists")
            cur.execute("DELETE FROM album_tracks")
            cur.execute("DELETE FROM album_artists")
            cur.execute("DELETE FROM albums")
            cur.execute("DELETE FROM artists")
            cur.execute("DELETE FROM album_raters")
            cur.execute("DELETE FROM track_ratings")
            for position, artist in enumerate(self.artists):
                cur.execute(
                    "INSERT INTO artists (position, name, genre, "
                    "photo_path, avatar_path) VALUES (?, ?, ?, ?, ?)",
                    (position, artist.name, artist.genre,
                     artist.photo_path, artist.avatar_path),
                )
            for position, album in enumerate(self.albums):
                cur.execute(
                    "INSERT INTO albums (position, id, title, year, genre, "
                    "region, cover_path, rating, rated_at, created_at, "
                    "source_id, cloud_id, release_type, excluded_tracks, recommendation) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        position, album.id, album.title, album.year,
                        album.genre, album.region, album.cover_path,
                        album.rating, album.rated_at, album.created_at,
                        album.source_id, album.cloud_id, album.release_type, json.dumps(sorted(album.excluded_tracks)),
                        json.dumps(album.recommendation.payload()) if album.recommendation else None,
                    ),
                )
                for a_pos, name in enumerate(album.artist_names):
                    cur.execute(
                        "INSERT INTO album_artists (album_id, position, name) "
                        "VALUES (?, ?, ?)",
                        (album.id, a_pos, name),
                    )
                for t_pos, track in enumerate(album.tracks):
                    cur.execute(
                        "INSERT INTO album_tracks (album_id, position, title) "
                        "VALUES (?, ?, ?)",
                        (album.id, t_pos, track.title),
                    )
                    for a_pos, artist in enumerate(track.artists):
                        cur.execute(
                            "INSERT INTO track_artists (album_id, "
                            "track_position, position, name) "
                            "VALUES (?, ?, ?, ?)",
                            (album.id, t_pos, a_pos, artist.name),
                        )
                if album.ratings is not None:
                    for r_pos, name in enumerate(album.ratings.rater_names):
                        cur.execute(
                            "INSERT INTO album_raters (album_id, position, "
                            "name, cloud_user_id) VALUES (?, ?, ?, ?)",
                            (album.id, r_pos, name, album.ratings.rater_id(r_pos)),
                        )
                    for t_pos, row in enumerate(album.ratings.values):
                        for r_pos, value in enumerate(row):
                            cur.execute(
                                "INSERT INTO track_ratings (album_id, "
                                "track_position, rater_position, value) "
                                "VALUES (?, ?, ?, ?)",
                                (album.id, t_pos, r_pos, value),
                            )
            if cloud_state:
                cur.executemany("INSERT INTO meta (key, value) VALUES (?, ?) "
                                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                                [(f"cloud_sync:{key}", value) for key, value in cloud_state.items()])
            self._conn.commit()
        except sqlite3.Error:
            try:
                self._conn.rollback()
            except sqlite3.Error:
                pass
            if cloud_state is not None:
                raise
            # нет доступа к диску/базе — работаем в памяти

    # --- Экспорт / импорт базы (вкладка «Настройки» профиля) ---------------
    def export_library(self, target: Path) -> Path:
        """Сохранить копию библиотеки в ZIP-файл (база + обложки).

        Снимок базы делается через VACUUM INTO — согласованное состояние
        без остановки приложения (даже если что-то пишется параллельно).
        В архив кладутся library.db и папка covers/ (обложки альбомов и
        фото/аватары исполнителей — в базе хранятся ОТНОСИТЕЛЬНЫЕ пути,
        поэтому без них библиотека на другом компьютере осталась бы без
        картинок). Возвращает итоговый путь; без расширения добавляется
        .zip.
        """
        target = Path(target)
        if not target.suffix:
            target = target.with_name(target.name + ".zip")
        target.parent.mkdir(parents=True, exist_ok=True)

        if target.resolve() == DB_FILE.resolve():
            raise OSError("Нельзя записать архив поверх рабочей базы")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix="mra-export-") as tmp:
            tmp_db = Path(tmp) / EXPORT_DB_ENTRY
            archive = Path(tmp) / "backup.zip"
            self._conn.execute("VACUUM INTO ?", (str(tmp_db),))
            with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.write(tmp_db, EXPORT_DB_ENTRY)
                if COVERS_DIR.is_dir():
                    for image in sorted(COVERS_DIR.iterdir()):
                        if image.is_file():
                            zf.write(image, EXPORT_COVERS_PREFIX + image.name)
            # Прежняя копия сохраняется до успешного закрытия нового ZIP.
            os.replace(archive, target)
        return target

    def import_library(self, source: Path) -> str | None:
        """Проверить и загрузить копию целиком до замены рабочей библиотеки."""
        source = Path(source)
        if not source.is_file():
            return "Файл не найден"
        try:
            with tempfile.TemporaryDirectory(dir=DB_FILE.parent, prefix="mra-import-") as tmp:
                stage = Path(tmp)
                tmp_db = stage / EXPORT_DB_ENTRY
                with ExitStack() as stack:
                    archive = None
                    if zipfile.is_zipfile(source):
                        archive = stack.enter_context(zipfile.ZipFile(source))
                        if EXPORT_DB_ENTRY not in archive.namelist():
                            return f"В архиве нет базы ({EXPORT_DB_ENTRY})"
                        with archive.open(EXPORT_DB_ENTRY) as src, tmp_db.open("wb") as dst:
                            shutil.copyfileobj(src, dst)
                    else:
                        shutil.copyfile(source, tmp_db)

                    # Миграции и чтение идут на копии. _load создаёт новые списки.
                    candidate = copy(self)
                    with closing(sqlite3.connect(tmp_db)) as check:
                        candidate._conn = check
                        tables = {row[0] for row in check.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        )}
                        if not REQUIRED_TABLES <= tables:
                            return "Это не база Music Rating"
                        if check.execute("PRAGMA quick_check").fetchone() != ("ok",):
                            return "Файл повреждён или это не база SQLite"
                        check.execute("PRAGMA journal_mode = DELETE")
                        candidate._ensure_schema()
                        if candidate._meta_get("seeded") is None:
                            candidate._meta_set("seeded", "1")
                        candidate._load(validating=True)

                    covers = stage / "covers"
                    covers.mkdir()
                    referenced = candidate._referenced_image_names()
                    if archive is not None:
                        for entry in archive.infolist():
                            name = entry.filename.removeprefix(EXPORT_COVERS_PREFIX)
                            if (not entry.filename.startswith(EXPORT_COVERS_PREFIX)
                                    or name not in referenced or name in ("", ".", "..")
                                    or ":" in name or Path(name).name != name or Path(name).is_reserved()):
                                continue
                            if self._same_cover(archive, entry, COVERS_DIR / name):
                                continue
                            with archive.open(entry) as src, (covers / name).open("wb") as dst:
                                shutil.copyfileobj(src, dst)
                self._install_library(tmp_db, covers)
                self.artists, self.albums = candidate.artists, candidate.albums
                self.prune_covers()
                return None
        except (sqlite3.Error, ValueError, TypeError, IndexError, AttributeError):
            return "Файл повреждён или это не база SQLite"
        except (zipfile.BadZipFile, zlib.error, RuntimeError, EOFError):
            return "Не удалось прочитать архив"
        except OSError:
            return "Не удалось записать базу на диск"

    @staticmethod
    def _same_cover(archive: zipfile.ZipFile, entry: zipfile.ZipInfo, path: Path) -> bool:
        """Не перезаписывать неизменённые изображения при повторном импорте."""
        try:
            if path.stat().st_size != entry.file_size:
                return False
            with path.open("rb") as current, archive.open(entry) as incoming:
                while data := incoming.read(65536):
                    if data != current.read(len(data)):
                        return False
                return not current.read(1)
        except FileNotFoundError:
            return False

    def _install_library(self, tmp_db: Path, covers: Path) -> None:
        """При отказе замены базы вернуть прежние обложки и открыть базу снова."""
        originals = covers.parent / "originals"
        originals.mkdir()
        with ExitStack() as rollback:
            COVERS_DIR.mkdir(exist_ok=True)
            for image in covers.iterdir():
                dest = COVERS_DIR / image.name
                if dest.is_file():
                    old = originals / image.name
                    os.replace(dest, old)
                    rollback.callback(os.replace, old, dest)
                    os.replace(image, dest)
                else:
                    os.replace(image, dest)
                    rollback.callback(dest.unlink, missing_ok=True)

            # Windows не позволяет заменить файл при открытом соединении.
            self._conn.close()
            try:
                os.replace(tmp_db, DB_FILE)
                rollback.pop_all()
            finally:
                self._conn = sqlite3.connect(DB_FILE)

    # --- Перенос прежнего JSON ---------------------------------------------
    def _migrate_legacy_json(self) -> None:
        """Однократный перенос data/library.json в SQL-базу.

        Выполняется, только если база ещё ни разу не инициализировалась
        (нет метки «seeded»), а JSON-файл прежней версии существует:
        библиотека пользователя полностью переезжает в SQL. Сам JSON
        остаётся на диске как резервная копия.
        """
        if self._meta_get("seeded") is not None:
            return  # база уже инициализирована — перенос не нужен
        if not LIBRARY_FILE.is_file():
            return
        try:
            payload = json.loads(LIBRARY_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return  # повреждённый файл не валит приложение
        self.artists = [
            Artist(
                name=a.get("name", ""),
                genre=a.get("genre", ""),
                photo_path=a.get("photo_path"),
            )
            for a in payload.get("artists", [])
        ]
        self.albums = [
            Album(
                title=raw.get("title", ""),
                year=raw.get("year", ""),
                genre=raw.get("genre", ""),
                region=raw.get("region", "RU"),
                cover_path=raw.get("cover_path"),
                artist_names=list(raw.get("artist_names", [])),
                tracks=[
                    TrackDraft(
                        title=t.get("title", ""),
                        artists=[
                            ArtistDraft(name=name, existing=True)
                            for name in t.get("artists", [])
                        ],
                    )
                    for t in raw.get("tracks", [])
                ],
                id=raw.get("id", ""),
                rating=raw.get("rating"),
                rated_at=raw.get("rated_at"),
                created_at=raw.get("created_at", ""),
                source_id=raw.get("source_id", ""),
                release_type=release_type_label(raw.get("release_type") or ""),
            )
            for raw in payload.get("albums", [])
        ]
        self._save()
        self._meta_set("seeded", "1")


STORE = MusicStore()  # единый экземпляр на приложение
