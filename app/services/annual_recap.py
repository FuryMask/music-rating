"""Годовые снимки, оценки из медиатеки и номинации итогов."""

from base64 import b64decode
from dataclasses import dataclass
from datetime import date, datetime
import json
import logging
from pathlib import Path
from random import Random

from app.models import Album, AlbumRatings, RELEASE_SINGLE, release_type_label
from app.services.rater_identity import merge_rater_columns

logger = logging.getLogger(__name__)
MAX_CLOUD_COVER_LENGTH = 131072
CLOUD_RECAP_FIELDS = (
    "title", "artists", "tracks", "participants", "participant_ids", "ratings",
    "release_type", "source_id", "origin", "imported_at", "cover_data",
)


@dataclass(frozen=True)
class RecapTrack:
    title: str
    album: str
    score: float
    votes: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class RecapAlbum:
    title: str
    artists: tuple[str, ...]
    cover: Path | None
    score: float
    votes: tuple[tuple[str, float], ...]
    cover_data: bytes = b""

    @property
    def spread(self) -> float:
        scores = [score for _, score in self.votes]
        return round(max(scores) - min(scores), 1)


@dataclass(frozen=True)
class PersonalRecap:
    album_count: int
    track_count: int
    companions: tuple[str, ...]
    best_album: tuple[RecapAlbum, float] | None
    top_tracks: tuple[RecapTrack, ...]
    top_artists: tuple[tuple[str, float], ...]
    discovery: tuple[str, float] | None
    underrated: tuple[RecapAlbum, float, tuple[tuple[str, float], ...]] | None
    perfect_count: int
    perfect_tracks: tuple[RecapTrack, ...]


@dataclass(frozen=True)
class AnnualRecap:
    year: int
    album_count: int
    track_count: int
    participants: tuple[str, ...]
    best_album: RecapAlbum | None
    top_tracks: tuple[RecapTrack, ...]
    top_artists: tuple[tuple[str, float], ...]
    agreement: RecapAlbum | None
    debate: RecapAlbum | None
    favorites: tuple[tuple[str, float, RecapAlbum], ...]
    personal: PersonalRecap | None = None


def _track_rank(track: RecapTrack) -> tuple:
    return (-track.score, -len(track.votes), track.title.casefold(), track.album.casefold())


def _artist_ranking(scores: dict[str, tuple[str, list[float]]]) -> tuple[tuple[str, float], ...]:
    return tuple(sorted(
        ((name, round(sum(values) / len(values), 1)) for name, values in scores.values()),
        key=lambda item: (-item[1], item[0].casefold()),
    ))


def _participant_column(record: dict, account_id: str, display_name: str) -> int | None:
    if not account_id and not display_name:
        return None
    ids = record.get("participant_ids", [])
    if account_id and account_id in ids:
        return ids.index(account_id)
    if display_name.strip():
        return next((i for i, name in enumerate(record["participants"])
                     if (i >= len(ids) or not ids[i]) and name.strip().casefold() == display_name.strip().casefold()), None)
    return None


