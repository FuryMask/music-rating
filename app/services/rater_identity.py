"""Сопоставление прежних имён с зарегистрированным участником."""

from dataclasses import replace

from app.models import AlbumRatings

_VOLODYA_NAMES = {"chikoma", "володя"}


def volodya_id(members: dict[str, str]) -> str | None:
    matching = [user_id for user_id, name in members.items()
                if name.strip().casefold() == "володя"]
    return matching[0] if len(matching) == 1 else None


def resolve_rater(name: str, user_id: str | None, members: dict[str, str]) -> str | None:
    if user_id:
        return user_id
    if name.strip().casefold() in _VOLODYA_NAMES:
        return volodya_id(members)
    return None


def merge_rater_columns(ratings: AlbumRatings, members: dict[str, str]) -> AlbumRatings:
    groups: dict[str | int, list[int]] = {}
    names: dict[str | int, str] = {}
    for index, name in enumerate(ratings.rater_names):
        user_id = resolve_rater(name, ratings.rater_id(index), members)
        key = user_id or index
        groups.setdefault(key, []).append(index)
        names.setdefault(key, members.get(user_id, name))
    priorities = [
        sorted(columns, key=lambda index: ratings.rater_id(index) is None)
        for columns in groups.values()
    ]
    return replace(
        ratings, rater_names=[names[key] for key in groups],
        rater_ids=[key if isinstance(key, str) else None for key in groups],
        values=[[next((row[index] for index in columns if row[index] is not None), None)
                 for columns in priorities] for row in ratings.values],
    )
