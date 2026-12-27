"""Check lyrics lookup, caching, and the listening view with a local LRCLIB fixture."""

import json
import os
import sys
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QEnterEvent, QImage, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Run this check through checks/run.py.")
sys.path.insert(0, str(ROOT))

from app.models import Album, TrackDraft
from app.services.desktop_playback import PlaybackTrack
from app.services.lyrics import LyricsClient, LyricsQuery, parse_lrc
from app.theme import apply_theme
from app.ui.pages.listen_and_rate import ListenAndRatePage

ARTIST = "Группа теста"
ALBUM = "Альбом теста"
TIMED = "[00:00.50] Первая строка\n[00:02.00] Вторая строка\n[00:04.25] Третья строка"
PLAIN = "\n".join(f"Строка {number} с <буквальным> текстом." for number in range(1, 45))


def wait_for(predicate, seconds=4):
    end = time.monotonic() + seconds
    while not predicate() and time.monotonic() < end:
        QTest.qWait(20)
    return bool(predicate())


def record(title, duration, *, lyrics="", timed="", artist=ARTIST, album=ALBUM):
    return {"trackName": title, "artistName": artist, "albumName": album, "duration": duration,
            "plainLyrics": lyrics, "syncedLyrics": timed, "instrumental": False}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        target = urlsplit(self.path)
        params = {name: values[0] for name, values in parse_qs(target.query).items()}
        self.server.requests.append((target.path, params))
        title = params.get("track_name")
        if title == "Первый":
            self.reply(200, record(title, 120, timed=TIMED))
        elif title == "Медленный":
            time.sleep(0.35)
            self.reply(200, record(title, 120, lyrics="Устаревший ответ"))
        elif title == "Второй" and target.path == "/api/search":
            self.reply(200, [record(title, 159, timed=TIMED),
                             record(title, 92, timed=TIMED, artist="Чужой артист"),
                             record(title, 92, lyrics=PLAIN)])
        elif title == "Перегрузка":
            self.reply(429, {}, retry=30)
        else:
            self.reply(404, {})

    def reply(self, status, value, *, retry=None):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            if retry is not None:
                self.send_header("Retry-After", str(retry))
            self.end_headers()
            self.wfile.write(data)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass  # The player cancels obsolete queries when changing tracks.


class LyricsChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        apply_theme(cls.app)

    def setUp(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.server = server
        server.requests = []
        self.base_url = f"http://127.0.0.1:{server.server_port}"
        self.cache_dir = Path(os.environ["MUSICRATING_DATA_DIR"]) / self._testMethodName

    def client(self, parent=None):
        return LyricsClient(parent, base_url=self.base_url, cache_dir=self.cache_dir)

    def test_lrc_reading(self):
        self.assertEqual(parse_lrc(
            "[ar:artist]\n[offset:100]\n[00:01.2][00:02.25] Повтор\n[00:01.200] Перевод\n[00:03]"
        ), [(1100, "Повтор\nПеревод"), (2150, "Повтор"), (2900, "")])
        self.assertEqual(parse_lrc("Обычный текст\n[00:99.00] Ошибка"), [])

    def test_matching_local_cache_and_import(self):
        query = LyricsQuery("Второй", (ARTIST,), ALBUM, 92000)
        client = self.client()
        results = []
        client.finished.connect(lambda lyrics, message: results.append((lyrics, message)))
        client.load(query)
        self.assertTrue(wait_for(lambda: results))
        self.assertEqual(results[-1][0].plain, PLAIN)
        self.assertEqual([path for path, _ in self.server.requests], ["/api/get", "/api/search"])
        self.assertEqual(self.server.requests[0][1],
                         {"track_name": "Второй", "artist_name": ARTIST, "album_name": ALBUM, "duration": "92"})

        second_client = self.client()
        second_client.finished.connect(lambda lyrics, message: results.append((lyrics, message)))
        second_client.load(query)
        self.assertEqual(len(results), 2)
        self.assertEqual(results[-1][0].plain, PLAIN)
        self.assertEqual(len(self.server.requests), 2)

        path = self.cache_dir / "ручной.lrc"
        path.write_text(TIMED, encoding="utf-8-sig")
        second_client.import_file(query, str(path))
        second_client.load(LyricsQuery("Второй", (ARTIST,), ALBUM, 0))
        self.assertEqual(results[-1][0].timed, TIMED)
        self.assertEqual(len(self.server.requests), 2)

    def test_cancels_stale_response_and_honors_rate_limit(self):
        client = self.client()
        self.addCleanup(client.cancel)
        results = []
        client.finished.connect(lambda lyrics, message: results.append((lyrics, message)))
        client.load(LyricsQuery("Медленный", (ARTIST,), ALBUM, 120000))
        self.assertTrue(wait_for(lambda: len(self.server.requests) == 1))
        client.load(LyricsQuery("Первый", (ARTIST,), ALBUM, 120000))
        self.assertTrue(wait_for(lambda: results))
        QTest.qWait(450)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0][0].timed, TIMED)

        client.load(LyricsQuery("Перегрузка", (ARTIST,), ALBUM, 120000))
        self.assertTrue(wait_for(lambda: len(results) == 2))
        self.assertIsNone(results[-1][0])
        client.load(LyricsQuery("Второй", (ARTIST,), ALBUM, 92000))
        self.assertIn("Попробуйте позже", results[-1][1])
        self.assertEqual(len(self.server.requests), 3)

    def test_hover_sliding_timed_and_plain_lyrics(self):
        window = QWidget()
        self.addCleanup(window.close)
        layout = QVBoxLayout(window)
        with patch("app.ui.pages.listen_and_rate.LyricsClient", side_effect=self.client):
            player = ListenAndRatePage(window)
        self.addCleanup(player.stop)
        layout.addWidget(player)
        window.resize(900, 600)
        window.show()
        player.show()
        album = Album(ALBUM, artist_names=[ARTIST], tracks=[TrackDraft("Первый"), TrackDraft("Второй")])
        player.start(album)
        player._queue = [PlaybackTrack("", "Первый", "Первый", (ARTIST,), 120000),
                         PlaybackTrack("", "Второй", "Второй", (ARTIST,), 92000)]
        QTest.qWait(80)

        def hover_cover():
            pos = QPointF(player.cover.rect().center())
            global_pos = QPointF(player.cover.mapToGlobal(pos.toPoint()))
            QApplication.sendEvent(player.cover, QEnterEvent(pos, pos, global_pos))

        QApplication.sendEvent(player.cover, QEvent(QEvent.Type.Leave))
        centered = player.cover.x()
        self.assertFalse(player.lyrics_button.isVisible())
        self.assertFalse(player.lyrics_panel.isVisible())
        self.assertEqual(self.server.requests, [])
        hover_cover()
        self.assertTrue(player.lyrics_button.isVisible())
        self.assertIs(player.lyrics_button.parentWidget(), player.cover)
        player.lyrics_button.click()
        self.assertTrue(wait_for(lambda: player._lyrics_progress == 1 and player.lyrics_panel._timestamps))
        self.assertLess(player.cover.x(), centered)
        self.assertGreater(player.lyrics_panel.x(), player.cover.geometry().right())
        self.assertEqual(player.lyrics_panel.height(), player.cover.height())
        self.assertLess(player._rating_panel.geometry().right(), player.cover.x())
        self.assertGreaterEqual(player._rating_panel.x(), 0)
        self.assertLess(player.lyrics_panel.geometry().right(), player._cover_row.width())
        panel = player.lyrics_panel
        player._update_timeline(2200, 120000)
        self.assertEqual(panel.current_line.text(), "Вторая строка")
        transition = panel._line_transition
        self.assertTrue(transition.isVisible())
        self.assertEqual(transition.direction, 1)
        image = transition.incoming.toImage().convertToFormat(QImage.Format.Format_RGBA8888)
        self.assertTrue(any(image.constBits()[3::4].tobytes()))
        self.assertTrue(wait_for(lambda: 0 < transition.progress < 1))

        # A backwards seek during the animation must reach the requested line.
        player._update_timeline(700, 120000)
        self.assertEqual(panel.current_line.text(), "Первая строка")
        self.assertEqual(transition.direction, -1)
        self.assertTrue(wait_for(lambda: panel.current_line.isVisible()))
        self.assertFalse(transition.isVisible())

        with patch.dict(os.environ, {"MUSICRATING_REDUCED_MOTION": "1"}):
            player._update_timeline(4400, 120000)
        self.assertEqual(panel.current_line.text(), "Третья строка")
        self.assertTrue(panel.current_line.isVisible())
        self.assertFalse(transition.isVisible())

        QApplication.sendEvent(player.cover, QEvent(QEvent.Type.Leave))
        self.assertFalse(player.lyrics_button.isVisible())
        self.assertTrue(player.lyrics_panel.isVisible())
        player._set_idle(True)
        self.assertTrue(player.lyrics_panel.isVisible())
        self.assertFalse(player.lyrics_button.isVisible())
        player._set_idle(False)

        player._show_track(1)
        self.assertTrue(wait_for(lambda: player.lyrics_panel.plain_area.isVisible()))
        area = player.lyrics_panel.plain_area
        self.assertEqual(area.widget().text(), PLAIN)
        self.assertEqual(area.widget().textFormat(), Qt.TextFormat.PlainText)
        self.assertFalse(transition.isVisible())
        scrollbar = area.verticalScrollBar()
        self.assertTrue(wait_for(lambda: scrollbar.maximum() > 0))
        viewport = area.viewport()
        point = QPointF(viewport.rect().center())
        wheel = QWheelEvent(point, QPointF(viewport.mapToGlobal(point.toPoint())),
                            QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(viewport, wheel)
        self.assertTrue(wait_for(lambda: scrollbar.value() > 0))
        path = self.cache_dir / "replacement.lrc"
        path.write_text(TIMED, encoding="utf-8")
        with patch("app.ui.pages.listen_and_rate.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            player.lyrics_panel._import_action.trigger()
        player._update_timeline(2200, 92000)
        self.assertEqual(player.lyrics_panel.current_line.text(), "Вторая строка")
        hover_cover()
        self.assertTrue(player.lyrics_button.isVisible())
        player.lyrics_button.click()
        self.assertTrue(wait_for(lambda: not player.lyrics_panel.isVisible()))
        self.assertEqual(player.cover.x(), centered)
        player.start(album, "spotify")
        self.assertFalse(player.lyrics_panel.isVisible())
        self.assertFalse(player.lyrics_button.isChecked())


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
