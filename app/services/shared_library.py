"""Map cloud records to the local library while keeping unsent edits."""

import hashlib
import json
import mimetypes
import re
import tempfile
import unicodedata
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from uuid import UUID

from app.models import Album, AlbumRatings, Artist, ArtistDraft, Recommendation, TrackDraft
from app.services.cloud_library import CloudError, LibraryItem, profile_avatar_data, snapshot_library
from app.services.rater_identity import merge_rater_columns, resolve_rater
from app.store import COVERS_DIR

BASELINE = "shared-baseline"


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _digest(value) -> str:
    content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _album_key(payload: dict) -> str:
    return _digest([_normalized(payload["title"]), payload.get("year", ""),
                    sorted(_normalized(name) for name in payload.get("artists", []))])


def _track_keys(titles) -> list[str]:
    counts: Counter = Counter()
    keys = []
    for title in titles:
        name = _normalized(title)
        counts[name] += 1
        keys.append(_digest([name, counts[name]]))
    return keys


def _shared_album_id(album: Album, sources: dict[str, str]) -> str:
    return album.cloud_id or sources.get(album.source_id) or _album_key({
        "title": album.title, "year": album.year, "artists": album.artist_names,
    })


def shared_album_notes_key(album: Album) -> tuple[str, str]:
    """Отдельная группа заметок, не зависящая от состава и порядка треков."""
    # Ключи песен получаются из пары [название, номер повтора].
    # Для всего альбома используем другой тип ключа в том же хранилище.
    return _shared_album_id(album, {}), _digest({"scope": "album"})


def shared_track_key(album: Album, index: int) -> tuple[str, str]:
    """Те же ключи, что у оценок, включая номер повтора одноимённого трека."""
    return _shared_album_id(album, {}), _track_keys(t.title for t in album.tracks)[index]


def _album_ids(store, remote=()) -> dict[str, str]:
    sources = {item.payload["source_id"]: item.item_id for item in remote
               if item.kind == "album" and item.payload.get("source_id")}
    return {album.id: _shared_album_id(album, sources) for album in store.albums}


def member_names(status: dict) -> dict[str, str]:
    try:
        return {str(UUID(member["id"])): member["name"].strip() for member in status["members"]}
    except (TypeError, ValueError, KeyError, AttributeError):
        raise CloudError("Supabase вернул некорректный список участников.") from None


def member_avatars(status: dict) -> dict[str, str]:
    return {str(UUID(member["id"])): avatar for member in status["members"]
            if (avatar := profile_avatar_data(member.get("avatar")))}


def _participant_key(name: str, user_id: str | None, members: dict[str, str]) -> str:
    if canonical := resolve_rater(name, user_id, members):
        return canonical
    matches = [member for member, display_name in members.items() if _normalized(display_name) == _normalized(name)]
    return matches[0] if len(matches) == 1 else f"local-{_digest(_normalized(name))}"


def _columns(album_id: str, title: str, names, ids, grid, track_keys, members, updated_at="") -> list[LibraryItem]:
    merged = merge_rater_columns(AlbumRatings(list(names), list(grid), rater_ids=list(ids)), members)
    names, ids, grid = merged.rater_names, merged.rater_ids, merged.values
    columns = {}
    for index, name in enumerate(names):
        user_id = ids[index] if index < len(ids) else None
        rater_key = _participant_key(name, user_id, members)
        if rater_key in columns and user_id is None:
            continue
        scores = {key: float(row[index]) for key, row in zip(track_keys, grid) if row[index] is not None}
        if scores:
            average = min(AlbumRatings.AVERAGE_CAP, round(sum(scores.values()) / len(scores), 1))
            columns[rater_key] = LibraryItem("rating", f"{album_id}:{rater_key}", f"{title} · {name} — {average:g}", {
                "album_id": album_id, "rater_key": rater_key, "name": members.get(rater_key, name), "scores": scores,
            }, updated_at=updated_at)
    return list(columns.values())


