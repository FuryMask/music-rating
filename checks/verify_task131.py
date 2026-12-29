"""Предложения, ввод и обмен приоритетами. Запуск через checks/run.py 131."""

import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Запустите через checks/run.py 131.")
sys.path.insert(0, str(ROOT))

from app.models import AlbumDraft, ArtistDraft, Recommendation, TrackDraft
from app.services.cloud_library import CloudSession
from app.services.shared_library import BASELINE, baseline, comparison_items, download_plan, upload_plan
from app.store import SCHEMA, STORE, MusicStore
from app.theme import apply_theme
from app.ui.main_window import MainWindow
from app.ui.widgets.album_card import AlbumCard

ANNA = "00000000-0000-0000-0000-000000000001"
IVAN = "00000000-0000-0000-0000-000000000002"
MEMBERS = {ANNA: "Анна", IVAN: "Иван"}


def draft(title="Очередь"):
    return AlbumDraft(title, year="2025", artists=[ArtistDraft("Север")], tracks=[TrackDraft("Горизонт")])


def proposal(number=1):
    return Recommendation(ANNA, "Анна", {ANNA: number})


class ProposalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app, "Dark")

    def setUp(self):
        STORE.apply_cloud_library([], [], {BASELINE: "{}"})
        self.cloud = {"personal": [], "shared": [],
                      "members": [{"id": key, "name": name} for key, name in MEMBERS.items()]}

    def open_window(self):
        mock = patch.object(MainWindow, "_start_art_backfill")
        mock.start()
        self.addCleanup(mock.stop)
        win = MainWindow()
        self.addCleanup(win.close)
        win._cloud_upload._session = CloudSession(ANNA, "test", display_name="Анна")
        win._cloud_upload._set_members(MEMBERS)
        win.resize(900, 600)
        win.show()
        win.sidebar._destinations["suggestions"].click()
        return win

    def test_create_and_reset(self):
        win = self.open_window()
        page = win.list_page
        self.assertTrue(page.btn_suggest.isVisible())
        self.assertEqual(page.lbl_title.text(), "Стоит оценить")
        page.btn_suggest.click()
        win._choice_overlay.btn_manual.click()
        wizard = win._overlay
        self.assertTrue(wizard.input_priority.isVisible())
        self.assertEqual(wizard.input_priority.placeholderText(), "например, 1")
        wizard.input_title.setText("Очередь")
        wizard.input_year.setText("2025")
        for value in ("", "0", "00", "-1", "1.5", "100", "а"):
            wizard.input_priority.setText(value)
            self.assertFalse(wizard.btn_next.isEnabled(), value)
        wizard._create_album()
        self.assertFalse(STORE.albums)
        for value in ("99", "1"):
            wizard.input_priority.setText(value)
            self.assertTrue(wizard.btn_next.isEnabled())
        wizard.draft.artists = draft().artists
        wizard.draft.tracks = draft().tracks
        wizard.go_to_step(2)
        wizard.btn_next.click()
        self.assertEqual(STORE.albums[0].recommendation, proposal())
        self.assertEqual(len(page._rows), 1)
        self.assertIsNone(win._after_create_overlay)
        win.sidebar.btn_add.click()
        win._choice_overlay.btn_manual.click()
        self.assertTrue(wizard.priority_field.isHidden())
        wizard.draft = draft("Обычный")
        wizard._create_album()
        self.assertIsNone(STORE.albums[-1].recommendation)
        self.assertTrue(win._after_create_overlay.isVisible())

    def test_import_uses_same_wizard(self):
        win = self.open_window()
        win.list_page.btn_suggest.click()
        data = SimpleNamespace(artist_names=["Север"], album_id="spotify:demo",
                               year="2025", genre="", cover_url=None, photos={},
                               tracks=[SimpleNamespace(title="Интро", artists=["Север"])], title="Ночь")
        win._choice_overlay.hide()
        win._choice_overlay.album_loaded.emit(data)
        wizard = win._overlay
        self.assertFalse(wizard.btn_next.isEnabled())
        wizard.input_priority.setText("33")
        self.assertTrue(wizard.btn_next.isEnabled())
        wizard._create_album()
        self.assertEqual(STORE.albums[0].recommendation, proposal(33))
        self.assertIsNone(win._after_create_overlay)
        win._open_edit_album(STORE.albums[0])
        self.assertTrue(wizard.priority_field.isHidden())
        wizard.input_title.setText("Утро")
        wizard._create_album()
        self.assertEqual(STORE.albums[0].recommendation, proposal(33))
        self.assertEqual(STORE.albums[0].title, "Утро")

    def test_views_order_vote_and_rate(self):
        album = STORE.add_album(draft(), recommendation=proposal(3))
        STORE.add_album(draft("Второй"), recommendation=proposal(5))
        regular = STORE.add_album(draft("Обычный"))
        regular.tracks[0].title = "Другой"
        win = self.open_window()
        page = win.list_page
        self.assertEqual([row.item.title for row in page._rows], ["Очередь", "Второй"])
        self.assertNotIn("rating", page.filters.fields)
        self.assertIn("3", page._rows[0].card.rating.text())
        self.assertEqual(STORE.artist_albums("Север"), [regular])
        self.assertEqual(STORE.artist_discographies()["север"], [regular])
        self.assertFalse(any(card.album is album for card in win.home_page.findChildren(AlbumCard)))
        for text in ("Очередь", "Горизонт"):
            win.search_panel.update_for(text)
            self.assertIs(win.search_panel._layout.itemAt(0).widget(), win.search_panel.lbl_empty)
        for mode in ("albums", "unrated", "rated", "recent"):
            page.show_mode(mode)
            self.assertNotIn(album, [row.item for row in page._rows])
            self.assertTrue(page.btn_suggest.isHidden())
        page.show_mode("suggestions")
        win.open_album(album)
        detail = win.album_page
        self.assertTrue(detail.table_tabs.isVisible())
        self.assertIn("Анна", detail.lbl_not_rated.text())
        detail.btn_priorities.click()
        self.assertFalse(detail.tracks_area.isVisible())
        self.assertTrue(detail.priority_area.isVisible())
        self.assertTrue({ANNA, IVAN, "стёпа", "илюха"} <= detail.priority_inputs.keys())
        self.assertEqual(detail.priority_inputs[ANNA].text(), "3")
        cell = detail.priority_inputs[IVAN]
        QTest.keyClicks(cell, "10")
        QTest.keyClick(cell, Qt.Key.Key_Return)
        self.assertEqual(album.recommendation.average, 6.5)
        self.assertIn("6.5", detail.lbl_rating.text())
        detail.btn_tracks.click()
        win.close_album()
        self.assertEqual([row.item.title for row in page._rows], ["Второй", "Очередь"])
        page.filters.sort.setCurrentIndex(page.filters.sort.findData("descending"))
        self.assertIs(page._rows[0].item, album)
        self.assertIn("6.5", page._rows[0].card.rating.text())
        win.open_album(album)
        STORE.rate_album(album, ["Анна"], [[0.0]], rater_ids=[ANNA], track_removals=True)
        win._on_album_rated(album)
        self.assertTrue(detail.table_tabs.isHidden())
        self.assertTrue(detail.tracks_area.isVisible())
        win.close_album()
        self.assertNotIn(album, [row.item for row in page._rows])
        for mode in ("albums", "recent", "rated"):
            page.show_mode(mode)
            self.assertIn(album, [row.item for row in page._rows])
        self.assertIn(album, STORE.artist_albums("Север"))

    def test_upgrade_ordinary_library(self):
        path = ROOT / "legacy.db"
        connection = sqlite3.connect(path)
        connection.executescript(SCHEMA)
        connection.execute("INSERT INTO albums (id, position, title) VALUES ('old', 0, 'Архив')")
        connection.commit()
        connection.close()
        with patch("app.store.DB_FILE", path):
            upgraded = MusicStore()
        self.addCleanup(upgraded._conn.close)
        self.assertEqual([a.title for a in upgraded.library_albums()], ["Архив"])
        upgraded.add_album(draft(), recommendation=proposal())
        upgraded._load(validating=True)
        self.assertEqual([a.title for a in upgraded.library_albums()], ["Архив"])
        self.assertEqual(upgraded.albums[-1].recommendation, proposal())

    def test_failed_write_does_not_create_proposal(self):
        with patch.object(STORE, "_save", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                STORE.add_album(draft(), save_imported_artists=True, recommendation=proposal())
        self.assertEqual(STORE.albums, [])
        self.assertEqual(STORE.artists, [])

    def test_sqlite_and_rating_rollback(self):
        album = STORE.add_album(draft(), recommendation=proposal(99))
        for bad in (0, 100, -1, 1.5, True, "2", None):
            with self.assertRaises(ValueError):
                STORE.set_priority(album, ANNA, bad)
        STORE.set_priority(album, IVAN, 1)
        STORE._load(validating=True)
        album = STORE.albums[0]
        self.assertEqual(album.recommendation.average, 50)
        STORE.set_priority(album, IVAN, None)
        STORE.rate_album(album, ["Анна"], [[None]], track_removals=True)
        self.assertEqual(album.recommendation, proposal(99))
        with patch.object(STORE, "_save", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                STORE.rate_album(album, ["Анна"], [[8]])
        self.assertEqual(album.recommendation, proposal(99))
        self.assertIsNone(album.rating)
        STORE.rate_album(album, ["Анна"], [[8]])
        STORE._load(validating=True)
        self.assertIsNone(STORE.albums[0].recommendation)
        self.assertEqual(STORE.albums[0].rating, 8)

    def upload(self, store):
        items, receipts, ids, sent = upload_plan(store, self.cloud, baseline(store))
        rows = {(row["kind"], row["item_id"]): row for row in self.cloud["shared"]}
        rows.update({(item.kind, item.item_id): item.record() for item in items})
        self.cloud["shared"] = list(rows.values())
        store.record_cloud_upload(BASELINE, json.dumps({**baseline(store), **receipts, **sent}), ids)
        return items

    def download(self, store):
        albums, artists, receipts, skipped = download_plan(None, None, store, self.cloud, baseline(store))
        self.assertEqual(skipped, 0)
        store.apply_cloud_library(albums, artists, {BASELINE: json.dumps(receipts)})
        store._load(validating=True)
        return store.albums[0]

    def test_sync_two_libraries(self):
        with patch("app.store.DB_FILE", ROOT / "second.db"):
            other = MusicStore()
        self.addCleanup(other._conn.close)
        first = STORE.add_album(draft(), recommendation=proposal(8))
        self.upload(STORE)
        second = self.download(other)
        self.assertEqual(second.recommendation, proposal(8))
        STORE.set_priority(first, ANNA, 2)
        other.set_priority(second, IVAN, 5)
        self.upload(STORE)
        self.upload(other)
        first = self.download(STORE)
        self.assertEqual(first.recommendation.priorities, {ANNA: 2, IVAN: 5})
        self.assertEqual(len(comparison_items(other, self.cloud, MEMBERS, baseline(other))), 1)
        second = self.download(other)
        self.assertEqual(first.recommendation, second.recommendation)
        self.assertEqual(self.upload(other), [])
        STORE.set_priority(first, ANNA, 1)
        other.set_priority(second, IVAN, 10)
        self.upload(STORE)
        second = self.download(other)
        self.assertEqual(second.recommendation.priorities, {ANNA: 1, IVAN: 10})
        self.upload(other)
        self.assertEqual(self.download(STORE).recommendation.average, 5.5)
        STORE.set_priority(STORE.albums[0], ANNA, 99)
        other.set_priority(second, IVAN, None)
        updated = draft("Новое название")
        updated.tracks = [TrackDraft("Новый трек")]
        other.update_album(second, updated)
        self.upload(other)
        self.upload(STORE)
        first = self.download(STORE)
        self.assertEqual(first.title, "Новое название")
        self.assertEqual(first.recommendation.priorities, {ANNA: 99})
        STORE.set_priority(first, ANNA, 8)
        updated.tracks = [TrackDraft("Новый трек"), TrackDraft("Второй трек")]
        other.update_album(second, updated)
        other.rate_album(second, ["Иван"], [[None], [9]], rater_ids=[IVAN], track_removals=True)
        self.upload(other)
        self.assertEqual(self.upload(STORE), [])
        first = self.download(STORE)
        self.assertIsNone(first.recommendation)
        self.assertEqual(first.rating, 9)
        self.assertEqual(len(STORE.library_albums()), 1)
        self.assertEqual(comparison_items(STORE, self.cloud, MEMBERS, baseline(STORE)), [])


if __name__ == "__main__":
    unittest.main(argv=[__file__])
