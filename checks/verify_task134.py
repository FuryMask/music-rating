"""Профили, совместимость и личные итоги. Запуск через checks/run.py 134."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QProgressBar

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Запустите через checks/run.py 134.")
sys.path.insert(0, str(ROOT))

from app.models import Album, AlbumDraft, AlbumRatings, ArtistDraft, Recommendation, TrackDraft
from app.services.annual_recap import participant_years
from app.services.cloud_library import CloudSession
from app.services.member_profiles import member_profiles
from app.store import STORE
from app.theme import apply_theme
from app.ui.main_window import MainWindow
from app.ui.pages.annual_recap import PERSONAL_STATS, PERSONAL_TOPS, STEPS
from app.ui.widgets.album_card import AlbumCard

MEMBERS = {"a": "Анна", "b": "Иван", "c": "Яна"}


class MemberTests(unittest.TestCase):
    def test_identity(self):
        members = {**MEMBERS, "d": " иВАН "}
        legacy = Album("Архив", id="1", ratings=AlbumRatings(["Иван", "АННА"], [[9, 0]]))
        linked = Album("Новый", id="2", ratings=AlbumRatings(
            ["Старое имя", "Анна", "Иван", "Анна"], [[8, 11, 3, 5]], rater_ids=["b", "a", "missing", None]))
        proposal = Album("В очереди", id="3", ratings=legacy.ratings,
                         recommendation=Recommendation("a", "Анна", {"a": 5}))
        profiles = member_profiles(members, {"a": "photo"}, [legacy, linked, proposal])
        self.assertEqual(profiles["a"].avatar, "photo")
        self.assertEqual(profiles["a"].scores, {("1", 0): 0, ("2", 0): 11})
        self.assertEqual(profiles["a"].albums[1][1], 10)
        self.assertEqual(profiles["b"].scores, {("2", 0): 8})
        self.assertFalse(profiles["d"].albums)
        self.assertEqual(linked.ratings.values, [[8, 11, 3, 5]])

    def test_common_tracks(self):
        album = Album("Релиз", id="1", ratings=AlbumRatings(
            ["Анна", "Иван"], [[0, 11], [8, 8], [11, None], [0, 11]], rater_ids=["a", "b"]),
            excluded_tracks={3})
        another = Album("Релиз", id="2", ratings=AlbumRatings(["Яна"], [[8]], rater_ids=["c"]))
        profiles = member_profiles(MEMBERS, {}, [album, another])
        a, b, c = (profiles[i] for i in "abc")
        self.assertEqual(a.compatibility(b), (50, 2))
        self.assertEqual(b.compatibility(a), (50, 2))
        self.assertEqual(c.compatibility(a), (None, 0))
        self.assertEqual(len(a.scores), 3)
        self.assertEqual(len(b.scores), 2)

    def test_personal_years(self):
        record = {"participants": ["Иван", "Анна"], "participant_ids": ["b", "a"], "ratings": [[0, None]]}
        records = {2025: [record], 2024: [{**record, "participant_ids": [], "ratings": [[None, 11]]}]}
        self.assertEqual(participant_years(records, "b", "Новое имя"), (2025,))
        self.assertEqual(participant_years(records, "a", "Анна"), (2024,))
        self.assertEqual(participant_years(records, "c", "Иван"), ())
        self.assertEqual(participant_years(records, "a", ""), ())


class MemberUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app, "Dark")

    def setUp(self):
        STORE.apply_cloud_library([], [], {})
        artist = ArtistDraft("Группа")
        self.album = STORE.add_album(AlbumDraft("Север", year="2025", artists=[artist], tracks=[
            TrackDraft("Один", [artist]), TrackDraft("Два", [artist]), TrackDraft("Три", [artist])]))
        STORE.rate_album(self.album, ["Анна", "Иван"], [[0, 11], [10, 10], [9, None]], rater_ids=["a", "b"])
        self.album.rated_at = "2025-11-15T10:00:00"
        mock = patch.object(MainWindow, "_start_art_backfill")
        mock.start()
        self.addCleanup(mock.stop)
        self.win = win = MainWindow()
        self.addCleanup(win.close)
        self.cloud = win._cloud_upload
        self.cloud._session = CloudSession("a", "dummy", display_name="Анна")
        self.cloud._set_members(dict(MEMBERS))
        win.resize(900, 600)
        win.show()
        self.nav = win.sidebar._destinations["members"]
        self.nav.click()
        self.page = win.member_page
        self.directory = win.members_page

    def test_album_and_history(self):
        self.assertEqual(set(self.directory.tiles), set(MEMBERS))
        self.assertIs(self.win.pages.currentWidget(), self.directory)
        self.directory.tiles["b"].click()
        self.assertTrue(self.nav.isChecked())
        self.assertEqual(self.page.user_id, "b")
        self.assertIn("треков · 2", self.page.counts.text())
        card, = self.page.findChildren(AlbumCard)
        self.assertEqual(card.rating.text(), "10.0")
        self.assertNotEqual(card.rating.text(), self.album.rating_text)
        card.clicked.emit(card.album)
        self.assertIs(self.win.album_page.album, self.album)
        self.assertTrue(self.nav.isChecked())
        self.win.album_page.btn_back.click()
        self.assertIs(self.win.pages.currentWidget(), self.page)
        self.page.btn_back.click()
        self.assertIs(self.win.pages.currentWidget(), self.directory)
        self.directory.btn_back.click()
        self.assertIs(self.win.pages.currentWidget(), self.win.home_page)

    def test_recap_and_account(self):
        self.directory.tiles["b"].click()
        self.page.tabs.button(self.page.STATS).click()
        self.assertEqual(self.page.years, (2025,))
        self.assertEqual(STORE.user_stats("b", "Иван").favorite_album, ("Север", 10))
        year = next(b for b in self.page.findChildren(QPushButton) if b.text() == "2025")
        year.click()
        overlay = self.win._annual_recap
        self.assertTrue(overlay.isVisible())
        self.assertEqual(overlay.member_name, "Иван")
        self.assertEqual(overlay.recap.personal.track_count, 2)
        self.assertEqual(STEPS[overlay._step], (PERSONAL_STATS, 0))
        self.assertTrue(overlay.stage.isVisible())
        self.assertEqual(self.cloud.catalog_session().user_id, "a")
        QTest.qWait(420)
        overlay.grains[PERSONAL_TOPS].click()
        QTest.qWait(640)
        self.assertTrue(any(label.text().startswith("Оценка участника") for label in overlay.stage.findChildren(QLabel)))
        overlay.close_button.click()
        self.assertIs(self.win.pages.currentWidget(), self.page)
        self.assertEqual(self.page.tabs.checkedId(), self.page.STATS)
        self.page.btn_back.click()
        self.win._open_recap_year(2025)
        self.assertEqual(overlay.member_name, "")
        self.assertEqual(overlay._step, 0)
        self.assertEqual(overlay.recap.personal.track_count, 3)
        overlay.close_button.click()
        self.assertIs(self.win.pages.currentWidget(), self.win.home_page)

    def test_refresh_and_empty_member(self):
        self.directory.tiles["c"].click()
        self.assertEqual(self.page.years, ())
        self.assertFalse(self.page.findChildren(AlbumCard))
        self.page.tabs.button(self.page.STATS).click()
        self.cloud._set_annual_recaps({2025: [{
            "participants": ["Яна"], "participant_ids": ["c"], "ratings": [[8]],
            "tracks": ["Архивный трек"], "title": "Из архива", "artists": ["Группа"],
        }]})
        self.assertEqual(self.page.years, (2025,))
        self.cloud._set_members({**MEMBERS, "c": "Новое имя"})
        self.assertEqual(self.page.name.text(), "Новое имя")
        self.assertEqual(self.page.tabs.checkedId(), self.page.STATS)
        self.cloud._set_members({"a": "Анна"})
        self.assertIs(self.win.pages.currentWidget(), self.directory)
        self.assertEqual(set(self.directory.tiles), {"a"})
        self.cloud._save_session(None)
        self.assertFalse(self.directory.tiles)

    def test_download_updates_current_profile(self):
        self.directory.tiles["b"].click()
        self.page.tabs.button(self.page.STATS).click()
        self.assertEqual(len(self.page.members["b"].scores), 2)
        replacement = Album("Обновлённый альбом", id=self.album.id, artist_names=["Группа"],
                            tracks=[TrackDraft("Трек")], rated_at="2025-03-05T00:00:00",
                            ratings=AlbumRatings(["Иван"], [[7.5]], rater_ids=["b"]))
        STORE.apply_cloud_library([replacement], [], {})
        with patch.object(self.win, "_recap_records", wraps=self.win._recap_records) as read:
            self.cloud.library_downloaded.emit(0)
            read.assert_called_once_with()
        self.assertEqual(self.page.tabs.checkedId(), self.page.STATS)
        self.assertEqual(self.page.members["b"].scores, {(replacement.id, 0): 7.5})
        self.assertEqual(STORE.user_stats("b", "Иван").favorite_artist, ("Группа", 7.5))
        self.page.tabs.button(self.page.ALBUMS).click()
        self.assertIs(self.page.members["b"].albums[0][0], replacement)

    def test_long_name_and_access(self):
        name = "ОченьДлинноеИмяУчастника" * 2
        self.cloud._set_members({**MEMBERS, "b": name})
        QTest.qWait(550)
        QTest.mouseClick(self.directory.tiles["b"], Qt.MouseButton.LeftButton)
        QTest.qWait(550)
        self.assertEqual(self.page.name.toolTip(), name)
        self.assertIn("…", self.page.name.text())
        self.assertFalse(self.page.avatar.pixmap().isNull())
        self.assertTrue(self.win.sidebar.version_label.isVisible())
        self.page.tabs.button(self.page.STATS).click()
        self.page.recap_requested.emit(2025)
        QTest.qWait(400)
        self.assertTrue(self.win._annual_recap.close_button.isVisible())
        self.cloud._set_members({"a": "Анна"})
        self.assertFalse(self.win._annual_recap.isVisible())
        self.assertIs(self.win.pages.currentWidget(), self.directory)

    def test_compatibility_and_back(self):
        self.directory.tiles["b"].click()
        self.page.tabs.button(self.page.COMPATIBILITY).click()
        bars = self.page.findChildren(QProgressBar, "compatibilityBar")
        self.assertEqual([bar.value() for bar in bars], [50])
        self.assertIn("Нет общих оценённых треков", [l.text() for l in self.page.findChildren(QLabel)])
        self.win.sidebar._destinations["albums"].click()
        self.win._go_back()
        self.assertEqual(self.page.tabs.checkedId(), self.page.COMPATIBILITY)
        QTest.keyClick(self.page, Qt.Key.Key_Escape)
        self.assertIs(self.win.pages.currentWidget(), self.directory)
        self.assertTrue(self.nav.isChecked())


if __name__ == "__main__":
    unittest.main(argv=[__file__])