def shared_items(store, members: dict[str, str], album_ids: dict[str, str]) -> list[LibraryItem]:
    albums = {album.id: album for album in store.albums}
    result = {}
    for item in snapshot_library(store):
        if item.kind == "artist":
            converted = [item]
        else:
            album = albums[item.item_id]
            album_id = album_ids[album.id]
            if item.kind == "album":
                payload = {key: value for key, value in item.payload.items() if key != "created_at"}
                converted = [replace(item, item_id=album_id, payload=payload)]
            elif album.ratings and album.ratings.filled_count():
                ratings = album.ratings
                converted = _columns(album_id, album.title, ratings.rater_names, ratings.rater_ids, ratings.values,
                                     _track_keys(track.title for track in album.tracks), members, album.rated_at or "")
            else:
                converted = [LibraryItem("summary", album_id, item.label, {"average": album.rating})]
        result.update((record.key, record) for record in converted)
    return list(result.values())


def record_hash(item: LibraryItem) -> str:
    if item.kind == "rating":
        # Display names can change independently of the scores.
        return _digest({key: float(value) for key, value in item.payload["scores"].items()})
    return item.record()["snapshot_hash"]


def baseline(store) -> dict[str, str]:
    try:
        value = json.loads(store.cloud_state(BASELINE) or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _rows(rows) -> list[LibraryItem]:
    return [LibraryItem(row["kind"], row["item_id"], "", row["payload"], updated_at=row.get("updated_at", ""))
            for row in rows]


def _personal_items(rows, members, shared) -> list[LibraryItem]:
    items = _rows(rows)
    albums = {item.item_id: item for item in items if item.kind == "album"}
    sources = {item.payload["source_id"]: item.item_id for item in shared
               if item.kind == "album" and item.payload.get("source_id")}
    album_ids = {key: sources.get(album.payload.get("source_id")) or _album_key(album.payload)
                 for key, album in albums.items()}
    result = []
    for item in items:
        if item.kind == "artist":
            result.append(item)
        elif item.kind == "album":
            payload = {key: value for key, value in item.payload.items() if key != "created_at"}
            result.append(replace(item, item_id=album_ids[item.item_id], payload=payload,
                                  updated_at=item.payload.get("created_at") or ""))
        elif item.kind == "rating" and (album := albums.get(item.item_id)) is not None:
            album_id = album_ids[item.item_id]
            if item.payload.get("participants") and item.payload.get("track_scores"):
                result.extend(_columns(album_id, album.payload["title"], item.payload["participants"], [],
                                       item.payload["track_scores"],
                                       _track_keys(track["title"] for track in album.payload["tracks"]), members,
                                       item.payload.get("rated_at") or ""))
            elif item.payload.get("average") is not None:
                result.append(LibraryItem("summary", album_id, "", {"average": item.payload["average"]},
                                          updated_at=item.payload.get("rated_at") or ""))
    return result


def _removed_columns(removals: dict, album_ids: dict[str, str], members: dict[str, str]):
    for local_id, entries in removals.items():
        album_id = album_ids.get(local_id)
        if album_id is not None:
            for name, user_id in entries:
                rater_key = _participant_key(name, user_id, members)
                yield local_id, [name, user_id], LibraryItem(
                    "rating", f"{album_id}:{rater_key}", f"Удаление оценки · {name}",
                    {"album_id": album_id, "rater_key": rater_key, "name": name, "scores": {}},
                )


def unconfirmed_removals(removals, album_ids, members, receipts) -> dict:
    pending = defaultdict(list)
    for local_id, entry, item in _removed_columns(removals, album_ids, members):
        if receipts.get(item.key) != record_hash(item):
            pending[local_id].append(entry)
    return dict(pending)


def _remember_priorities(receipts: dict[str, str], item: LibraryItem) -> None:
    if item.kind == "album" and (proposal := Recommendation.from_payload(item.payload.get("recommendation"))):
        receipts[f"priorities:{item.item_id}"] = json.dumps(proposal.priorities, sort_keys=True)


def _merge_proposal(local: LibraryItem, remote: LibraryItem, previous: dict[str, str]) -> LibraryItem:
    """Сохранить изменённые здесь ячейки, остальные взять с сервера."""
    ours = Recommendation.from_payload(local.payload.get("recommendation"))
    theirs = Recommendation.from_payload(remote.payload.get("recommendation"))
    if not ours or not theirs:
        # После оценки предложение нельзя восстановить запоздавшим голосом.
        return remote if not theirs else local
    try:
        before = json.loads(previous.get(f"priorities:{local.item_id}", "{}"))
    except (ValueError, TypeError):
        before = {}
    if not isinstance(before, dict):
        before = {}
    votes = dict(theirs.priorities)
    for member in before.keys() | ours.priorities.keys():
        value = ours.priorities.get(member)
        if value == before.get(member):
            continue
        if value is not None:
            votes[member] = value
        elif member != theirs.author_id:
            votes.pop(member, None)
    # Правка только приоритета не должна откатывать чужие изменения треклиста.
    original = {**local.payload, "recommendation": {**ours.payload(), "priorities": before}}
    base = remote if _digest(original) == previous.get(local.key) else local
    proposal = replace(theirs, priorities=votes)
    return replace(base, label=local.label, payload={**base.payload, "recommendation": proposal.payload()})


def _download_target(existing: LibraryItem | None, incoming: LibraryItem, incoming_digest: str,
                     previous: dict[str, str]) -> LibraryItem | None:
    """Вернуть итоговую запись, исходный объект без изменений или None при конфликте."""
    if existing is None:
        return incoming
    digest = record_hash(existing)
    if digest == incoming_digest:
        return existing
    if existing.kind == "album" and (existing.payload.get("recommendation") or incoming.payload.get("recommendation")):
        merged = _merge_proposal(existing, incoming, previous)
        return existing if record_hash(merged) == digest else merged
    if _has_local_change(digest, previous.get(incoming.key)):
        return None
    return incoming


def upload_plan(store, status: dict, previous: dict[str, str], *, removals: dict | None = None):
    remote_items = _rows(status["shared"])
    remote = {item.key: record_hash(item) for item in remote_items}
    remote_albums = {item.key: item for item in remote_items if item.kind == "album"}
    remote_ratings = {item.key: item.payload["scores"] for item in remote_items if item.kind == "rating"}
    album_ids = _album_ids(store, remote_items)
    tracks = {album_ids[album.id]: set(_track_keys(track.title for track in album.tracks)) for album in store.albums}
    pending = []
    acknowledged = {}
    sent_hashes = {}
    members = member_names(status)
    current_items = shared_items(store, members, album_ids)
    current_keys = {item.key for item in current_items}
    for item in current_items:
        digest = record_hash(item)
        if remote.get(item.key) == digest:
            acknowledged[item.key] = digest
            _remember_priorities(acknowledged, item)
        elif previous.get(item.key) != digest:
            local = item
            if item.kind == "album" and item.payload.get("recommendation") and item.key in remote_albums:
                item = _merge_proposal(local, remote_albums[item.key], previous)
                if record_hash(item) == remote[item.key]:
                    continue
            # В локальное подтверждение попадают только уже виденные голоса.
            sent_hashes[item.key] = digest
            _remember_priorities(sent_hashes, local)
            if item.kind == "rating" and item.key in remote_ratings:
                keys = tracks[item.payload["album_id"]]
                scores = {key: value for key, value in remote_ratings[item.key].items() if key not in keys}
                scores.update(item.payload["scores"])
                item = replace(item, payload={**item.payload, "scores": scores})
            pending.append(item)
    for _, _, item in _removed_columns(removals or {}, album_ids, members):
        if item.key in current_keys or item.key in sent_hashes:
            continue
        digest = record_hash(item)
        key = item.payload["rater_key"]
        if remote.get(item.key) == digest or (item.key not in remote and key not in members and not key.startswith("local-")):
            acknowledged[item.key] = digest
        else:
            pending.append(item)
            sent_hashes[item.key] = digest
    return pending, acknowledged, album_ids, sent_hashes


def _save_artwork(cloud, session, reference: dict | None, *, personal: bool) -> str | None:
    if reference is None:
        return None
    digest, content_type = reference["sha256"], reference["content_type"]
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None or not content_type.startswith("image/"):
        raise CloudError("В облаке найдена некорректная ссылка на изображение.")
    suffix = mimetypes.guess_extension(content_type) or ".img"
    if content_type == "image/jpeg":
        suffix = ".jpg"
    target = COVERS_DIR / f"cloud-{digest}{suffix}"
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        data = cloud.download_artwork(session, digest, personal=personal)
        if hashlib.sha256(data).hexdigest() != digest:
            raise CloudError("Изображение в облаке повреждено.")
        COVERS_DIR.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=COVERS_DIR, delete=False) as temp:
            temporary = Path(temp.name)
        try:
            temporary.write_bytes(data)
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    return f"data/covers/{target.name}"


