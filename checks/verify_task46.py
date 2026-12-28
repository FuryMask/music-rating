"""Regression coverage for listening mode, with simulated media snapshots."""

import os
from pathlib import Path
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch
from uuid import UUID

from PySide6.QtCore import QEvent, QPoint, QPointF, QSettings, QThreadPool, Qt
from PySide6.QtGui import QColor, QEnterEvent, QImage, QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(APP):
    raise SystemExit("Run this check through checks/run.py.")

from app import theme
from app.models import Album, ArtistDraft, TrackDraft
from app.services.desktop_playback import WindowsMediaSession
from app.services.spotify_playback import SPOTIFY_PACKAGE, SpotifyDesktopSession, _is_spotify_app, launch_spotify_desktop
from app.services.yandex_playback import MediaSnapshot, PlaybackTrack, launch_yandex_desktop
from app.ui.dialogs.profile_dialog import ProfileOverlay
from app.ui.pages.rate_album import RateAlbumOverlay
from app.ui.widgets.audio_waves import AudioWaves, BANDS


def wait_for(predicate, timeout: float = 1.5) -> bool:
    deadline = monotonic() + timeout
    while not predicate() and monotonic() < deadline:
        QTest.qWait(20)
    return predicate()


class ListeningModeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        theme.apply_theme(cls.app, "Ruby")

    def setUp(self) -> None:
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        settings = QSettings(str(Path(settings_dir.name) / "settings.ini"), QSettings.Format.IniFormat)
        appearance = patch.object(theme, "_appearance_settings", return_value=settings)
        appearance.start()
        self.addCleanup(appearance.stop)
        capture = patch.object(AudioWaves, "_should_capture", return_value=False)
        capture.start()
        self.addCleanup(capture.stop)
        transport = patch.object(WindowsMediaSession, "read", return_value=(None, False))
        transport.start()
        self.addCleanup(transport.stop)
        motion = patch.dict("os.environ", {"MUSICRATING_REDUCED_MOTION": "0"})
        motion.start()
        self.addCleanup(motion.stop)
        self.addCleanup(QThreadPool.globalInstance().waitForDone, 1500)
        self.window = QWidget()
        self.addCleanup(self.window.close)
        self.window.resize(1000, 680)
        self.window.show()

    def open_player(self, position: int = 84_000, provider: str = "yandex"):
        album = Album("Альбом", artist_names=["Исполнитель"], tracks=[
            TrackDraft("Первый трек"), TrackDraft("Второй трек", [ArtistDraft("Другой исполнитель")]),
        ])
        wizard = RateAlbumOverlay(self.window)
        self.addCleanup(wizard._close_player)
        wizard.set_cloud_members({str(UUID(int=index)): f"Участник {index}" for index in range(1, 15)})
        wizard.open_for(album)
        for chip in wizard.rater_buttons.values():
            chip.click()
        wizard.go_to_step(1)
        wizard.btn_listen.click()
        choice = wizard._playback_choice
        self.assertTrue(choice.isVisible())
        if provider == "spotify":
            choice.spotify_button.click()
            return wizard, wizard._player
        choice.yandex_button.click()
        player = wizard._player
        player._queue = [
            PlaybackTrack("", track.title, track.title, tuple(
                artist.name for artist in track.artists
            ) or tuple(album.artist_names), 90_000)
            for track in album.tracks
        ]
        player._phase = "playing"
        player._observe(MediaSnapshot("Первый трек", "Исполнитель", position, 90_000, True, True))
        return wizard, player

    def test_visualizer_setting_persists(self) -> None:
        profile = ProfileOverlay(self.window)
        combo = profile.visualizer_select
        self.assertEqual([combo.itemText(i) for i in range(combo.count())], ["Выключено", "Волна"])
        self.assertEqual(combo.currentData(), "wave")
        combo.setCurrentIndex(0)
        self.assertEqual(ProfileOverlay(self.window).visualizer_select.currentData(), "off")
        wizard, player = self.open_player()
        self.assertTrue(player._waves.isHidden())
        wizard._close_player()
        combo.setCurrentIndex(1)
        wizard._open_player()
        self.assertTrue(player._waves.isVisible())

    def test_dynamic_background_settings_and_miniplayer(self) -> None:
        combo = ProfileOverlay(self.window).background_select
        self.assertFalse(combo.currentData())
        theme.save_visualizer("off")
        wizard, player = self.open_player(position=5000)
        background = player._background
        self.assertTrue(background.isHidden())
        self.assertFalse(background._timer.isActive())

        with patch.dict(os.environ, {"MUSICRATING_REDUCED_MOTION": "1"}):
            wizard._minimize_player()
        combo.setCurrentIndex(1)
        self.assertTrue(ProfileOverlay(self.window).background_select.currentData())
        self.assertTrue(wizard.resume_listening())
        self.assertTrue(background.isVisible())
        self.assertTrue(background._timer.isActive())
        self.assertTrue(player._waves.isHidden())
        self.assertFalse(player.cover.has_photo())
        self.assertEqual(background.geometry(), player.rect())
        self.assertTrue(wait_for(lambda: not wizard._mini_transition.isVisible()))
        first = background.grab().toImage()
        self.assertTrue(wait_for(lambda: background.grab().toImage() != first))
        player._set_idle(True)
        self.assertTrue(background.isVisible())

        with patch.dict(os.environ, {"MUSICRATING_REDUCED_MOTION": "1"}):
            wizard._minimize_player()
            self.assertFalse(background._timer.isActive())
            combo.setCurrentIndex(0)
            self.assertTrue(wizard.resume_listening())
        self.assertTrue(background.isHidden())
        self.assertFalse(theme.saved_dynamic_background())

    def test_cover_colors_and_wave_in_reduced_motion(self) -> None:
        theme.save_dynamic_background(True)
        with tempfile.TemporaryDirectory() as folder, patch.dict(
            os.environ, {"MUSICRATING_REDUCED_MOTION": "1"}
        ):
            path = Path(folder) / "cover.png"
            cover = QImage(32, 32, QImage.Format.Format_RGB32)
            cover.fill(QColor("red"))
            for y in range(32):
                for x in range(20, 32):
                    cover.setPixelColor(x, y, QColor("blue"))
            cover.setPixelColor(0, 0, QColor("lime"))
            self.assertTrue(cover.save(str(path)))
            with patch("app.ui.pages.listen_and_rate.STORE.resolve", return_value=path):
                wizard, player = self.open_player(provider="spotify")
            background = player._background
            self.assertTrue(background.isVisible())
            self.assertFalse(background._timer.isActive())
            self.assertEqual(len(background._colors), 2)
            image = player.grab().toImage()
            left, right = image.pixelColor(120, 230), image.pixelColor(900, 320)
            self.assertGreater(left.red(), left.blue() * 2)
            self.assertGreater(right.blue(), right.red() * 2)
            player._waves._levels = (1.0,) * BANDS
            self.assertNotEqual(player.grab().toImage().pixelColor(320, 500), image.pixelColor(320, 500))
            wizard._close_player()
            self.assertTrue(background.isHidden())
            wizard._open_player()
            self.assertFalse(player.cover.has_photo())
            self.assertEqual(len(background._colors), 1)

    def test_transition_field_and_ten_second_pause(self) -> None:
        profile = ProfileOverlay(self.window)
        profile.setGeometry(self.window.rect())
        profile._select_tab(2)
        profile.show()
        field = profile.transition_input
        self.assertEqual(field.text(), "3")
        self.assertEqual(field.parent(), profile.visualizer_select.parent())
        self.assertGreater(field.y(), profile.visualizer_select.y())
        self.assertGreater(field.contentsRect().width(), field.fontMetrics().horizontalAdvance("10"))
        self.window.activateWindow()
        field.setFocus()
        self.assertTrue(wait_for(field.hasFocus))
        field.selectAll()
        QTest.keyClicks(field, "10")
        self.assertEqual(theme.saved_transition_seconds(), 10)
        for invalid in ("11", "99", "-1", "3.5", "text"):
            self.assertEqual(field.validator().validate(invalid, 0)[0].name, "Invalid")
        field.selectAll()
        QTest.keyClick(field, Qt.Key.Key_Backspace)
        profile.btn_export_db.setFocus()
        self.assertEqual(field.text(), "10")
        self.assertEqual(ProfileOverlay(self.window).transition_input.text(), "10")
        profile.hide()
        wizard, player = self.open_player(position=40_000)
        track = player._queue[0]
        self.assertEqual(player._seek_limit(89_000), 80_000)
        with patch.object(player, "_call", return_value=True) as media:
            player._observe(MediaSnapshot(track.title, track.artists[0], 79_999, 90_000, True, True))
            media.assert_not_called()
            player._observe(MediaSnapshot(track.title, track.artists[0], 80_000, 90_000, True, True))
            media.assert_called_once_with("gate")
            player._on_media_result(player._generation, "gate", None, True, "")
            player._observe(MediaSnapshot(track.title, track.artists[0], 80_000, 90_000, False, True))
            self.assertEqual(player._phase, "gate")
            player.pause_button.click()
            player._on_media_result(player._generation, "tail", None, True, "")
            self.assertGreater(player._deadline, monotonic() + 10)
            player._observe(MediaSnapshot(track.title, track.artists[0], 89_000, 90_000, True, True))
            self.assertEqual(player._phase, "tail")

    def test_continuous_playback_restores_visible_ratings(self) -> None:
        wizard, player = self.open_player(position=40_000)
        first, second = player._queue
        button = player.auto_pause_button
        self.assertTrue(button.isChecked())
        self.assertLess(button.width(), player.next_button.width())
        self.assertGreater(button.x(), player.next_button.geometry().right())
        button.click()
        self.assertFalse(theme.saved_auto_pause())
        self.assertEqual(player._seek_limit(89_500), 89_500)
        wizard._player_cells[0].setText("8.5")
        with patch.object(player, "_call", return_value=True) as media:
            player._observe(MediaSnapshot(first.title, first.artists[0], 89_000, 90_000, True, True))
            self.assertEqual(player._phase, "playing")
            player._set_idle(True)
            self.assertTrue(wait_for(lambda: not player._rating_panel.isVisible()))
            player._observe(MediaSnapshot(second.title, second.artists[0], 200, 90_000, True, True))
            self.assertEqual(player._index, 1)
            media.assert_not_called()
            self.assertTrue(wait_for(lambda: player._rating_reveal._progress == 1))
            self.assertFalse(player._idle)
            field = wizard._player_cells[0]
            self.assertFalse(field.visibleRegion().isEmpty())
            self.assertEqual(player.rating_area.verticalScrollBar().value(), 0)
            center = field.mapTo(player, field.rect().center())
            self.assertIs(player.childAt(center), field)
            self.window.activateWindow()
            self.assertTrue(wait_for(self.window.isActiveWindow))
            QTest.mouseClick(field, Qt.MouseButton.LeftButton)
            self.assertTrue(wait_for(field.hasFocus))
            QTest.keyClicks(field, "7")
            self.assertEqual(wizard._cells[1][0].text(), "7")
            player.previous_button.click()
            self.assertTrue(wait_for(lambda: not wizard._player_cells[0].visibleRegion().isEmpty()))
            self.assertEqual(wizard._player_cells[0].text(), "8.5")
            player._observe(MediaSnapshot(first.title, first.artists[0], 200, 90_000, True, True))
            button.click()
            self.assertTrue(theme.saved_auto_pause())
            self.assertEqual(player._seek_limit(89_500), 87_000)

    def test_zero_seconds_and_end_of_album(self) -> None:
        profile = ProfileOverlay(self.window)
        wizard, player = self.open_player(position=40_000)
        profile.transition_changed.connect(wizard.set_transition_seconds)
        field = profile.transition_input
        field.selectAll()
        QTest.keyClicks(field, "0")
        self.assertEqual(theme.saved_transition_seconds(), 0)
        first, second = player._queue
        with patch.object(player, "_call", return_value=True) as media:
            player._observe(MediaSnapshot(first.title, first.artists[0], 89_900, 90_000, True))
            media.assert_not_called()
            player._observe(MediaSnapshot(first.title, first.artists[0], 90_000, 90_000, False))
            self.assertEqual(player._index, 1)
            player._observe(MediaSnapshot(second.title, second.artists[0], 300, 90_000, True))
            player._observe(MediaSnapshot(second.title, second.artists[0], 90_000, 90_000, False))
            self.assertFalse(player.isVisible())
            self.assertNotIn("gate", [call.args[0] for call in media.call_args_list])

    def test_toggle_while_pause_request_is_in_flight(self) -> None:
        wizard, player = self.open_player(position=40_000)
        first = player._queue[0]
        with patch.object(player, "_call", return_value=True):
            player._observe(MediaSnapshot(first.title, first.artists[0], 87_000, 90_000, True))
            self.assertEqual(player._phase, "confirm_gate")
            player.auto_pause_button.click()
            player._on_media_result(player._generation, "gate", None, True, "")
            player._observe(MediaSnapshot(first.title, first.artists[0], 87_300, 90_000, False))
            self.assertEqual(player._phase, "playing")
            self.assertTrue(player.pause_button.isEnabled())
            wizard._close_player()
        other_wizard, other_player = self.open_player(position=40_000)
        self.assertFalse(other_player.auto_pause_button.isChecked())
        self.assertEqual(other_player._pause_ms, 0)

    def test_title_ratings_and_idle_fades(self) -> None:
        wizard, player = self.open_player(position=500)
        self.assertEqual(player._text_reveal._progress, 0.0)
        self.assertEqual(player._rating_reveal._progress, 0.0)
        QTest.qWait(220)
        self.assertTrue(0 < player._text_reveal._progress < 1)
        self.assertTrue(0 < player._rating_reveal._progress < 1)
        self.assertLess(player._rating_panel.geometry().right(), player.cover.x())
        self.assertEqual(player._rating_panel.height(), player.cover.height())
        self.assertTrue(player.cover.isVisible())
        self.assertTrue(player.rating_area.isVisible())
        self.assertTrue(wizard._player_cells[0].isEnabled())
        self.assertGreater(player.rating_area.verticalScrollBar().maximum(), 0)
        wizard._player_cells[0].setText("8.5")
        self.assertEqual(wizard._cells[0][0].text(), "8.5")
        cover = player.cover.mapTo(player, QPoint())
        slider = player.progress.mapTo(player, QPoint())
        # Check the actual idle threshold, then the opacity during both transitions.
        player._last_activity = 100.0
        with patch("app.ui.pages.listen_and_rate.monotonic", return_value=104.99) as clock:
            player._check_idle()
            self.assertFalse(player._idle)
            clock.return_value = 105.0
            player._check_idle()
        QTest.qWait(130)
        self.assertTrue(0 < player._idle_opacity < 1)
        QTest.qWait(260)
        for widget in (player.cover, player.title_label, player.artist_label, player.progress):
            self.assertTrue(widget.isVisible())
        for widget in (player.status, player.elapsed_time, player.pause_button,
                       player.previous_button, player._rating_panel):
            self.assertFalse(widget.isVisible())
        self.assertTrue(player._waves.isVisible())
        self.assertEqual(player.cursor().shape(), Qt.CursorShape.BlankCursor)
        self.assertEqual(player.progress.cursor().shape(), Qt.CursorShape.BlankCursor)
        self.assertEqual(player.cover.mapTo(player, QPoint()), cover)
        self.assertEqual(player.progress.mapTo(player, QPoint()), slider)

        with patch("app.ui.pages.listen_and_rate.QCursor") as cursor:
            cursor.pos.return_value = player._cursor + QPoint(20, 0)
            player._check_idle()
            QTest.qWait(130)
            self.assertTrue(0 < player._idle_opacity < 1)
            QTest.qWait(260)
        self.assertTrue(player._rating_panel.isVisible())
        self.assertNotEqual(player.cursor().shape(), Qt.CursorShape.BlankCursor)
        self.assertEqual(player._idle_opacity, 1)
        self.assertEqual(wizard._player_cells[0].text(), "8.5")
        self.assertEqual(player.cover.mapTo(player, QPoint()), cover)
        self.assertEqual(player.progress.mapTo(player, QPoint()), slider)

        player._show_track(1)
        self.assertEqual(player.title_label.text(), "Второй трек")
        self.assertEqual(player.artist_label.text(), "Другой исполнитель")
        self.assertEqual(player._text_reveal._progress, 0.0)
        self.assertTrue(player._rating_panel.isVisible())
        self.assertEqual(wizard._player_cells[0].text(), "")
        QTest.qWait(650)
        self.assertEqual(player._text_reveal._progress, 1.0)
        self.assertEqual(player._rating_reveal._progress, 1.0)
        self.assertTrue(player.cover.isVisible())
        self.assertEqual(player.cover.mapTo(player, QPoint()), cover)
        wizard._close_player()
        self.assertFalse(player._cursor_timer.isActive())

    def test_ratings_remain_editable_at_the_end_of_the_track(self) -> None:
        wizard, player = self.open_player(position=40_000)
        with patch("app.ui.pages.listen_and_rate.QCursor") as cursor:
            cursor.pos.return_value = player._cursor
            player._last_activity = monotonic() - 5.1
            player._check_idle()
            self.assertTrue(wait_for(lambda: not player.rating_area.isVisible()))

            # Progress alone keeps the controls hidden. The new pause status wakes them.
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 84_000, 90_000, True, True))
            self.assertTrue(player._idle)
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 87_000, 90_000, False, True))
            self.assertEqual(player._phase, "gate")
            self.assertFalse(player._idle)
            self.assertTrue(wait_for(lambda: player._idle_opacity == 1.0))

        player._on_media_result(player._generation, "tail", None, True, "")
        self.assertEqual(player._phase, "tail")
        self.assertTrue(player.cover.isVisible())
        self.assertTrue(player.rating_area.isVisible())
        field = wizard._player_cells[0]
        self.assertTrue(field.isEnabled())
        QTest.keyClicks(field, "8.5")
        self.assertEqual(wizard._cells[0][0].text(), "8.5")

    def test_next_track_reuses_client(self) -> None:
        wizard, player = self.open_player(position=40_000)
        first, second = player._queue
        finished = MediaSnapshot(first.title, first.artists[0], 90_000, 90_000, False)
        with (patch("app.ui.pages.listen_and_rate.launch_yandex_desktop") as launch,
              patch.object(player, "_call", return_value=True) as media):
            player._request_track()
            player._open_client()
            player._request_track()
            launch.assert_called_once_with(first.uri)
            player._phase = "tail"
            player._observe(finished)
            self.assertEqual(player._index, 1)
            self.assertEqual(player._phase, "waiting")
            media.reset_mock()
            player._observe(finished)
            media.assert_not_called()
            player._track_change = monotonic() - 1, 0, "next"
            player._observe(MediaSnapshot("Другой трек", "Исполнитель", 0, 90_000, True))
            media.assert_not_called()
            player._observe(finished)
            player._observe(finished)
            media.assert_called_once_with("next", first)
            player._on_media_result(player._generation, "next", finished, False, "")
            self.assertEqual(player._phase, "waiting")
            player._request_track()
            launch.assert_called_once_with(first.uri)
            player._observe(MediaSnapshot(second.title, second.artists[0], 0, 90_000, True))
            self.assertEqual(player._phase, "playing")
            wizard._close_player()

    def test_skip_during_playback_and_at_rating_gate(self) -> None:
        wizard, player = self.open_player(position=40_000)
        first, second = player._queue
        wizard._player_cells[0].setText("8.5")
        with (patch("app.ui.pages.listen_and_rate.launch_yandex_desktop") as launch,
              patch.object(player, "_call", return_value=True) as transport):
            player._request_track()
            player._observe(MediaSnapshot(first.title, first.artists[0], 40_000, 90_000, True))
            self.assertTrue(player.next_button.isEnabled())
            player.next_button.click()
            self.assertEqual(player._index, 1)
            self.assertEqual(player.title_label.text(), second.title)
            transport.reset_mock()
            player._observe(MediaSnapshot(first.title, first.artists[0], 40_000, 90_000, True))
            transport.assert_called_once_with("skip", first)
            player._on_media_result(player._generation, "skip", None, True, "")
            player._observe(MediaSnapshot(second.title, second.artists[0], 0, 90_000, True))
            player._observe(MediaSnapshot(second.title, second.artists[0], 87_000, 90_000, False))
            self.assertEqual(player._phase, "gate")
            player.set_rating_error(True)
            self.assertTrue(player.next_button.isEnabled())
            player.next_button.click()
            self.assertFalse(player.isVisible())
            self.assertEqual(wizard._cells[0][0].text(), "8.5")
            launch.assert_not_called()

    def test_previous_track_restores_ratings_without_reopening_client(self) -> None:
        wizard, player = self.open_player(position=40_000)
        first, second = player._queue
        self.assertFalse(player.previous_button.isEnabled())
        wizard._player_cells[0].setText("8.5")
        second_snapshot = MediaSnapshot(second.title, second.artists[0], 0, 90_000, True)
        player._advance(second_snapshot)
        self.assertTrue(player.previous_button.isEnabled())
        wizard._player_cells[0].setText("6")
        with (patch("app.ui.pages.listen_and_rate.launch_yandex_desktop") as launch,
              patch.object(player, "_call", return_value=True) as transport,
              patch.object(player, "_start_autoplay") as autoplay):
            player.previous_button.click()
            self.assertEqual(player._index, 0)
            self.assertEqual(player.title_label.text(), first.title)
            self.assertEqual(wizard._player_cells[0].text(), "8.5")
            self.assertEqual(wizard._cells[1][0].text(), "6")
            self.assertFalse(player.previous_button.isEnabled())
            self.assertFalse(player._waiting_to_open)
            transport.reset_mock()
            player._observe(second_snapshot)
            player._observe(second_snapshot)
            transport.assert_called_once_with("previous", second)
            player._on_media_result(player._generation, "previous", second_snapshot, False, "")
            player._observe(second_snapshot)
            autoplay.assert_called_once_with(first)
            player._observe(MediaSnapshot(first.title, first.artists[0], 0, 90_000, True))
            self.assertEqual(player._phase, "playing")
            launch.assert_not_called()

    def test_player_transport_shortcuts(self) -> None:
        _, player = self.open_player(position=40_000)
        player._set_link_visible(False)
        player._show_track(0)
        player._observe(MediaSnapshot("Первый трек", "Исполнитель", 40_000, 90_000, True, True))
        player.setFocus()
        with patch.object(player, "_call", return_value=True) as media:
            player._set_idle(True)
            QTest.keyClick(player, Qt.Key.Key_Space)
            self.assertFalse(player._idle)
            media.assert_called_once_with("pause")
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 40_000, 90_000, False, True))
            QTest.keyClick(player, Qt.Key.Key_Space)
            media.assert_called_with("play")
            QTest.keyClick(player, Qt.Key.Key_Right)
            media.assert_called_with("seek", seek_ms=45_000)
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 45_000, 90_000, True, True))
            QTest.keyClick(player, Qt.Key.Key_Left)
            media.assert_called_with("seek", seek_ms=40_000)
            # Сначала клиент подтверждает предыдущую перемотку, затем трек идёт дальше.
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 40_000, 90_000, True, True))
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 85_000, 90_000, True, True))
            QTest.keyClick(player, Qt.Key.Key_Right)
            media.assert_called_with("seek", seek_ms=87_000)
        with patch.object(player, "_request_track") as change:
            QTest.keyClick(player, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
            repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right,
                               Qt.KeyboardModifier.ShiftModifier, "", True)
            QApplication.sendEvent(player, repeat)
            change.assert_not_called()
            QTest.keyClick(player, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier)
            change.assert_called_once_with(from_index=0, action="skip")
            self.assertEqual(player._index, 1)
            QTest.keyClick(player, Qt.Key.Key_Left, Qt.KeyboardModifier.ShiftModifier)
            change.assert_called_with(from_index=1, action="previous")
            self.assertEqual(player._index, 0)

    def test_notes_and_lyrics_keys_in_both_layouts(self) -> None:
        wizard, player = self.open_player(position=40_000)
        player._set_link_visible(False)
        self.window.activateWindow()
        player.setFocus()
        self.assertTrue(wait_for(player.hasFocus))
        requests = []
        wizard.notes_requested.connect(lambda *args: requests.append(args))
        QTest.keyClick(player, Qt.Key.Key_N)
        QApplication.sendEvent(player, QKeyEvent(QEvent.Type.KeyPress, ord("Т"),
                                                 Qt.KeyboardModifier.NoModifier, "т"))
        self.assertEqual(requests, [(player._album, 0, 40_000, 90_000)] * 2)
        with patch.object(player._lyrics_client, "load") as load:
            QTest.keyClick(player, Qt.Key.Key_L)
            self.assertTrue(player._lyrics_open)
            load.assert_called_once()
            QApplication.sendEvent(player, QKeyEvent(QEvent.Type.KeyPress, ord("Д"),
                                                     Qt.KeyboardModifier.NoModifier, "д"))
            self.assertFalse(player._lyrics_open)

    def test_player_shortcuts_leave_inputs_alone(self) -> None:
        wizard, player = self.open_player()
        self.window.activateWindow()
        requests = []
        wizard.notes_requested.connect(lambda *args: requests.append(args))
        player.album_link.setFocus()
        self.assertTrue(wait_for(player.album_link.hasFocus))
        with patch.object(player, "_call") as media, patch.object(player._lyrics_client, "load") as load:
            QTest.keyClicks(player.album_link, "n l")
            self.assertEqual(player.album_link.text(), "n l")
            cell = wizard._player_cells[0]
            cell.setFocus()
            self.assertTrue(wait_for(cell.hasFocus))
            QTest.keyClicks(cell, "8.5")
            QTest.keyClick(cell, Qt.Key.Key_Left)
            self.assertEqual(cell.cursorPosition(), 2)
            self.assertEqual(wizard._cells[0][0].text(), "8.5")
            QTest.keyClick(cell, Qt.Key.Key_N)
            QTest.keyClick(cell, Qt.Key.Key_L)
            player.setFocus()
            QTest.keyClick(player, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(player, Qt.Key.Key_L, Qt.KeyboardModifier.AltModifier)
            self.assertEqual(requests, [])
            self.assertEqual(player._index, 0)
            media.assert_not_called()
            load.assert_not_called()

    def test_fullscreen_button_and_exit_restore_window(self) -> None:
        self.window.setGeometry(47, 63, 921, 618)
        wizard, player = self.open_player(position=40_000)
        original_geometry = self.window.geometry()
        generation = player._generation
        wizard._player_cells[0].setText("8.5")
        self.assertLess(player.fullscreen_button.x(), player.pause_button.x())
        player.fullscreen_button.click()
        self.assertTrue(wait_for(self.window.isFullScreen))
        self.assertEqual(player.fullscreen_button.accessibleName(), "Выйти из полноэкранного режима")
        set_state = self.window.setWindowState

        def restore_with_intermediate_geometry(state):
            self.assertFalse(self.window.updatesEnabled())
            set_state(state)
            self.window.setGeometry(0, 0, 700, 550)

        with patch.object(self.window, "setWindowState", side_effect=restore_with_intermediate_geometry):
            player.fullscreen_button.click()
        self.assertTrue(wait_for(self.window.updatesEnabled))
        self.assertFalse(self.window.isFullScreen())
        self.assertFalse(self.window.isMaximized())
        self.assertEqual(self.window.geometry(), original_geometry)
        self.assertIs(wizard._surface.currentWidget(), player)
        self.assertEqual(player._generation, generation)

        self.window.activateWindow()
        player.album_link.setFocus()
        self.assertTrue(wait_for(player.album_link.hasFocus))
        QTest.keyClicks(player.album_link, "f")
        self.assertEqual(player.album_link.text(), "f")
        self.assertFalse(self.window.isFullScreen())
        player._set_link_visible(False)
        QTest.keyClick(player, Qt.Key.Key_F, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(self.window.isFullScreen())
        self.window.setGeometry(80, 46, 953, 602)
        original_geometry = self.window.geometry()
        player._set_idle(True)
        self.assertTrue(wait_for(lambda: player.cursor().shape() == Qt.CursorShape.BlankCursor))
        QTest.keyClick(player, Qt.Key.Key_F)
        self.assertTrue(wait_for(self.window.isFullScreen))
        self.assertFalse(player._idle)
        russian_f = QKeyEvent(QEvent.Type.KeyPress, ord("А"), Qt.KeyboardModifier.NoModifier, "а")
        QApplication.sendEvent(player.pause_button, russian_f)
        self.assertTrue(wait_for(self.window.updatesEnabled))
        self.assertFalse(self.window.isFullScreen())
        self.assertEqual(self.window.geometry(), original_geometry)
        self.assertIs(wizard._surface.currentWidget(), player)
        self.assertEqual(player._generation, generation)

        player.fullscreen_button.click()
        self.assertTrue(wait_for(self.window.isFullScreen))
        self.window.activateWindow()
        QTest.qWait(40)
        QTest.keyClick(player.album_link, Qt.Key.Key_Escape)
        self.assertTrue(wait_for(self.window.updatesEnabled))
        self.assertFalse(self.window.isFullScreen())
        self.assertEqual(self.window.geometry(), original_geometry)
        self.assertIs(wizard._surface.currentWidget(), player)
        self.assertEqual(player.progress.value(), 40_000)
        self.assertEqual(wizard._player_cells[0].text(), "8.5")

        self.window.showMaximized()
        self.assertTrue(wait_for(lambda: self.window.isMaximized() and self.window.size() != original_geometry.size()))
        maximized_geometry = self.window.geometry()
        player.fullscreen_button.click()
        self.assertTrue(wait_for(self.window.isFullScreen))
        player._set_idle(True)
        self.assertTrue(wait_for(lambda: player.cursor().shape() == Qt.CursorShape.BlankCursor))
        player.closed.emit()
        self.assertTrue(wait_for(self.window.updatesEnabled))
        self.assertFalse(self.window.isFullScreen())
        self.assertTrue(self.window.isMaximized())
        self.assertEqual(self.window.geometry(), maximized_geometry)
        self.assertTrue(wizard.steps.isVisible())
        self.assertNotEqual(player.cursor().shape(), Qt.CursorShape.BlankCursor)

    def test_wave_color_and_feathering(self) -> None:
        _, player = self.open_player()
        QTest.qWait(30)
        player._waves._levels = (1.0,) * BANDS
        image = player.grab().toImage()
        background = theme.themed_color(theme.BG_MAIN)
        accent = theme.themed_color(theme.ACCENT)
        half_accent = QColor(*(round((base + wave) / 2)
                               for base, wave in zip(background.getRgb()[:3], accent.getRgb()[:3])))
        self.assertEqual(image.pixelColor(320, 370).getRgb(), background.getRgb())
        self.assertEqual(image.pixelColor(320, image.height() - 1).getRgb(), background.getRgb())
        for actual, expected in zip(image.pixelColor(320, 500).getRgb(), half_accent.getRgb()):
            self.assertAlmostEqual(actual, expected, delta=5)
        near_edge = image.pixelColor(2, 500)
        self.assertLess(abs(near_edge.red() - background.red()), 12)
        player._set_idle(True)
        self.assertTrue(wait_for(lambda: not player.status.isVisible()))
        self.assertEqual(player.grab().toImage().pixelColor(320, 500).getRgb(),
                         image.pixelColor(320, 500).getRgb())

    def test_spotify_playback_and_choice(self) -> None:
        wizard, player = self.open_player(provider="spotify")
        self.assertIsInstance(player._backend, SpotifyDesktopSession)
        self.assertIn("Spotify", player.album_link.placeholderText())
        self.assertEqual(player._waves._source[2], SPOTIFY_PACKAGE)
        self.assertTrue(_is_spotify_app("Spotify.exe"))
        self.assertTrue(_is_spotify_app(f"{SPOTIFY_PACKAGE}!Spotify"))
        self.assertFalse(_is_spotify_app("browser.exe"))
        self.assertFalse(_is_spotify_app(SPOTIFY_PACKAGE + "-other!Spotify"))
        player.album_link.setText("https://open.spotify.com/album/4LH4d3cOWNNsVw41Gqt2kv")
        with (patch("app.ui.pages.listen_and_rate.launch_spotify_desktop") as launch,
              patch.object(player, "_call", return_value=True) as transport):
            player.load_button.click()
            with patch("app.ui.pages.listen_and_rate.try_start_desktop_track", return_value=False) as probe:
                player._observe(None)
                self.assertTrue(wait_for(lambda: launch.called))
                self.assertEqual(probe.call_args.kwargs, {"wait_for_window": False})
            launch.assert_called_once_with("spotify:album:4LH4d3cOWNNsVw41Gqt2kv")
            self.assertFalse(player.album_link.isVisible())
            self.assertEqual(player._queue[0].artists, ("Исполнитель",))
            with patch("app.ui.pages.listen_and_rate.try_start_desktop_track", return_value=True) as autoplay:
                player._autoplay_at = monotonic() - 1
                previous = MediaSnapshot("Предыдущий трек", "Исполнитель", 0, 90_000, False)
                player._observe(previous)
                self.assertTrue(wait_for(lambda: autoplay.called))
                player._observe(previous)
                autoplay.assert_called_once()
                provider, expected, album_name, cancellation = autoplay.call_args.args
                self.assertEqual(provider, "spotify")
                self.assertEqual(expected, player._queue[0])
                self.assertEqual(autoplay.call_args.kwargs, {"wait_for_window": True})
                self.assertEqual(album_name, wizard._album.title)
                self.assertFalse(cancellation.is_set())
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 84_000, 90_000, True, True))
            self.assertTrue(cancellation.is_set())
            self.assertTrue(player.rating_area.isVisible())
            self.assertTrue(player.progress.isEnabled())
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 87_000, 90_000, False, True))
            self.assertEqual(player._phase, "gate")
            player.pause_button.click()
            self.assertEqual(transport.call_args.args, ("tail",))
            player._on_media_result(player._generation, "tail", None, True, "")
            player._observe(MediaSnapshot("Второй трек", "Другой исполнитель", 0, 90_000, True, True))
            launch.assert_called_once()
            self.assertEqual(player._index, 1)
            self.assertTrue(wait_for(lambda: not wizard._player_cells[0].visibleRegion().isEmpty()))
            player.previous_button.click()
            transport.reset_mock()
            player._observe(MediaSnapshot("Второй трек", "Другой исполнитель", 0, 90_000, True, True))
            transport.assert_called_once_with("previous", player._queue[1])
            player._on_media_result(player._generation, "previous", None, True, "")
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 0, 90_000, True, True))
            self.assertEqual(player._phase, "playing")
            launch.assert_called_once()
            wizard._close_player()

        wizard.btn_listen.click()
        self.assertTrue(wizard._playback_choice.isVisible())
        QTest.qWait(250)
        chooser = wizard._playback_choice
        self.assertEqual(chooser.size(), wizard.size())
        self.assertEqual(chooser.geometry().topLeft(), wizard.mapToGlobal(QPoint()))
        self.assertFalse(chooser._background.isNull())
        self.assertLessEqual((chooser.card.geometry().center() - chooser.rect().center()).manhattanLength(), 2)
        self.assertEqual(chooser.grab().toImage().pixelColor(0, 0).alpha(), 255)
        wizard._playback_choice.back_button.click()
        self.assertFalse(player.isVisible())
        self.assertTrue(wizard.steps.isVisible())
        wizard._album.source_id = "spotify:4LH4d3cOWNNsVw41Gqt2kv"
        with (patch("app.ui.pages.listen_and_rate.launch_spotify_desktop") as launch,
              patch("app.ui.pages.listen_and_rate.try_start_desktop_track", return_value=False),
              patch.object(player, "_call", return_value=True)):
            wizard.btn_listen.click()
            wizard._playback_choice.spotify_button.click()
            player._observe(None)
            self.assertTrue(wait_for(lambda: launch.called))
            launch.assert_called_once_with("spotify:album:4LH4d3cOWNNsVw41Gqt2kv")
            self.assertFalse(player.album_link.isVisible())
            wizard._close_player()

    def test_spotify_desktop_uses_registered_uri_argument(self) -> None:
        executable = Path(sys.executable)
        uri = "spotify:album:4LH4d3cOWNNsVw41Gqt2kv"
        with (patch("app.services.spotify_playback.sys.platform", "win32"),
              patch("app.services.spotify_playback.spotify_executable_paths", return_value=(executable,)),
              patch("app.services.spotify_playback.launch_without_activation", return_value=True) as start):
            launch_spotify_desktop(uri)
        start.assert_called_once_with(executable, [f"--protocol-uri={uri}"])

    def test_yandex_autoplay_and_foreground_guard(self) -> None:
        wizard, player = self.open_player(position=40_000)
        track = PlaybackTrack("yandexmusic://album/12/track/34", "Первый трек", "Первый трек",
                              ("Исполнитель",), 90_000)
        player._queue[0] = track
        with (patch("app.ui.pages.listen_and_rate.lock_foreground_for_launch", return_value=True) as lock,
              patch("app.ui.pages.listen_and_rate.unlock_foreground_after_launch") as unlock,
              patch("app.ui.pages.listen_and_rate.keep_launch_in_background", return_value=True),
              patch("app.ui.pages.listen_and_rate.launch_yandex_desktop") as launch,
              patch("app.ui.pages.listen_and_rate.try_start_desktop_track", return_value=False) as autoplay,
              patch.object(player, "_call", return_value=True)):
            player._request_track()
            player._observe(None)
            self.assertTrue(wait_for(lambda: launch.called))
            launch.assert_called_once_with("yandexmusic://album/12")
            lock.assert_called_once()
            self.assertTrue(player._foreground_timer.isActive())
            autoplay.reset_mock()
            autoplay.return_value = True
            player._autoplay_at = monotonic() - 1
            player._observe(None)
            self.assertTrue(wait_for(lambda: autoplay.called))
            provider, expected, album_name, cancellation = autoplay.call_args.args
            self.assertEqual((provider, expected, album_name), ("yandex", track, wizard._album.title))
            self.assertEqual(autoplay.call_args.kwargs, {"wait_for_window": True})
            player._observe(MediaSnapshot("Первый трек", "Исполнитель", 1000, 90_000, True))
            unlock.assert_called_once()
            self.assertFalse(player._foreground_timer.isActive())
            self.assertTrue(cancellation.is_set())
            wizard._close_player()

    def test_autoplay_reuses_album_already_open_in_client(self) -> None:
        wizard, player = self.open_player(position=40_000)
        with (patch("app.ui.pages.listen_and_rate.launch_yandex_desktop") as launch,
              patch("app.ui.pages.listen_and_rate.try_start_desktop_track", return_value=True) as autoplay,
              patch.object(player, "_call", return_value=True)):
            player._request_track()
            player._observe(None)
            self.assertTrue(wait_for(lambda: player._client_opened))
            self.assertFalse(player._waiting_to_open)
            self.assertEqual(autoplay.call_args.kwargs, {"wait_for_window": False})
            launch.assert_not_called()
            wizard._close_player()

    def test_yandex_desktop_enables_renderer_accessibility(self) -> None:
        executable = Path(sys.executable)
        uri = "yandexmusic://album/12"
        with (patch("app.services.yandex_playback.yandex_executable_paths", return_value=(executable,)),
              patch("app.services.yandex_playback.launch_without_activation", return_value=True) as start):
            launch_yandex_desktop(uri)
        start.assert_called_once_with(executable, ["--enable-features=UiaProvider",
                                                   "--force-renderer-accessibility", uri])

    def test_status_timer_and_hover(self) -> None:
        _, player = self.open_player()
        status = player.status
        self.assertEqual(status._timer.interval(), 5000)
        status._timer.setInterval(120)
        status.setText("Первый статус")
        self.assertTrue(status._label.isVisible())
        for _ in range(3):
            QTest.qWait(50)
            status.setText("Первый статус")
        self.assertTrue(wait_for(lambda: status._indicator.arrow_visible))
        self.assertFalse(status._label.isVisible())
        QApplication.sendEvent(status._indicator, QEnterEvent(QPointF(), QPointF(), QPointF()))
        self.assertTrue(status._label.isVisible())
        self.assertFalse(status._indicator.arrow_visible)
        QApplication.sendEvent(status._indicator, QEvent(QEvent.Type.Leave))
        self.assertFalse(status._label.isVisible())
        self.assertTrue(status._indicator.arrow_visible)
        status.setText("Новый статус")
        self.assertTrue(status._label.isVisible())
        self.assertTrue(status._timer.isActive())


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
