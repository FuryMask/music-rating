"""График итогов, закрепление релиза и границы сетки. Запуск через checks/run.py 132."""

import os
from pathlib import Path
import sys
import unittest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Запустите через checks/run.py 132.")
sys.path.insert(0, str(ROOT))

from app.models import Album, AlbumRatings, Recommendation, TrackDraft
from app.store import STORE
from app.theme import apply_theme
from app.ui.pages.album_detail import AlbumDetailPage
from app.ui.pages.collection_page import CollectionPage
from app.ui.pages.rate_album import RateAlbumOverlay
from app.ui.widgets.rating_chart import RatingChart


class AlbumDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app, "Dark")

    def setUp(self):
        STORE.albums = []
        self.parent = QWidget()
        self.parent.resize(900, 600)
        self.parent.show()
        self.addCleanup(self.parent.close)

    def test_graph_uses_unsaved_edits(self):
        album = Album("Проверка", tracks=[TrackDraft(title) for title in ("Старт", "Пропуск", "Финал")])
        wizard = RateAlbumOverlay(self.parent)
        wizard.set_cloud_members({"a": "Анна", "b": "Иван"})
        wizard.open_for(album)
        wizard.rater_buttons["a"].click()
        wizard.rater_buttons["b"].click()
        wizard.btn_next.click()
        wizard._cells[0][0].setText("11")
        wizard._cells[0][1].setText("10")
        wizard._cells[1][0].setText("-")
        wizard._cells[2][0].setText("0")
        wizard.btn_next.click()
        self.app.processEvents()
        chart = wizard.rating_chart
        self.assertTrue(chart.isVisible())
        self.assertIsNone(album.rating)
        self.assertEqual(chart.plot.series, [[10, None, 0], [11, None, 0], [10, None, None]])
        self.assertEqual(chart.plot.selected, -1)
        chart.buttons[2].click()
        self.assertEqual(chart.plot.selected, 1)
        chart.buttons[1].click()
        self.assertEqual(chart.plot.selected, 0)
        chart.buttons[0].click()
        self.assertEqual(chart.plot.selected, -1)
        chart.plot._select_track(-1)
        QTest.keyClick(chart.plot, Qt.Key.Key_Right)
        self.assertIn("Старт", chart.caption.text())
        self.assertIn("11.0", chart.buttons[2].text())
        QTest.keyClick(chart.plot, Qt.Key.Key_Right)
        self.assertIn("Пропуск", chart.caption.text())
        self.assertTrue(all("—" in button.text() for button in chart.buttons[1:]))
        wizard.btn_back.click()
        wizard._cells[2][1].setText("8")
        wizard.btn_next.click()
        self.app.processEvents()
        self.assertEqual(chart.plot.series[0], [10, None, 4])
        self.assertEqual(chart.legend.count(), 4)
        self.assertEqual(chart.plot.selected, -1)
        self.assertIsNone(album.ratings)

    def test_single_track_and_empty_scores(self):
        chart = RatingChart(self.parent)
        chart.resize(750, 330)
        chart.set_ratings(["Один"], AlbumRatings(["Анна", "Иван"], [[11, None]]))
        self.app.processEvents()
        self.assertFalse(chart.buttons[-1].isEnabled())
        self.assertEqual(chart.plot.series, [[10], [11], [None]])
        QTest.mouseMove(chart.plot, QPoint(100, 100))
        self.app.processEvents()
        self.assertIn("Один", chart.caption.text())
        self.assertFalse(chart.grab().isNull())
        chart.set_ratings(["Один"], AlbumRatings(["Анна"], [[None]]))
        self.assertTrue(chart.isHidden())
        self.assertFalse(chart.plot.series)
        chart.set_ratings(["Один"], AlbumRatings(["Иван"], [[0]]))
        self.assertTrue(chart.isVisible())
        self.assertEqual(chart.plot.series, [[0], [0]])

    def test_long_legend_and_long_tracklist(self):
        chart = RatingChart(self.parent)
        chart.resize(760, 500)
        names = [f"Участник {i}" for i in range(10)]
        titles = [str(i) for i in range(105)]
        chart.set_ratings(titles, AlbumRatings(names, [[(i + j) % 11 for j in range(10)] for i in range(105)]))
        QTest.qWait(420)
        self.assertLess(chart.buttons[-1].geometry().bottom(), chart.plot.y())
        self.assertGreater(chart.buttons[-1].y(), chart.buttons[0].y())
        self.assertFalse(chart.grab().isNull())

    def test_last_row_hover(self):
        STORE.albums = [Album("Последний", recommendation=Recommendation("a", "Анна", {"a": 6, "b": 7}))]
        page = CollectionPage(self.parent)
        page.resize(620, 480)
        page.show_mode("suggestions")
        page.show()
        QTest.qWait(700)
        card = page._rows[0].card
        self.assertIn("6.5", card.rating.text())
        card._apply_hover(True)
        card._scale_anim.setCurrentTime(card._scale_anim.duration())
        badge = card.rating
        corner = badge.mapTo(page.grid_holder, badge.rect().bottomLeft())
        self.assertTrue(page.grid_holder.rect().contains(corner))
        self.assertTrue(card.rect().contains(badge.geometry()))

    def test_pin_after_filters_and_clear_glow(self):
        pinned = Album("Альбом", source_id="spotify:1PA1WpPEvGZ8SE7CZMyFl9",
                       artist_names=["JDFLAG"], genre="Рэп", year="2025", rating=2)
        other = Album("Другой", artist_names=["JDFLAG"], genre="Джаз", year="2026", rating=9)
        regular = Album("Север", artist_names=["Ночь"], genre="Джаз", year="2026", rating=4)
        STORE.albums = [other, regular, pinned]
        self.assertTrue(Album("NE FLAГSTRИК", artist_names=["jdflag"]).pinned_last)
        self.assertFalse(Album("NE FLAГSTRИК", artist_names=["Ночь"]).pinned_last)
        self.assertFalse(other.pinned_last)
        page = CollectionPage(self.parent)
        page.resize(820, 500)
        page.show()
        for mode in ("albums", "rated", "recent"):
            page.show_mode(mode)
            self.assertIs(page._rows[-1].item, pinned)
            page.filters.fields["year"].setCurrentIndex(page.filters.fields["year"].findData("2026"))
            for index in range(page.filters.sort.count()):
                page.filters.sort.setCurrentIndex(index)
                self.assertIs(page._rows[-1].item, pinned)
                self.assertEqual(len(page._rows), 3)
            self.assertTrue(page._rows[-1].card.cover._red_glow)
        page.show_mode("suggestions")
        self.assertFalse(page._rows)
        page.show_mode("unrated")
        self.assertFalse(page._rows)
        detail = AlbumDetailPage(self.parent)
        detail.set_album(pinned)
        self.assertTrue(detail.cover._red_glow)
        detail.set_album(other)
        self.assertFalse(detail.cover._red_glow)


if __name__ == "__main__":
    unittest.main(argv=[__file__])