def _local_date(timestamp: str) -> str:
    if not timestamp:
        return ""
    date = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if date.tzinfo is not None:
        date = date.astimezone().replace(tzinfo=None)
    return date.isoformat(timespec="seconds")


def _library_records(store, status: dict, members: dict[str, str], previous: dict[str, str],
                     removals: dict | None):
    shared = {item.key: item for item in _rows(status["shared"])}
    remote = {item.key: item for item in _personal_items(status["personal"], members, shared.values())}
    remote.update(shared)
    detailed = {item.payload["album_id"] for item in remote.values() if item.kind == "rating"}
    remote = {key: item for key, item in remote.items() if item.kind != "summary" or item.item_id not in detailed}
    album_ids = _album_ids(store, remote.values())
    local = {item.key: item for item in shared_items(store, members, album_ids)}
    for _, _, item in _removed_columns(removals or {}, album_ids, members):
        local.setdefault(item.key, item)
    # Оценки старых редакций остаются в облаке. При сравнении и скачивании
    # учитываем только треки, которые попадут в итоговый список этого альбома.
    visible = {}
    for key, item in remote.items():
        if item.kind != "rating":
            continue
        album_id = item.payload["album_id"]
        if album_id not in visible:
            album_key = f"album:{album_id}"
            album = remote.get(album_key)
            existing = local.get(album_key)
            if existing and album and existing.payload.get("recommendation"):
                album = _merge_proposal(existing, album, previous)
            elif existing and (not album or _has_local_change(record_hash(existing), previous.get(album_key))):
                album = existing
            if album is None:
                visible[album_id] = set()
            else:
                excluded = set(album.payload.get("excluded_tracks") or ())
                keys = _track_keys(track["title"] for track in album.payload["tracks"])
                visible[album_id] = {k for i, k in enumerate(keys) if i not in excluded}
        scores = item.payload["scores"]
        filtered = {k: v for k, v in scores.items() if k in visible[album_id]}
        if len(filtered) != len(scores):
            remote[key] = replace(item, payload={**item.payload, "scores": filtered})
    return shared, remote, album_ids, local