def summarize(year: int, records: list[dict], folder: Path, *,
              account_id: str = "", display_name: str = "", seen_artists: set[str] | None = None) -> AnnualRecap:
    albums: list[RecapAlbum] = []
    tracks: list[RecapTrack] = []
    artist_scores: dict[str, tuple[str, list[float]]] = {}
    favorites: dict[str, tuple[float, RecapAlbum]] = {}
    active: set[str] = set()
    own_albums: list[tuple[RecapAlbum, float]] = []
    own_tracks: list[RecapTrack] = []
    own_artists: dict[str, tuple[str, list[float]]] = {}
    companions: set[str] = set()
    underrated: list[tuple[float, RecapAlbum, float, tuple[tuple[str, float], ...]]] = []

    for record in records:
        names = record["participants"]
        track_names = record["tracks"]
        values = record["ratings"]
        if len(track_names) != len(values) or any(len(row) != len(names) for row in values):
            raise ValueError(f"Некорректная матрица оценок в альбоме {record['title']}")

        ratings = AlbumRatings(rater_names=names, values=values)
        score = ratings.album_average()
        if score is None:
            continue

        cover_name = record.get("cover", "")
        cover = record.get("cover_path") or (folder / Path(cover_name).name if cover_name else None)
        votes_by_column = {i: vote for i in range(len(names)) if (vote := ratings.participant_average(i)) is not None}
        votes = tuple((names[i], vote) for i, vote in votes_by_column.items())
        active.update(name for name, _ in votes)
        artists = tuple(record["artists"])
        album = RecapAlbum(record["title"], artists, cover, score, votes,
                           cover_data=record.get("cover_data", b""))
        author_names = {artist.strip().casefold(): artist for artist in artists}
        column = _participant_column(record, account_id, display_name)
        mine = votes_by_column.get(column)
        is_single = release_type_label(record.get("release_type") or "") == RELEASE_SINGLE

        if not is_single:
            albums.append(album)
            for key, artist in author_names.items():
                artist_scores.setdefault(key, (artist, []))[1].append(score)
            for name, vote in votes:
                previous = favorites.get(name)
                if previous is None or (-vote, album.title.casefold()) < (-previous[0], previous[1].title.casefold()):
                    favorites[name] = (vote, album)
            if mine is not None:
                own_albums.append((album, mine))
                for key, artist in author_names.items():
                    own_artists.setdefault(key, (artist, []))[1].append(mine)
                others = tuple((names[i], vote) for i, vote in votes_by_column.items() if i != column)
                if others:
                    gap = round(mine - sum(vote for _, vote in others) / len(others), 2)
                    if gap > 0:
                        underrated.append((gap, album, mine, others))

        if mine is not None:
            companions.update(names[i] for i in votes_by_column if i != column)
        for index, title in enumerate(track_names):
            score = ratings.track_average(index)
            if score is None:
                continue
            votes = tuple((name, vote) for name, vote in zip(names, values[index]) if vote is not None)
            tracks.append(RecapTrack(title, album.title, score, votes))
            if column is not None and (vote := values[index][column]) is not None:
                own_tracks.append(RecapTrack(title, album.title, vote, votes))

    def album_rank(album: RecapAlbum) -> tuple:
        return (-album.score, -len(album.votes), album.title.casefold())

    tracks.sort(key=_track_rank)
    shared = [album for album in albums if len(album.votes) > 1]
    participants = tuple(sorted(active, key=str.casefold))
    personal = None
    if account_id or display_name:
        own_albums.sort(key=lambda pick: (-pick[1], pick[0].title.casefold()))
        own_tracks.sort(key=_track_rank)
        artists = _artist_ranking(own_artists)
        discovery = next((artist for artist in artists if artist[0].strip().casefold() not in (seen_artists or ())), None)
        pick = min(underrated, key=lambda value: (-value[0], -value[2], value[1].title.casefold()), default=None)
        perfect = [track for track in own_tracks if track.score == 11]
        picks = Random(f"{year}|{account_id or display_name}").sample(perfect, min(5, len(perfect)))
        personal = PersonalRecap(
            len(own_albums), len(own_tracks), tuple(sorted(companions, key=str.casefold)),
            own_albums[0] if own_albums else None, tuple(own_tracks[:5]), artists[:5],
            discovery, pick[1:] if pick else None, len(perfect), tuple(picks),
        )
    return AnnualRecap(
        year=year, album_count=len(albums), track_count=len(tracks), participants=participants,
        best_album=min(albums, key=album_rank, default=None),
        top_tracks=tuple(tracks[:5]), top_artists=_artist_ranking(artist_scores)[:5],
        agreement=min(shared, key=lambda a: (a.spread, *album_rank(a)), default=None),
        debate=min(shared, key=lambda a: (-a.spread, *album_rank(a)), default=None),
        favorites=tuple((name, *favorites[name]) for name in participants if name in favorites),
        personal=personal,
    )


def _read_snapshots(directory: Path) -> dict[int, dict]:
    snapshots = {}
    for path in directory.glob("[0-9][0-9][0-9][0-9].json"):
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            records = snapshot["albums"]
            summarize(int(path.stem), records, path.with_suffix(""))
        except (OSError, ValueError, TypeError, KeyError) as error:
            logger.warning("Не удалось прочитать итоги %s: %s", path.stem, error)
            continue
        if records:
            snapshots[int(path.stem)] = snapshot
    return snapshots


def parse_cloud_recaps(rows: object) -> dict[int, list[dict]]:
    """Принять снимки из Supabase. Облачные записи не содержат локальных путей."""
    if not isinstance(rows, list):
        raise ValueError("Invalid cloud recap list")
    snapshots = {}
    for entry in rows:
        try:
            year = entry["year"]
            if type(year) is not int or not 1000 <= year <= 9999 or not isinstance(entry["albums"], list):
                raise ValueError("Invalid year or albums")
            records = []
            for album in entry["albums"]:
                record = {key: album[key] for key in CLOUD_RECAP_FIELDS if key in album}
                encoded = record.pop("cover_data", "")
                if isinstance(encoded, str) and len(encoded) <= MAX_CLOUD_COVER_LENGTH:
                    try:
                        record["cover_data"] = b64decode(encoded, validate=True)
                    except (ValueError, UnicodeError):
                        pass
                records.append(record)
            if records and summarize(year, records, Path()).track_count:
                snapshots[year] = records
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            logger.warning("Не удалось прочитать облачные итоги: %s", error)
    return snapshots


