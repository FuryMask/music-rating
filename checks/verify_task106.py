"""Проверки фильтров полных списков через checks/run.py 106."""

import os
from pathlib import Path
import sys
import unittest

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Запустите через checks/run.py 106.")
sys.path.insert(0, str(ROOT))

from app.models import Album, Artist, ArtistDraft, TrackDraft
from app.store import STORE
from app.theme import apply_theme
from app.ui.main_window import MainWindow
from app.ui.widgets.album_card import AlbumCard
from app.ui.widgets.artist_card import ArtistCard


class CollectionFiltersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app, "Dark")

    def setUp(self):
        STORE.artists = [Artist("Луна"), Artist("Север", "Поп"), Artist("Гость")]
        STORE.albums = [
            Album("Ночь", id="a", year="2025", genre="Рок", release_type="album",
                  artist_names=["Луна", "Север", "север"], rating=9.0, region="WW",
                  created_at="2025-01", rated_at="2026-03",
                  tracks=[TrackDraft("Интро", [ArtistDraft("Гость")])]),
            Album("День", id="b", year="2026", genre="рок", artist_names=["Север"],
                  rating=0.0, release_type="EP", created_at="2026-03", rated_at="2026-02"),
            Album("Утро", id="c", genre="", rating=None, created_at="2026-02"),
        ]
        self.win = MainWindow()
        self.addCleanup(self.win.close)
        self.win.resize(900, 600)
        self.win.show()
        self.page = self.win.list_page
        self.filters = self.page.filters

    def choose(self, key, value):
        combo = self.filters.sort if key == "sort" else self.filters.fields[key]
        index = combo.findData(value)
        self.assertGreaterEqual(index, 0, (key, value))
        combo.setCurrentIndex(index)

    def shown(self):
        found = []
        for i in range(self.page.grid.count()):
            card = self.page.grid.itemAt(i).widget()
            if isinstance(card, AlbumCard):
                found.append(card.album.title)
            elif isinstance(card, ArtistCard):
                found.append(card.artist.name)
        return found

    def test_album_filters_and_navigation(self):
        self.win.sidebar._destinations["albums"].click()
        self.filters.toggle.click()
        self.assertEqual(self.shown(), ["День", "Утро", "Ночь"])
        self.assertEqual(self.filters.fields["genre"].count(), 3)
        self.choose("sort", "low")
        self.assertEqual(self.shown(), ["День", "Ночь", "Утро"])
        self.choose("rating", "rated")
        self.assertEqual(self.shown(), ["День", "Ночь"])
        self.choose("rating", 0)
        self.assertEqual(self.shown(), ["День"])
        self.choose("year", "2025")
        QTest.qWait(400)
        self.assertTrue(self.page.lbl_empty.isVisible())
        self.assertEqual(self.filters.count.text(), "0 из 3")
        self.assertTrue(self.filters.rect().contains(self.filters.sort.geometry()))
        self.filters.reset.click()
        self.assertEqual(self.shown(), ["День", "Утро", "Ночь"])
        for key, value in (("genre", "рок"), ("type", "альбом"), ("year", "2025"),
                           ("artist", "север"), ("rating", 9), ("region", "ww")):
            self.choose(key, value)
        self.assertEqual(self.shown(), ["Ночь"])
        self.page.grid.itemAt(0).widget().clicked.emit(STORE.albums[0])
        self.assertIs(self.win.pages.currentWidget(), self.win.album_page)
        self.win.close_album()
        self.assertEqual(self.shown(), ["Ночь"])
        self.assertEqual(len(self.filters.values()), 6)
        self.assertTrue(self.filters.toggle.isChecked())
        self.win.open_list("unrated")
        self.assertNotIn("rating", self.filters.fields)
        self.assertEqual(self.shown(), ["Утро"])
        self.choose("genre", "")
        self.win.open_list("recent")
        self.assertEqual(self.shown(), ["Ночь", "День"])
        self.win.close_list()
        self.assertEqual(self.filters.values(), {"genre": ""})
        self.win.close_list()
        self.assertEqual(self.shown(), ["Ночь"])
        STORE.albums.pop(0)
        self.page.show_mode("albums")
        self.assertNotIn("year", self.filters.values())
        self.assertNotIn("type", self.filters.values())
        self.filters.reset.click()
        self.assertEqual(self.shown(), ["День", "Утро"])

    def test_filter_controls_stay_visible_and_in_place(self):
        self.win.open_list("albums")
        QTest.qWait(500)
        bar = self.filters
        bar.toggle.click()
        QTest.qWait(230)
        scroll = self.page.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        controls = [bar, bar.panel, bar.toggle, bar.sort, *bar.fields.values()]
        changes = []

        class Watch(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Type.Hide or (
                    obj in controls and event.type() in (QEvent.Type.Move, QEvent.Type.Resize)
                ):
                    changes.append((obj.objectName(), event.type().name))
                return False

        watch = Watch()
        for widget in [*controls, self.page.grid_holder]:
            widget.installEventFilter(watch)
        self.choose("genre", "рок")
        QTest.qWait(300)
        self.assertEqual(self.shown(), ["День", "Ночь"])
        # Уже видимые результаты не должны исчезать при эквивалентном отборе.
        self.choose("rating", "rated")
        self.assertIsNone(self.page.grid.itemAt(0).widget().graphicsEffect())
        self.choose("sort", "high")
        self.assertEqual(self.shown(), ["Ночь", "День"])
        self.choose("year", "")
        QTest.qWait(300)
        self.assertTrue(self.page.lbl_empty.isVisible())
        self.assertEqual(scroll.maximum(), 0)
        bar.reset.click()
        QTest.qWait(300)
        self.assertGreater(scroll.maximum(), 0)
        self.assertEqual(changes, [])
        self.assertTrue(all(w.isVisible() and w.graphicsEffect() is None for w in controls))

    def test_large_list_loads_cards_on_scroll(self):
        for index in range(80):
            artist = Artist(f"Автор {index:02}")
            STORE.artists.append(artist)
            STORE.albums.append(Album(f"Релиз {index:02}", id=str(index), artist_names=[artist.name]))
        for mode, expected in (("albums", STORE.albums[-1]), ("artists", STORE.artists[0])):
            self.win.open_list(mode)
            QTest.qWait(80)
            grid = self.page.grid
            self.assertEqual(grid.count(), 83)
            self.assertIsNone(grid.itemAt(82).widget())
            scroll = self.page.verticalScrollBar()
            maximum = scroll.maximum()
            self.assertGreater(maximum, 0)
            scroll.setValue(maximum)
            QTest.qWait(80)
            last = grid.itemAt(82).widget()
            self.assertTrue(last.isVisible())
            self.assertFalse(last.visibleRegion().isEmpty())
            self.assertIs(last.album if mode == "albums" else last.artist, expected)
            self.assertIsNone(last.graphicsEffect())
            self.assertEqual(scroll.maximum(), maximum)
            scroll.setValue(0)
            self.choose("sort", "name")
            self.choose("genre", "рок")
            QTest.qWait(450)
            self.assertEqual(self.shown(), ["День", "Ночь"] if mode == "albums" else ["Луна"])
            self.assertTrue(all(grid.itemAt(i).widget().graphicsEffect() is None
                                for i in range(grid.count())))

    def test_new_list_starts_at_filters(self):
        for index in range(12):
            artist = Artist(f"Автор {index}")
            STORE.artists.append(artist)
            STORE.albums.append(Album(f"Релиз {index}", artist_names=[artist.name], id=str(index)))
        self.win.open_list("albums")
        QTest.qWait(400)
        scroll = self.page.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(scroll.maximum())
        self.win.sidebar._destinations["artists"].click()
        first = self.page.grid.itemAt(0).widget()
        self.assertIsNotNone(first.graphicsEffect())
        self.assertEqual(first.graphicsEffect().opacity(), 0.0)
        QTest.qWait(500)
        self.assertIsNone(first.graphicsEffect())
        self.assertEqual(scroll.value(), 0)
        self.assertTrue(self.filters.toggle.isVisible())

    def test_artist_genre_coauthors_and_unrated(self):
        self.win.home_page.view_all.emit("artists")
        self.filters.toggle.click()
        self.choose("genre", "рок")
        self.assertEqual(self.shown(), ["Луна"])
        self.filters.reset.click()
        self.choose("sort", "count")
        self.assertEqual(self.shown(), ["Север", "Луна", "Гость"])
        self.choose("count", 2)
        self.choose("genre", "поп")
        self.choose("rating", 4)
        self.assertEqual(self.shown(), ["Север"])
        self.assertEqual(self.page.grid.itemAt(0).widget().rating.text(), "4.5")
        self.filters.reset.click()
        self.choose("rating", "unrated")
        self.choose("count", 0)
        self.assertEqual(self.shown(), ["Гость"])
        self.win.open_list("albums")
        self.assertEqual(self.filters.values(), {})
        self.win.close_list()
        self.assertEqual(self.shown(), ["Гость"])
        QTest.qWait(550)
        combo = self.filters.fields["genre"]
        combo.showPopup()
        QTest.keyClick(combo.view(), Qt.Key.Key_Escape)
        self.assertFalse(combo.view().isVisible())
        self.assertIs(self.win.pages.currentWidget(), self.page)
        self.assertEqual(self.page.horizontalScrollBar().maximum(), 0)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