def _has_local_change(local_digest: str | None, previous_digest: str | None) -> bool:
    return local_digest is not None and local_digest != previous_digest


def comparison_items(store, status: dict, members: dict[str, str], previous: dict[str, str],
                     *, removals: dict | None = None) -> list[LibraryItem]:
    _, remote, _, local = _library_records(store, status, members, previous, removals)
    albums = {item.item_id: item.payload["title"] for item in [*local.values(), *remote.values()]
              if item.kind == "album"}
    differences = []
    for key, item in remote.items():
        existing = local.get(key)
        target = _download_target(existing, item, record_hash(item), previous)
        if target is None or target is existing:
            continue
        if item.kind == "rating":
            if existing is None and not item.payload["scores"]:
                continue
            title = albums.get(item.payload["album_id"], "Альбом")
            name = members.get(item.payload["rater_key"], item.payload["name"])
            label = f"{title} · {name}"
        elif item.kind == "summary":
            label = albums.get(item.item_id, "Альбом")
        else:
            label = item.payload["title" if item.kind == "album" else "name"]
        if item.kind == "rating" and not item.payload["scores"]:
            change = "Оценка удалена в облаке"
        else:
            change = "Обновлено в облаке" if existing is not None else "Только в облаке"
        differences.append(replace(item, label=f"{label} — {change}"))
    return sorted(differences, key=lambda item: (item.label.casefold(), item.key))


