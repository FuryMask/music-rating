"""Облачные заметки. Запускать через checks/run.py 109."""

import io
import json
import os
from pathlib import Path
import sys
import unittest
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QScrollArea

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Запустите через checks/run.py 109.")
sys.path.insert(0, str(ROOT))

from app.models import Album, AlbumRatings, Artist, ArtistDraft, TrackDraft
from app.services.cloud_library import CloudError, CloudSession
from app.services.shared_library import shared_album_notes_key, shared_track_key
from app.services.track_notes import TrackNote, TrackNotes, parse_time
from app.store import STORE
from app.theme import apply_theme
from app.ui.main_window import MainWindow


class NotesServer:
    """Транспорт для проверки обычных запросов клиента без сети."""

    def __init__(self, user):
        self.user = user
        self.rows = []
        self.offline = False

    def open(self, request, timeout):
        if self.offline:
            raise URLError("offline")
        url = urlsplit(request.full_url)
        assert url.path == "/rest/v1/music_rating_track_notes"
        assert request.get_header("Authorization") == "Bearer test"
        query = parse_qs(url.query)
        method = request.get_method()
        if method == "GET":
            rows = [r for r in self.rows if query["album_id"] == ["eq." + r["album_id"]]
                    and query["track_key"] == ["eq." + r["track_key"]]]
            offset = int(query["offset"][0])
            rows = rows[offset:offset + int(query["limit"][0])]
        else:
            assert request.get_header("Prefer") == "return=representation"
            body = json.loads(request.data) if request.data else {}
            assert "author_id" not in body and "author_name" not in body
            if method == "POST":
                row = dict(body, author_id=self.user, author_name="Георгий", revision=1,
                           created_at="2026-01-01")
                self.rows.append(row)
                rows = [row]
            else:
                rows = [r for r in self.rows if query["id"] == ["eq." + r["id"]]
                        and query["revision"] == ["eq." + str(r["revision"])]]
                for row in rows:
                    if method == "PATCH":
                        row.update(body, revision=row["revision"] + 1)
                    elif method == "DELETE":
                        self.rows.remove(row)
        return io.BytesIO(json.dumps(rows).encode())


class TrackNotesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app, "Dark")

    def setUp(self):
        self.user = str(uuid4())
        self.album = Album("Параллели", id=str(uuid4()), artist_names=["Север"], rating=8.5,
                           tracks=[TrackDraft(title, [ArtistDraft("Север")])
                                   for title in ("Свет", "Город", "Свет")],
                           ratings=AlbumRatings(["Георгий"], [[8.0], [9.0], [None]],
                                                rater_ids=[self.user]))
        STORE.artists = [Artist("Север")]
        STORE.albums = [self.album]
        self.win = MainWindow()
        self.addCleanup(self.win.close)
        self.win.resize(900, 600)
        self.account = self.win._cloud_upload
        self.account._session = CloudSession(self.user, "test", display_name="Георгий")
        self.account._members = {self.user: "Георгий"}
        self.server = NotesServer(self.user)
        self.account._cloud._opener = self.server
        self.account.poll = lambda: None
        self.dialog = self.win._track_notes
        self.win.show()
        QTest.qWait(450)
        self.win.open_album(self.album)

    def wait(self):
        for _ in range(150):
            QTest.qWait(10)
            if self.account._continuation is None:
                break
        self.assertIsNone(self.account._continuation)
        QTest.qWait(40)

    def click_note(self, page, index=0):
        buttons = [b for b in page.findChildren(QPushButton, "trackNoteButton") if b.isVisible()]
        self.assertEqual(len(buttons), 3)
        buttons[index].click()
        self.wait()
        self.assertTrue(self.dialog.isVisible())

    def buttons(self, text):
        self.app.processEvents()  # Qt показывает новые кнопки после смены страницы.
        return [b for b in self.dialog.findChildren(QPushButton)
                if b.isVisible() and b.text() == text]

    def test_edit_and_view(self):
        d = self.dialog
        self.win.open_rate_album(self.album)
        rate = self.win._rate_overlay
        rate.go_to_step(1)
        self.click_note(rate)
        d.time_input.setText("1:23")
        self.assertFalse(d.save_button.isEnabled())
        d.editor.setPlainText("Комментарий")
        self.server.offline = True
        d.save_button.click()
        self.wait()
        self.assertIn("VPN", d.status.text())
        self.assertEqual(d.editor.toPlainText(), "Комментарий")
        self.server.offline = False
        d.save_button.click()
        self.wait()
        self.assertEqual(self.server.rows[0]["position_s"], 83)
        self.buttons("Изменить")[0].click()
        d.editor.setPlainText("Изменено")
        d.save_button.click()
        self.wait()
        self.assertEqual(self.server.rows[0]["body"], "Изменено")
        self.buttons("Удалить")[0].click()
        self.buttons("Назад")[0].click()
        self.assertEqual(len(self.server.rows), 1)
        self.buttons("Удалить")[0].click()
        self.buttons("Удалить")[0].click()
        self.wait()
        self.assertFalse(self.server.rows)
        d.reject()
        rate.hide()
        self.click_note(self.win.album_page)
        self.assertIn("нет заметок", d.status.text())
        QTest.keyClick(d, Qt.Key.Key_Escape)
        self.assertIs(self.win.pages.currentWidget(), self.win.album_page)

    def test_player_snapshot_and_authors(self):
        d = self.dialog
        self.win.open_rate_album(self.album)
        rate = self.win._rate_overlay
        rate.go_to_step(1)
        rate._open_player("spotify")
        player = rate._player
        player._update_timeline(83450, 123000)
        player.notes_button.click()
        player._show_track(2)
        self.wait()
        self.assertEqual(d.time_input.text(), "1:23")
        QTest.keyClick(d.editor, Qt.Key.Key_F)
        self.assertFalse(self.win.isFullScreen())
        d.time_input.setText("2:04")
        self.assertFalse(d.save_button.isEnabled())
        d.time_input.setText("1:29")
        d.editor.setPlainText("Хороший момент")
        d.save_button.click()
        self.wait()
        saved = self.server.rows[0]
        self.assertEqual(saved["position_s"], 89)
        self.assertEqual(saved["track_key"], shared_track_key(self.album, 0)[1])
        self.assertNotEqual(saved["track_key"], shared_track_key(self.album, 2)[1])
        d.reject()
        rate._close_player()
        other = dict(saved, id=str(uuid4()), author_id=str(uuid4()), author_name="Илья", body="а" * 1800)
        self.server.rows.append(other)
        self.click_note(rate)
        self.assertEqual([n.author_name for n in d._notes], ["Георгий", "Илья"])
        self.assertEqual(len(self.buttons("Изменить")), 1)
        self.assertEqual(len(self.buttons("Удалить")), 1)
        self.buttons("Новая заметка")[0].click()
        d.editor.setPlainText("Ещё одна")
        d.save_button.click()
        self.wait()
        self.assertEqual(len(d._notes), 3)
        d.reject()
        rate.hide()
        self.click_note(self.win.album_page)
        self.assertFalse(self.buttons("Новая заметка") + self.buttons("Изменить") + self.buttons("Удалить"))
        self.assertGreater(d._page.findChild(QScrollArea).verticalScrollBar().maximum(), 0)
        d.reject()

    def test_album_notes_are_separate_from_tracks(self):
        page, d = self.win.album_page, self.dialog
        page.btn_album_notes.click()
        self.wait()
        self.assertIn("альбому", d.heading.text())
        self.assertIsNone(d.time_input)
        d.editor.setPlainText("Впечатление от всего альбома")
        d.save_button.click()
        self.wait()
        saved = self.server.rows[0]
        self.assertEqual((saved["album_id"], saved["track_key"]), shared_album_notes_key(self.album))
        for index in range(len(self.album.tracks)):
            self.assertNotEqual(shared_album_notes_key(self.album), shared_track_key(self.album, index))
        d.reject()
        self.click_note(page)
        self.assertFalse(d._notes)
        self.assertTrue(d._read_only)
        d.reject()

        self.server.rows.append(dict(saved, id=str(uuid4()), author_id=str(uuid4()),
                                     author_name="Илья", body="Слушал дважды"))
        page.btn_album_notes.click()
        self.wait()
        self.assertEqual([note.author_name for note in d._notes], ["Георгий", "Илья"])
        self.assertEqual(len(self.buttons("Изменить")), 1)
        self.assertEqual(len(self.buttons("Удалить")), 1)
        self.buttons("Изменить")[0].click()
        self.assertIsNone(d.time_input)
        d.editor.setPlainText("Переслушал")
        d.save_button.click()
        self.wait()
        self.assertEqual(saved["body"], "Переслушал")
        self.buttons("Новая заметка")[0].click()
        d.editor.setPlainText("Ещё одна")
        d.save_button.click()
        self.wait()
        self.assertEqual(len(d._notes), 3)
        self.buttons("Удалить")[0].click()
        self.buttons("Удалить")[0].click()
        self.wait()
        self.assertEqual(len(self.server.rows), 2)
        d.reject()

        page.set_album(Album("Другой альбом", id=str(uuid4())))
        page.btn_album_notes.click()
        self.wait()
        self.assertFalse(d._notes)
        self.assertTrue(d.editor.isVisible())
        d.reject()
        self.win.open_rate_album(self.album)
        rate = self.win._rate_overlay
        rate.go_to_step(1)
        self.assertFalse(rate.findChildren(QPushButton, "albumNoteButton"))
        self.click_note(rate)
        self.assertTrue(d.time_input.isVisible())
        d.reject()

    def test_album_note_button_placement(self):
        page = self.win.album_page
        for width in (900, 1440, 1000):
            self.win.resize(width, 700)
            QTest.qWait(90)
            button = page.btn_album_notes
            self.assertTrue(button.isVisible())
            self.assertGreater(button.x(), page.lbl_title.geometry().right())
            self.assertLessEqual(button.x() - page.lbl_title.geometry().right(), 12)
            self.assertTrue(button.parentWidget().rect().contains(button.geometry()))
            self.assertEqual(page.btn_rate.width(), page.btn_rate.sizeHint().width())

    def test_conflicts_and_validation(self):
        api = TrackNotes(self.account._cloud, self.account.catalog_session())
        key = shared_track_key(self.album, 1)
        original = api.save(key, str(uuid4()), None, 45, "Первая версия")
        edited = api.save(key, original.id, original, 46, "Вторая версия")
        with self.assertRaises(CloudError):
            api.remove(original)
        foreign = TrackNote.from_record(dict(self.server.rows[0], author_id=str(uuid4())))
        with self.assertRaises(CloudError):
            api.remove(foreign)
        self.assertEqual(api.load(key), [edited])
        for bad in ("", "1:60", "-1:22", "2:3", "1:ab", "1440:00"):
            with self.assertRaises(ValueError):
                parse_time(bad)


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
