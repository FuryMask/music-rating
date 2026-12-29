"""Проверки восстановления, синхронизации, карточек и фоновой загрузки фото."""

import os
import sqlite3
import sys
import unittest
import zipfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtNetwork import QNetworkReply
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Run this check through checks/run.py.")
sys.path.insert(0, str(ROOT))

from app.models import Album, AlbumRatings, Artist, ArtistDraft, TrackDraft
from app.services.backfill import ArtBackfiller
from app.services.shared_library import _track_keys, comparison_items, download_plan, upload_plan
from app.store import COVERS_DIR, DB_FILE, STORE
from app.ui.pages.home_page import HomePage


APP = QApplication.instance() or QApplication([])
IMAGE = COVERS_DIR / "album.jpg"


def tearDownModule():
    STORE._conn.close()


class LibraryChecks(unittest.TestCase):
    def setUp(self):
        COVERS_DIR.mkdir(exist_ok=True)
        IMAGE.write_bytes(b"original")
        STORE.artists = [Artist("B"), Artist("A")]
        STORE.albums = [
            Album("Album", id="z", artist_names=["B", "A"], cover_path="data/covers/album.jpg",
                  tracks=[TrackDraft("Song", [ArtistDraft("B"), ArtistDraft("A")]),
                          TrackDraft("Song"), TrackDraft("Outro")],
                  rating=8.0, ratings=AlbumRatings(["Ann", "Bob"], [[7, 9], [None, None], [8, None]]),
                  excluded_tracks={1}),
            Album("Other", id="a", tracks=[TrackDraft("Song", [ArtistDraft("A")])]),
        ]
        STORE._save({"rating-removals": "{}"})

    def test_bulk_load_preserves_order_sparse_ratings_and_repeated_titles(self):
        original = STORE.albums
        queries = []
        STORE._conn.set_trace_callback(queries.append)
        try:
            STORE._load()
        finally:
            STORE._conn.set_trace_callback(None)
        self.assertLessEqual(len(queries), 7)
        self.assertEqual([a.id for a in STORE.albums], ["z", "a"])
        first, second = STORE.albums
        self.assertEqual(first.artist_names, ["B", "A"])
        self.assertEqual([[a.name for a in t.artists] for t in first.tracks], [["B", "A"], [], []])
        self.assertEqual([a.name for a in second.tracks[0].artists], ["A"])
        self.assertEqual(first.ratings.rater_names, ["Ann", "Bob"])
        self.assertEqual(first.ratings.values, original[0].ratings.values)
        self.assertEqual(first.excluded_tracks, {1})
        self.assertIsNone(second.ratings)

    def test_failed_delete_preserves_album_scores_and_artwork(self):
        album = STORE.albums[0]
        STORE._conn.execute("PRAGMA query_only = ON")
        try:
            with self.assertRaises(sqlite3.Error):
                STORE.delete_album(album)
            self.assertIs(STORE.albums[0], album)
            self.assertEqual(IMAGE.read_bytes(), b"original")
            # При несохранённой правке пути прежняя обложка нужна при перезапуске.
            album.cover_path = None
            STORE.prune_covers()
            self.assertTrue(IMAGE.exists())
        finally:
            STORE._conn.execute("PRAGMA query_only = OFF")
        STORE._load()
        self.assertEqual(STORE.albums[0].ratings.values[0], [7, 9])

    def test_delete_only_removes_matching_album_and_pending_ratings(self):
        STORE._save({"rating-removals": '{"z":[["Ann",null]],"a":[["Bob",null]]}'})
        STORE.delete_album(STORE.albums[0])
        self.assertEqual(STORE.rating_removals(), {"a": [["Bob", None]]})
        for table in ("album_artists", "album_tracks", "track_artists", "album_raters", "track_ratings"):
            self.assertIsNone(STORE._conn.execute(f"SELECT 1 FROM {table} WHERE album_id='z'").fetchone())
        STORE._load()
        self.assertEqual([a.id for a in STORE.albums], ["a"])
        self.assertEqual(STORE.albums[0].tracks[0].artists[0].name, "A")
        self.assertEqual(len(STORE.artists), 2)
        self.assertFalse(IMAGE.exists())

    def test_broken_content_does_not_replace_db_or_covers(self):
        bad = ROOT / "broken.db"
        STORE._conn.execute("VACUUM INTO ?", (str(bad),))
        with closing(sqlite3.connect(bad)) as conn:
            conn.execute("UPDATE albums SET title='Wrong', excluded_tracks='bad'")
            conn.commit()
        archive = ROOT / "broken.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.write(bad, "library.db")
            zf.writestr("covers/album.jpg", b"unwanted")
        before = STORE.albums
        for path in (bad, archive):
            self.assertIsNotNone(STORE.import_library(path))
            self.assertIs(STORE.albums, before)
            self.assertEqual(IMAGE.read_bytes(), b"original")
            self.assertEqual(STORE._conn.execute("SELECT title FROM albums WHERE id='z'").fetchone(), ("Album",))

    def test_rollback_on_locked_database_and_retry(self):
        archive = STORE.export_library(ROOT / "restore.zip")
        IMAGE.write_bytes(b"modified")
        STORE.albums[0].title = "Current"
        STORE._save({})
        real_replace = os.replace

        def locked(src, dst):
            if dst == DB_FILE:
                raise PermissionError
            return real_replace(src, dst)

        with patch("app.store.os.replace", side_effect=locked):
            self.assertIsNotNone(STORE.import_library(archive))
        self.assertEqual(IMAGE.read_bytes(), b"modified")
        self.assertEqual(STORE.albums[0].title, "Current")
        self.assertEqual(STORE._conn.execute("SELECT title FROM albums WHERE id='z'").fetchone(), ("Current",))
        with patch("app.store.zipfile.ZipFile", wraps=zipfile.ZipFile) as opened:
            self.assertIsNone(STORE.import_library(archive))
            self.assertEqual(opened.call_count, 1)
        self.assertEqual(IMAGE.read_bytes(), b"original")
        self.assertEqual(STORE.albums[0].title, "Album")
        self.assertEqual(STORE.albums[0].excluded_tracks, {1})

    def test_export_failure_preserves_previous_copy(self):
        archive = STORE.export_library(ROOT / "backup")
        previous = archive.read_bytes()
        with patch.object(zipfile.ZipFile, "write", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                STORE.export_library(archive)
        self.assertEqual(archive.read_bytes(), previous)
        with self.assertRaises(OSError):
            STORE.export_library(DB_FILE)

    def test_hidden_scores_do_not_repeat_sync_or_hide_actual_edits(self):
        status = {"shared": [], "personal": [], "members": []}
        status["shared"] = [item.record() for item in upload_plan(STORE, status, {})[0]]
        scores = next(item["payload"]["scores"] for item in status["shared"]
                      if item["kind"] == "rating" and item["payload"]["name"] == "Ann")
        first, skipped, _, old = _track_keys(["Song", "Song", "Outro", "Former"])
        scores.update({skipped: 3, old: 4})
        receiver = SimpleNamespace(artists=[], albums=[], resolve=STORE.resolve)
        cloud = Mock()
        cloud.download_artwork.return_value = IMAGE.read_bytes()
        receiver.albums, receiver.artists, previous, _ = download_plan(cloud, None, receiver, status, {})
        album = next(a for a in receiver.albums if a.title == "Album")
        self.assertEqual(album.ratings.values, [[7, 9], [None, None], [8, None]])
        self.assertEqual(comparison_items(receiver, status, {}, previous), [])
        self.assertEqual(upload_plan(receiver, status, previous)[0], [])
        scores[first] = 10
        self.assertEqual(len(comparison_items(receiver, status, {}, previous)), 1)
        album.ratings.values[0][0] = 6
        self.assertEqual(comparison_items(receiver, status, {}, previous), [])
        pending = upload_plan(receiver, status, previous)[0]
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].payload["scores"][old], 4)
        self.assertEqual(pending[0].payload["scores"][first], 6)

    def test_home_cards_follow_new_objects_even_with_unchanged_labels(self):
        page = HomePage()
        self.addCleanup(page.deleteLater)
        page.refresh()
        old_card = page.section_rated.cards()[0]
        page.refresh()
        self.assertIs(page.section_rated.cards()[0], old_card)
        STORE.albums[0] = replace(STORE.albums[0], genre="New")
        STORE.artists[-1] = replace(STORE.artists[-1])
        page.refresh()
        self.assertIs(page.section_rated.cards()[0].album, STORE.albums[0])
        self.assertIs(page.section_artists.cards()[0].artist, STORE.artists[-1])

    def test_photo_updates_do_not_rewrite_the_library(self):
        trace = []
        STORE._conn.set_trace_callback(trace.append)
        try:
            artist = STORE.artists[0]
            self.assertEqual(STORE.artist_avatar_path(artist), "data/covers/album.jpg")
            STORE.update_artist_photo(artist, "data/covers/new.jpg")
        finally:
            STORE._conn.set_trace_callback(None)
        self.assertFalse(any("DELETE" in sql or "INSERT" in sql for sql in trace))
        STORE._load()
        self.assertEqual(STORE.artists[0].photo_path, "data/covers/new.jpg")
        self.assertEqual(STORE.artists[0].avatar_path, "data/covers/album.jpg")

    def test_late_photo_cannot_override_user_choice(self):
        worker = ArtBackfiller()
        self.addCleanup(worker.deleteLater)
        artist = STORE.artists[0]
        reply = Mock()
        reply.error.return_value = QNetworkReply.NetworkError.NoError
        reply.readAll.return_value = b'{"data":[]}'
        worker._artist_search_done(reply, artist, artist.name)
        reply.deleteLater.assert_called_once()
        artist.photo_path = "user.jpg"
        with patch("app.services.backfill.save_image_bytes") as save:
            worker._download_done(reply, artist, artist.name)
            save.assert_not_called()
        self.assertEqual(artist.photo_path, "user.jpg")


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
