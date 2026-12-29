"""Профили участников общей медиатеки и сравнение их оценок."""

from collections import Counter
from dataclasses import dataclass, field

from app.models import Album, AlbumRatings


@dataclass
class MemberProfile:
    user_id: str
    name: str
    legacy_name: str
    avatar: str = ""
    albums: list[tuple[Album, float]] = field(default_factory=list)
    scores: dict[tuple[str, int], float] = field(default_factory=dict)

    def compatibility(self, other: "MemberProfile") -> tuple[int | None, int]:
        """Процент близости на шкале 0–11 и число общих треков."""
        common = self.scores.keys() & other.scores.keys()
        if not common:
            return None, 0
        distance = sum(abs(self.scores[key] - other.scores[key]) for key in common)
        return round(100 * (1 - distance / (11 * len(common)))), len(common)


def member_profiles(members: dict[str, str], avatars: dict[str, str],
                    albums: list[Album]) -> dict[str, MemberProfile]:
    # Старые записи без ID можно отнести только к однозначному имени.
    counts = Counter(name.strip().casefold() for name in members.values())
    profiles = {}
    for user_id, name in sorted(members.items(), key=lambda item: item[1].casefold()):
        legacy_name = name if counts[name.strip().casefold()] == 1 else ""
        profiles[user_id] = MemberProfile(user_id, name, legacy_name, avatars.get(user_id, ""))

    ordered = sorted(albums, key=lambda a: a.rated_at or "", reverse=True)
    for album in sorted(ordered, key=lambda a: a.pinned_last):
        if album.ratings is None or album.recommendation:
            continue
        for profile in profiles.values():
            scores = album.member_scores(profile.user_id, profile.legacy_name)
            if scores:
                average = min(AlbumRatings.AVERAGE_CAP, round(sum(scores.values()) / len(scores), 1))
                profile.albums.append((album, average))
                profile.scores.update({(album.id, index): value for index, value in scores.items()})
    return profiles