def known_release_types(directory: Path) -> dict[str, str]:
    snapshots = _read_snapshots(directory)
    known = {}
    for year in sorted(snapshots):
        snapshot = snapshots[year]
        for record in snapshot["albums"]:
            source, kind = record.get("source_id"), record.get("release_type")
            if source and kind:
                known[source] = release_type_label(kind)
        types = snapshot.get("release_types")
        if isinstance(types, dict):
            known.update({source: release_type_label(kind) for source, kind in types.items() if isinstance(kind, str)})
    return known


def excel_album_ids(directory: Path) -> set[str]:
    return {record["source_id"] for snapshot in _read_snapshots(directory).values()
            for record in snapshot["albums"] if record.get("source_id") and record.get("origin") == "excel"}


def _published_years(records: dict[int, list[dict]], today: date) -> dict[int, list[dict]]:
    return {year: albums for year, albums in records.items() if today >= date(year, 12, 31)}


def recap_records(directory: Path, albums: list[Album], resolve_cover,
                  cloud_snapshots: dict[int, list[dict]] | None = None,
                  members: dict[str, str] | None = None, *,
                  today: date | None = None) -> dict[int, list[dict]]:
    cloud_snapshots = cloud_snapshots or {}
    snapshots = {year: data["albums"] for year, data in _read_snapshots(directory).items()}
    snapshots.update(cloud_snapshots)
    by_source = {album.source_id: album for album in albums if album.source_id}
    excel = {}
    for year, records in snapshots.items():
        for record in records:
            source_id = record.get("source_id")
            if source_id and record.get("origin") == "excel":
                excel[source_id] = record
            current = by_source.get(source_id)
            if year not in cloud_snapshots and current is not None and current.release_type:
                record["release_type"] = current.release_type

    result = dict(snapshots)
    for album in albums:
        ratings = album.ratings
        if ratings is None or not ratings.filled_count():
            continue
        try:
            year = datetime.fromisoformat(album.rated_at or ratings.rated_at).year
        except ValueError:
            continue
        if year in snapshots:
            continue
        archived = excel.get(album.source_id)
        if archived and (archived.get("imported_at") == album.rated_at or archived["ratings"] == ratings.values):
            continue
        result.setdefault(year, []).append({
            "title": album.title, "artists": album.artist_names, "cover_path": resolve_cover(album.cover_path),
            "participants": ratings.rater_names, "participant_ids": ratings.rater_ids, "ratings": ratings.values,
            "tracks": [track.title for track in album.tracks], "release_type": album.release_type,
        })
    published = _published_years(result, today or date.today())
    if not members:
        return published
    for year, records in published.items():
        merged_records = []
        for record in records:
            ratings = merge_rater_columns(AlbumRatings(
                record["participants"], record["ratings"],
                rater_ids=record.get("participant_ids", []),
            ), members)
            merged_records.append({**record, "participants": ratings.rater_names,
                                   "participant_ids": ratings.rater_ids, "ratings": ratings.values})
        published[year] = merged_records
    return published


def participant_years(records: dict[int, list[dict]], account_id: str, display_name: str) -> tuple[int, ...]:
    """Только опубликованные итоги, в которых участник действительно ставил оценки."""
    def has_votes(record: dict) -> bool:
        column = _participant_column(record, account_id, display_name)
        return column is not None and any(column < len(row) and row[column] is not None
                                          for row in record["ratings"])

    return tuple(year for year in sorted(records, reverse=True) if any(map(has_votes, records[year])))


def recap_for_year(directory: Path, records: dict[int, list[dict]], year: int, *,
                   account_id: str = "", display_name: str = "") -> AnnualRecap:
    seen = {
        artist.strip().casefold()
        for earlier, albums in records.items() if earlier < year
        for record in albums
        if (column := _participant_column(record, account_id, display_name)) is not None
        and any(row[column] is not None for row in record["ratings"])
        for artist in record["artists"]
    }
    return summarize(year, records[year], directory / str(year),
                     account_id=account_id, display_name=display_name, seen_artists=seen)


def load_latest_recap(directory: Path) -> AnnualRecap | None:
    records = {year: data["albums"] for year, data in _read_snapshots(directory).items()}
    for year in sorted(_published_years(records, date.today()), reverse=True):
        recap = recap_for_year(directory, records, year)
        if recap.track_count:
            return recap
    return None
