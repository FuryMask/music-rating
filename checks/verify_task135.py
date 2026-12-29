"""Альбомы, исполнители и частота трековых оценок в профилях. checks/run.py 135."""

import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Запустите через checks/run.py 135.")
sys.path.insert(0, str(ROOT))

from app.models import Album, AlbumRatings, ArtistDraft, TrackDraft
from app.services.updates import ReleaseNews
from app.store import STORE


def release(title, scores, authors, kind="Альбом", *, date="2025-01-01", excluded=()):
    return Album(title, id=title, artist_names=authors, release_type=kind, rated_at=date,
                 tracks=[TrackDraft(str(i), [ArtistDraft("Гость")]) for i in range(len(scores))],
                 ratings=AlbumRatings(["Прежнее имя", "Другой"], [[s, 1] for s in scores],
                                      rater_ids=["me", "other"]),
                 excluded_tracks=set(excluded))


class ProfileStatistics(unittest.TestCase):
    def stats(self, *albums):
        STORE.albums = list(albums)
        return STORE.user_stats("me", "Новое имя")

    def test_singles_do_not_win_or_lose(self):
        stats = self.stats(release("Over", [11], ["Только сингл"], "Сингл"),
                           release("Другой сингл", [0], ["Только сингл"], " SINGLE "),
                           release("Первый EP", [7, 9], ["Дуэт", "Автор"], "EP"),
                           release("Пластинка", [5], ["Группа"]))
        self.assertEqual(stats.favorite_album, ("Первый EP", 8))
        self.assertEqual(stats.least_favorite_album, ("Пластинка", 5))
        self.assertEqual(stats.favorite_artist, ("Автор", 8))
        self.assertEqual(stats.least_favorite_artist, ("Группа", 5))
        self.assertEqual(stats.track_count, 5)

    def test_each_album_counts_once_per_credit(self):
        stats = self.stats(release("Длинный", [10] * 20, ["Группа", "ГРУППА", "Соавтор"]),
                           release("Короткий", [2], ["группа"]),
                           release("Другой", [7], ["Соло"]))
        self.assertEqual(stats.favorite_artist, ("Соавтор", 10))
        self.assertEqual(stats.least_favorite_artist, ("Группа", 6))
        self.assertNotEqual(stats.favorite_artist[0], "Гость")

    def test_only_singles(self):
        stats = self.stats(release("Сингл", [10, 10, 11], ["Исполнитель"], "single"))
        self.assertIsNone(stats.favorite_artist)
        self.assertIsNone(stats.least_favorite_artist)
        self.assertIsNone(stats.favorite_album)
        self.assertIsNone(stats.least_favorite_album)
        self.assertEqual((stats.favorite_rating, stats.favorite_rating_count, stats.track_count), (10, 2, 3))

    def test_track_frequencies_do_not_cap_or_fill_blanks(self):
        stats = self.stats(release("Запись", [0, 0, 10, 11, 11, None, 10, 0], ["Автор"], excluded=[6]))
        self.assertEqual((stats.favorite_rating, stats.favorite_rating_count, stats.track_count), (0, 3, 6))
        stats = self.stats(release("Поровну", [10, 10, 11, 11], ["Автор"]))
        self.assertEqual((stats.favorite_rating, stats.favorite_rating_count), (11, 2))
        self.assertEqual(stats.favorite_artist, ("Автор", 10))

    def test_album_without_authors_does_not_get_a_guest(self):
        stats = self.stats(release("Без автора", [9], [], ""))
        self.assertEqual(stats.favorite_album, ("Без автора", 9))
        self.assertIsNone(stats.favorite_artist)

    def test_news_order(self):
        entries = ReleaseNews("1.1.8").next_page()
        self.assertEqual([version for version, _ in entries], ["1.1.8", "1.1.7", "1.1.6"])
        self.assertIn("Участники", entries[0][1])
        self.assertIn("Стоит оценить", entries[1][1])
        self.assertIn("мини-проигрывателя", entries[1][1])


if __name__ == "__main__":
    unittest.main(argv=[__file__])