def download_plan(cloud, session, store, status: dict, previous: dict[str, str], *,
                  removals: dict | None = None, progress=None):
    members = member_names(status)
    shared, remote, album_ids, local = _library_records(store, status, members, previous, removals)
    accepted = {}
    next_baseline = dict(previous)
    skipped = 0
    for key, item in remote.items():
        personal = key not in shared
        existing = local.get(key)
        digest = record_hash(item)
        target = _download_target(existing, item, digest, previous)
        if target is None:
            skipped += 1
            continue
        if not personal:
            next_baseline[key] = digest
            _remember_priorities(next_baseline, item)
        if item.kind == "rating":
            accepted[key] = item, personal
        elif target is not existing:
            accepted[key] = target, personal

    albums = {album_ids[album.id]: album for album in reversed(store.albums)}
    artists = {artist.name: artist for artist in store.artists}
    ratings_by_album = defaultdict(dict)
    for item in local.values():
        if item.kind == "rating":
            ratings_by_album[item.payload["album_id"]][item.payload["rater_key"]] = item

    total = len(accepted)
    if progress is not None and total:
        progress(0, total)
    for done, (item, personal) in enumerate(accepted.values(), 1):
        data = item.payload
        if item.kind == "artist":
            artists[item.item_id] = Artist(data["name"], data.get("genre", ""),
                _save_artwork(cloud, session, data.get("photo"), personal=personal),
                _save_artwork(cloud, session, data.get("avatar"), personal=personal))
        elif item.kind == "album":
            old = albums.get(item.item_id)
            cover = _save_artwork(cloud, session, data.get("cover"), personal=personal)
            tracks = [TrackDraft(track["title"], [ArtistDraft(name, existing=True) for name in track["artists"]])
                      for track in data["tracks"]]
            albums[item.item_id] = replace(old or Album(data["title"], id=f"cloud-{item.item_id}"),
                cloud_id=item.item_id, title=data["title"], year=data["year"], genre=data["genre"],
                region=data["region"], source_id=data.get("source_id") or (old.source_id if old else ""),
                cover_path=cover if not personal else cover or (old.cover_path if old else None),
                created_at=old.created_at if old else _local_date(data.get("created_at") or item.updated_at),
                artist_names=list(data["artists"]), tracks=tracks,
                recommendation=Recommendation.from_payload(data.get("recommendation")),
                excluded_tracks={index for index in data.get("excluded_tracks") or ()
                                 if type(index) is int and 0 <= index < len(tracks)},
                release_type=(str(data.get("release_type") or "").strip()[:80] or (old.release_type if old else "")))
        elif item.kind == "rating":
            ratings_by_album[data["album_id"]][data["rater_key"]] = item
        if progress is not None:
            progress(done, total)

    for album_id, album in albums.items():
        rating_items = list(ratings_by_album[album_id].values())
        columns = [item.payload for item in rating_items if item.payload["scores"]]
        if rating_items:
            keys = _track_keys(track.title for track in album.tracks)
            ratings = AlbumRatings(
                rater_names=[members.get(column["rater_key"], column["name"]) for column in columns],
                rater_ids=[None if column["rater_key"].startswith("local-") else column["rater_key"]
                           for column in columns],
                values=[[None if index in album.excluded_tracks else column["scores"].get(key)
                         for column in columns] for index, key in enumerate(keys)],
                rated_at=max([album.rated_at or "", *(_local_date(item.updated_at) for item in rating_items)]),
            )
            ratings = merge_rater_columns(ratings, members)
            if ratings.filled_count():
                albums[album_id] = replace(album, cloud_id=album_id, ratings=ratings,
                                           rating=ratings.album_average(), rated_at=ratings.rated_at or None)
            else:
                albums[album_id] = replace(album, ratings=None, rating=None, rated_at=None)
        elif not album.excluded_tracks and (summary := accepted.get(f"summary:{album_id}")) is not None:
            albums[album_id] = replace(album, rating=summary[0].payload["average"],
                                       rated_at=_local_date(summary[0].updated_at) or album.rated_at)
        if albums[album_id].rating is not None and albums[album_id].recommendation:
            albums[album_id] = replace(albums[album_id], recommendation=None)
        if f"album:{album_id}" in shared and not albums[album_id].cloud_id:
            albums[album_id] = replace(albums[album_id], cloud_id=album_id)
    imported_ids = {album.id: album for album in albums.values()}
    ordered = [imported_ids.pop(album.id, album) for album in store.albums]
    return list(imported_ids.values()) + ordered, list(artists.values()), next_baseline, skipped
