"""Exercise the cloud upload dialog and its HTTP contract with an isolated library."""

import base64
import json
import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

from shiboken6 import isValid
from PySide6.QtCore import QBuffer, QEvent, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QWidget

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Run this check through checks/run.py.")
sys.path.insert(0, str(ROOT))

from app.models import AlbumDraft, ArtistDraft, TrackDraft
from app.services.cloud_library import ANNUAL_RECAPS, SHARED_ARTWORK, SHARED_STATUS, SHARED_UPLOAD, CloudError, CloudLibrary, CloudSession
from app.services.shared_library import baseline, comparison_items, download_plan, upload_plan
from app.store import COVERS_DIR, MusicStore, STORE
from app.theme import BG_MAIN, apply_theme, themed_color
from app.ui.dialogs.cloud_upload_dialog import CloudUploadDialog
from app.ui.main_window import MainWindow

USER_ID = "33d07720-0f58-45c2-aa60-4767541747c2"
TOKEN = "mock-user-session"
REFRESH_TOKEN = "mock-refresh-session"
OTHER_ID = "ad40a647-7db0-4ce5-b96a-d0d34ed08bde"
OTHER_TOKEN = "second-user-session"
MEMBERS = {USER_ID: "Участник", OTHER_ID: "Володя"}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == ANNUAL_RECAPS:
            if self.headers.get("Authorization") in (f"Bearer {TOKEN}", f"Bearer {OTHER_TOKEN}"):
                self.reply(200, getattr(self.server, "recaps", []))
            else:
                self.reply(401, {})
            return
        digest = self.path.rsplit("/", 1)[-1]
        if self.path.startswith(SHARED_ARTWORK.replace("/object/", "/object/authenticated/")) and digest in self.server.images:
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.server.images[digest])
        else:
            self.reply(404, {})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("apikey") != "mock-public-key":
            self.reply(401, {})
        elif self.path == "/auth/v1/signup":
            self.reply(200, {"id": USER_ID})
        elif self.path == "/auth/v1/resend":
            if json.loads(body) == {"type": "signup", "email": "test@example.test"}:
                self.server.resend_count += 1
                self.reply(200, {})
            else:
                self.reply(400, {})
        elif self.path == "/auth/v1/verify":
            if json.loads(body) == {"type": "email", "email": "test@example.test", "token": "012345"}:
                self.server.confirmed = True
                self.reply(200, {"user": {"id": USER_ID}, "access_token": TOKEN, "refresh_token": REFRESH_TOKEN})
            else:
                self.reply(403, {"error_code": "otp_expired"})
        elif self.path == "/auth/v1/token?grant_type=password":
            if json.loads(body) == {"email": "test@example.test", "password": "test-cloud-password"}:
                if self.server.confirmed:
                    self.reply(200, {"user": {"id": USER_ID}, "access_token": TOKEN})
                else:
                    self.reply(400, {"error_code": "email_not_confirmed"})
            else:
                self.reply(400, {"error_code": "invalid_credentials"})
        elif self.path == "/auth/v1/token?grant_type=refresh_token":
            if json.loads(body) == {"refresh_token": REFRESH_TOKEN}:
                self.server.refreshes += 1
                self.reply(200, {"user": {"id": USER_ID}, "access_token": TOKEN, "refresh_token": REFRESH_TOKEN})
            else:
                self.reply(400, {"error_code": "refresh_token_not_found"})
        elif self.headers.get("Authorization") not in (f"Bearer {TOKEN}", f"Bearer {OTHER_TOKEN}"):
            self.reply(401, {})
        elif self.path.startswith(f"{SHARED_ARTWORK}/"):
            self.server.images[self.path.rsplit("/", 1)[1]] = body
            self.reply(200, {})
        elif self.path == SHARED_STATUS:
            if self.server.missing_schema:
                self.reply(404, {"code": "PGRST202"})
                return
            status = {"revision": str(self.server.revision), "has_data": bool(self.server.items),
                      "members": [{"id": member, "name": name} for member, name in MEMBERS.items()]}
            if json.loads(body)["p_download"]:
                status.update(shared=list(self.server.items.values()), personal=[])
            self.reply(200, status)
        elif self.path == SHARED_UPLOAD:
            if self.server.fail_upload:
                self.reply(500, {})
                return
            self.server.upload_count += 1
            self.server.revision += 1
            for item in json.loads(body)["p_items"]:
                self.server.items[item["kind"], item["item_id"]] = {**item, "updated_at": "2026-11-20T11:00:00+00:00"}
            self.reply(204)
        else:
            self.reply(404, {})

    def reply(self, status, payload=None) -> None:
        data = json.dumps(payload).encode() if payload is not None else b""
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:
        pass


def wait_for(predicate) -> bool:
    for _ in range(220):
        if predicate():
            return True
        QTest.qWait(20)
    return False


class CloudUploadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.qt = QApplication([])
        apply_theme(cls.qt)

    def test_late_cloud_responses_after_window_deletion(self) -> None:
        # Задерживаем ответ до уничтожения родительского окна. Future передаёт
        # исключение из фонового потока в тест вместо вывода только в консоль.
        for case in ("success", "failure", "renew", "progress", "operation"):
            with self.subTest(case=case), ThreadPoolExecutor(max_workers=1) as workers:
                parent = QWidget()
                dialog = CloudUploadDialog(parent)
                dialog._session = CloudSession(USER_ID, TOKEN)
                cloud = Mock()
                dialog._cloud = cloud
                entered, release = Event(), Event()
                report = dialog._progress_reporter()
                done = Mock()

                def delayed(*_args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Не дождались удаления окна")
                    if case == "failure":
                        raise CloudError("Offline")
                    if case == "renew":
                        return CloudSession(USER_ID, "fresh")
                    if case == "progress":
                        report(1, 2)
                    return {"members": []}

                cloud.renew.return_value = dialog._session
                if case == "renew":
                    cloud.renew.side_effect = delayed
                else:
                    cloud.shared_status.side_effect = delayed
                with patch("app.ui.dialogs.cloud_upload_dialog.QThreadPool") as pool:
                    if case in ("operation", "progress"):
                        dialog._run("", delayed, done)
                    else:
                        dialog.poll()
                    run = pool.globalInstance.return_value.start.call_args.args[0]
                    future = workers.submit(run)
                    try:
                        self.assertTrue(entered.wait(3))
                        parent.deleteLater()
                        self.qt.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                        self.assertFalse(isValid(dialog))
                    finally:
                        release.set()
                    future.result(timeout=3)
                self.qt.processEvents()
                done.assert_not_called()
                cloud.annual_recaps.assert_not_called()
                if case == "renew":
                    cloud.shared_status.assert_not_called()

    def test_monitoring_survives_dialog_close_but_stops_on_exit(self) -> None:
        window = MainWindow()
        self.addCleanup(window.close)
        dialog = window._cloud_upload
        window.show()
        dialog._session = CloudSession(USER_ID, TOKEN)
        dialog._cloud = Mock()
        dialog._cloud.renew.return_value = dialog._session
        dialog._cloud.shared_status.return_value = {
            "members": [{"id": USER_ID, "name": "Участник"}], "shared": [], "personal": [],
        }
        dialog._cloud.annual_recaps.return_value = {}
        dialog.start_monitoring()
        self.assertTrue(wait_for(lambda: dialog.confirm_title.text() == "Базы совпадают"))
        dialog.fetch_close_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog._poll_timer.isActive())
        self.assertTrue(wait_for(lambda: not dialog._polling))
        dialog._cloud.shared_status.return_value = {"members": [{"id": USER_ID, "name": "Новое имя"}]}
        dialog.poll()
        self.assertTrue(wait_for(lambda: dialog.members().get(USER_ID) == "Новое имя"))
        window.close()
        self.assertFalse(dialog._poll_timer.isActive())

    def test_annual_recaps_load_for_each_account_without_local_files(self) -> None:
        cover = QImage(4, 4, QImage.Format.Format_RGB32)
        cover.fill(0xFF5588BB)
        buffer = QBuffer()
        self.assertTrue(buffer.open(QIODevice.OpenModeFlag.WriteOnly))
        self.assertTrue(cover.save(buffer, "PNG"))

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.items, server.revision, server.missing_schema = {}, 0, False
            server.recaps = [{"year": 2025, "albums": [{
                "title": "Общий альбом", "artists": ["Группа"], "tracks": ["Трек"],
                "ratings": [[11, 6]], "participants": list(MEMBERS.values()),
                "participant_ids": list(MEMBERS), "cover_path": "ignored.png",
                "cover_data": base64.b64encode(buffer.data().data()).decode("ascii"),
            }]}]
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            window = MainWindow()
            dialog = window._cloud_upload
            try:
                self.assertFalse(window._recap_directory.exists())
                self.assertIsNone(window.top_bar.logo.year)
                dialog._cloud = CloudLibrary(f"http://127.0.0.1:{server.server_port}", "mock-public-key")
                dialog._save_session(CloudSession(USER_ID, TOKEN))
                window.show()
                window.start_cloud()
                self.assertTrue(wait_for(lambda: window.top_bar.logo.year == 2025))
                dialog.fetch_close_button.click()
                window._open_recap_year(2025)
                screen = window._annual_recap
                self.assertTrue(screen.isVisible())
                self.assertEqual(screen.recap.album_count, 1)
                self.assertEqual(screen.recap.best_album.score, 8.5)
                self.assertIsNone(screen.recap.best_album.cover)
                self.assertTrue(screen._cover(screen.recap.best_album, 32).has_photo())
                self.assertEqual(screen.recap.personal.top_tracks[0].score, 11)
                screen.close_button.click()
                self.assertTrue(wait_for(lambda: not screen.isVisible()))

                dialog._save_session(CloudSession(OTHER_ID, OTHER_TOKEN))
                self.assertIsNone(window.top_bar.logo.year)
                dialog.poll()
                self.assertTrue(wait_for(lambda: window.top_bar.logo.year == 2025))
                window._open_recap_year(2025)
                self.assertEqual(screen.recap.best_album.score, 8.5)
                self.assertEqual(screen.recap.personal.top_tracks[0].score, 6)
                self.assertEqual(STORE.albums, [])
                self.assertFalse(window._recap_directory.exists())
            finally:
                dialog._poll_timer.stop()
                dialog._save_session(None)
                window.close()
                server.shutdown()
                thread.join()

    def test_excluded_track_and_legacy_rater_sync(self) -> None:
        album = STORE.add_album(AlbumDraft(title="Слияние", tracks=[
            TrackDraft("Первый"), TrackDraft("Второй"), TrackDraft("Третий")]))
        try:
            STORE.rate_album(album, ["Chikoma", "Володя"],
                             [[6, 9], [7, None], [8, 8]], rater_ids=[None, OTHER_ID])
            self.assertEqual(STORE.update_rater_names(MEMBERS), {album.id})
            self.assertEqual(album.ratings.rater_names, ["Володя"])
            self.assertEqual(album.ratings.rater_ids, [OTHER_ID])
            self.assertEqual(album.ratings.values, [[9], [7], [8]])

            STORE.rate_album(album, ["Володя"], [[9], [7], [8]],
                             rater_ids=[OTHER_ID], excluded_tracks={2})
            self.assertEqual(album.rating, 8)
            self.assertEqual(album.ratings.values, [[9], [7], [None]])
            reopened = MusicStore()
            try:
                self.assertEqual(reopened.albums[0].excluded_tracks, {2})
            finally:
                reopened._conn.close()
            status = {"shared": [], "personal": [],
                      "members": [{"id": uid, "name": name} for uid, name in MEMBERS.items()]}
            items, _, _, _ = upload_plan(STORE, status, {})
            status["shared"] = [item.record() for item in items]
            receiver = SimpleNamespace(albums=[], artists=[], resolve=STORE.resolve)
            restored, _, _, _ = download_plan(None, None, receiver, status, {})
            self.assertEqual(restored[0].excluded_tracks, {2})
            self.assertEqual(restored[0].ratings.values, [[9], [7], [None]])
        finally:
            STORE.delete_album(album)

    def test_preview_upload_and_retry(self) -> None:
        album = STORE.add_album(AlbumDraft(title="Проверка облака", artists=[ArtistDraft("Исполнитель")],
                                          tracks=[TrackDraft("Трек")]))
        STORE.rate_album(album, ["Участник"], [[8.5]])
        COVERS_DIR.mkdir(exist_ok=True)
        (COVERS_DIR / "sample.png").write_bytes(b"fixture image")
        STORE.set_album_cover(album, "data/covers/sample.png")
        outside = ROOT / "local-only.png"
        outside.write_bytes(b"outside app artwork folder")
        STORE.add_artist("Исполнитель").photo_path = str(outside)

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.items, server.images, server.upload_count, server.fail_upload = {}, {}, 0, True
            server.revision = 0
            server.refreshes = 0
            server.confirmed, server.resend_count = False, 0
            server.missing_schema = True
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            window = MainWindow()
            try:
                window.show()
                window.sidebar.btn_cloud_upload.click()
                dialog = window._cloud_upload
                dialog._cloud = CloudLibrary(f"http://127.0.0.1:{server.server_port}", "mock-public-key")
                self.assertTrue(dialog.isVisible())
                dialog.preview_button.click()
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.preview))
                self.assertEqual([dialog.tree.topLevelItem(i).childCount() for i in range(3)], [1, 1, 1])
                self.assertIn("8.5", dialog.tree.topLevelItem(2).child(0).text(0))
                self.assertEqual(server.upload_count, 0)
                dialog.preview_upload_button.click()
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.sign_in))
                self.assertEqual({button.text() for button in dialog.sign_in.findChildren(QPushButton)},
                                 {"Назад", "Создать аккаунт", "Войти"})

                dialog.email.setText("test@example.test")
                dialog.password.setText("test-cloud-password")
                self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Password)
                dialog.password_visibility.trigger()
                self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Normal)
                self.assertEqual(dialog.password.displayText(), "test-cloud-password")
                dialog.password_visibility.trigger()
                self.assertEqual(dialog.password.echoMode(), QLineEdit.EchoMode.Password)
                self.assertEqual(dialog.password.text(), "test-cloud-password")
                dialog._authenticate(register=True)
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.verify_email), dialog.status.text())
                dialog._show_sign_in()
                dialog.password.setText("test-cloud-password")
                dialog.password.returnPressed.emit()
                self.assertTrue(wait_for(lambda: "Почта ещё не подтверждена" in dialog.status.text()))
                self.assertIs(dialog.pages.currentWidget(), dialog.verify_email)
                dialog.email_code.setText("654321")
                dialog.email_code.returnPressed.emit()
                self.assertTrue(wait_for(lambda: "Код неверный или истёк" in dialog.status.text()))
                dialog._resend_code()
                self.assertTrue(wait_for(lambda: "Запрошено новое письмо" in dialog.status.text()))
                self.assertEqual(server.resend_count, 1)
                self.assertEqual(dialog.email_code.text(), "")
                dialog.email_code.setText("012345")
                dialog.email_code.returnPressed.emit()
                self.assertTrue(wait_for(lambda: "Почта подтверждена" in dialog.status.text()))
                self.assertIs(dialog.pages.currentWidget(), dialog.confirm)
                self.assertEqual(server.upload_count, 0)
                self.assertTrue(server.confirmed)
                dialog.yes_button.click()
                self.assertTrue(wait_for(lambda: "SQL Editor" in dialog.status.text()))
                self.assertEqual(server.upload_count, 0)
                server.missing_schema = False
                dialog.yes_button.click()
                self.assertTrue(wait_for(lambda: "HTTP 500" in dialog.status.text()))
                self.assertEqual(baseline(STORE), {})
                self.assertEqual(len(STORE.albums), 1)

                server.fail_upload = False
                progress = []
                dialog._progress_changed.connect(progress.append)
                dialog._show_confirm()
                dialog.yes_button.click()
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.upload_success))
                self.assertEqual(server.upload_count, 1)
                self.assertEqual(progress, [0, 33, 66])
                self.assertTrue(dialog.progress.isHidden())
                self.assertIn("Обновлено записей", dialog.status.text())
                self.assertTrue(dialog.upload_ok_button.isVisible())
                dialog.upload_ok_button.click()
                self.assertFalse(dialog.isVisible())
                self.assertEqual(set(kind for kind, _ in server.items), {"album", "artist", "rating"})
                self.assertEqual(len(server.images), 1)
                own_rating = f"{album.cloud_id}:{USER_ID}"
                self.assertEqual(list(server.items["rating", own_rating]["payload"]["scores"].values()), [8.5])
                self.assertEqual(server.items["rating", own_rating]["payload"]["name"], "Участник")
                self.assertNotIn("photo", server.items["artist", "Исполнитель"]["payload"])
                self.assertNotIn("password", json.dumps(list(server.items.values())))
                self.assertEqual(len(STORE.albums), 1)

                dialog.open()
                dialog.yes_button.click()
                self.assertTrue(wait_for(lambda: "Нет данных" in dialog.status.text()))
                self.assertEqual(server.upload_count, 1)

                dialog.reject()
                button = window.top_bar.cloud_button
                self.assertTrue(button.isEnabled())
                self.assertEqual(button.text(), "")
                self.assertFalse(button.icon().isNull())
                server.missing_schema = True
                with patch("app.ui.dialogs.cloud_upload_dialog._make_blurred") as blur:
                    button.click()
                blur.assert_not_called()
                self.assertEqual(dialog.confirm_title.text(), "Сравнивание...")
                self.assertIsNone(dialog._background)
                self.assertTrue(wait_for(lambda: "Возможно требуется VPN" in dialog.status.text()))
                self.assertTrue(dialog.fetch_close_button.isVisible())
                self.assertTrue(dialog.fetch_retry_button.isVisible())
                self.assertFalse(dialog.fetch_download_button.isVisible())
                server.missing_schema = False
                dialog.fetch_retry_button.click()
                self.assertTrue(wait_for(lambda: dialog.confirm_title.text() == "Базы совпадают"))
                self.assertTrue(dialog.fetch_close_button.isVisible())
                self.assertFalse(dialog.fetch_retry_button.isVisible())
                self.assertFalse(dialog.fetch_preview_button.isVisible())
                background = dialog.grab().toImage()
                expected_color = themed_color(BG_MAIN).rgba()
                self.assertEqual(background.pixel(12, 12), expected_color)
                self.assertEqual(background.pixel(background.width() - 13, background.height() - 13),
                                 expected_color)
                dialog.fetch_close_button.click()
                self.assertTrue(button.isEnabled())

                local_only = STORE.add_album(AlbumDraft(title="Только на этом ПК"))
                button.click()
                self.assertTrue(wait_for(lambda: dialog.confirm_title.text() == "Базы совпадают"))
                self.assertFalse(dialog.fetch_download_button.isVisible())
                dialog.fetch_close_button.click()

                # Same release created independently on another PC, with a different local ID.
                second_session = CloudSession(OTHER_ID, OTHER_TOKEN)
                second_album = replace(deepcopy(album), id="separate-local-id", cloud_id="", ratings=None, rating=None)
                second_store = SimpleNamespace(albums=[second_album], artists=STORE.artists, resolve=STORE.resolve)
                second_ratings = replace(album.ratings, rater_names=["Володя"], rater_ids=[OTHER_ID], values=[[7]])
                second_album.ratings = second_ratings
                state = dialog._cloud.shared_status(second_session, download=True)
                pending, _, _, _ = upload_plan(second_store, state, {})
                self.assertEqual([item.kind for item in pending], ["rating"])
                dialog._cloud.shared_upload(second_session, pending)
                self.assertEqual(sum(kind == "rating" for kind, _ in server.items), 2)
                self.assertIn(("rating", own_rating), server.items)

                button.click()
                self.assertTrue(wait_for(lambda: dialog.confirm_title.text() == "Базы не совпадают"))
                self.assertFalse(dialog.fetch_close_button.isVisible())
                self.assertFalse(dialog.fetch_tree.isVisible())
                self.assertEqual(STORE.albums[0].ratings.values, [[8.5]])
                dialog.fetch_preview_button.click()
                self.assertTrue(dialog.fetch_tree.isVisible())
                self.assertEqual(dialog.fetch_tree.topLevelItem(0).childCount(), 0)
                self.assertEqual(dialog.fetch_tree.topLevelItem(2).childCount(), 1)
                rating_change = dialog.fetch_tree.topLevelItem(2).child(0).text(0)
                self.assertIn("Володя", rating_change)
                self.assertIn("Только в облаке", rating_change)
                progress.clear()
                dialog.fetch_download_button.click()
                self.assertTrue(dialog.progress.isVisible())
                self.assertTrue(wait_for(lambda: not dialog.isVisible()))
                self.assertEqual(progress[0], 0)
                self.assertGreater(progress[-1], 0)
                self.assertTrue(dialog.progress.isHidden())
                self.assertTrue(button.isEnabled())
                album = STORE.albums[0]
                self.assertEqual(dict(zip(album.ratings.rater_ids, album.ratings.values[0])), {USER_ID: 8.5, OTHER_ID: 7})
                self.assertEqual(MusicStore().albums[0].ratings.rater_ids, album.ratings.rater_ids)
                saved_local = next(item for item in STORE.albums if item.id == local_only.id)
                self.assertEqual(saved_local.title, local_only.title)
                STORE.delete_album(saved_local)

                window.open_rate_album(album)
                wizard = window._rate_overlay
                self.assertTrue(MEMBERS.keys() <= wizard.rater_buttons.keys())
                self.assertTrue(all(wizard.rater_buttons[key].isChecked() for key in MEMBERS))
                wizard.rater_buttons["стёпа"].click()
                wizard.go_to_step(1)
                self.assertEqual(wizard._values, [[8.5, 7.0, None]])
                wizard._cells[0][0].setText("9")
                wizard._cells[0][2].setText("8")
                wizard._finish()
                self.assertEqual(dict(zip(album.ratings.rater_ids, album.ratings.values[0])),
                                 {USER_ID: 9.0, OTHER_ID: 7, None: 8.0})
                window.open_rate_album(album)
                self.assertTrue(wizard.rater_buttons["стёпа"].isChecked())
                for key in MEMBERS:
                    wizard.rater_buttons[key].click()
                    self.assertTrue(wizard._remove_overlay.isVisible())
                    wizard._remove_overlay.btn_exit.click()
                with patch.object(sys, "excepthook") as on_unhandled_error:
                    wizard.go_to_step(1)
                on_unhandled_error.assert_not_called()
                self.assertEqual(wizard._values, [[8.0]])
                wizard.hide()

                button.click()
                self.assertTrue(wait_for(lambda: dialog.confirm_title.text() == "Базы совпадают"))
                self.assertFalse(dialog.fetch_download_button.isVisible())
                self.assertEqual(album.ratings.values[0][0], 9.0)
                dialog.fetch_close_button.click()

                dialog.open()
                dialog.preview_button.click()
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.preview))
                self.assertEqual([dialog.tree.topLevelItem(i).childCount() for i in range(3)], [0, 0, 2])
                dialog.preview_upload_button.click()
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.upload_success))
                self.assertEqual(list(server.items["rating", own_rating]["payload"]["scores"].values()), [9])
                self.assertEqual(list(server.items["rating", f"{album.cloud_id}:{OTHER_ID}"]["payload"]["scores"].values()), [7])
                state = dialog._cloud.shared_status(second_session, download=True)
                clean = SimpleNamespace(albums=[], artists=[], resolve=STORE.resolve)
                restored, artists, _, skipped = download_plan(dialog._cloud, second_session, clean, state, {})
                self.assertEqual((len(restored), len(artists), skipped), (1, 1, 0))
                self.assertEqual(STORE.resolve(restored[0].cover_path).read_bytes(), b"fixture image")
                self.assertEqual(dict(zip(restored[0].ratings.rater_ids, restored[0].ratings.values[0])),
                                 {USER_ID: 9, OTHER_ID: 7, None: 8})
                guest_column = restored[0].ratings.rater_ids.index(None)
                self.assertEqual(restored[0].ratings.rater_names[guest_column], "Стёпа")
                # A stale PC must not re-upload a column which hasn't changed locally.
                second_album.ratings = replace(album.ratings, rater_names=["Участник"], rater_ids=[USER_ID], values=[[8.5]])
                old_state = {**state, "shared": [row if row["item_id"] != own_rating else
                    {**row, "payload": {**row["payload"], "scores": {key: 8.5 for key in row["payload"]["scores"]}}}
                    for row in state["shared"]]}
                _, prior, _, _ = upload_plan(second_store, old_state, {})
                changes = {item.item_id: item.label for item in comparison_items(second_store, state, MEMBERS, prior)}
                self.assertIn("Обновлено в облаке", changes[own_rating])
                self.assertIn("Только в облаке", changes[f"{album.cloud_id}:{OTHER_ID}"])
                stale, _, _, _ = upload_plan(second_store, state, prior)
                self.assertEqual(stale, [])
                dialog.upload_ok_button.click()

                # Remove one previously synced participant while keeping the other columns.
                window.open_album(album)
                self.assertEqual(window.album_page.btn_rate.text(), "Редактировать оценку")
                window.album_page.btn_rate.click()
                wizard.rater_buttons[OTHER_ID].click()
                wizard._remove_overlay.btn_stay.click()
                self.assertTrue(wizard.rater_buttons[OTHER_ID].isChecked())
                wizard.rater_buttons[OTHER_ID].click()
                wizard._remove_overlay.btn_exit.click()
                wizard.go_to_step(1)
                self.assertEqual(wizard._values, [[9.0, 8.0]])
                wizard.go_to_step(2)
                wizard.btn_next.click()
                self.assertEqual(album.ratings.rater_names, ["Участник", "Стёпа"])
                self.assertEqual(STORE.rating_removals()[album.id], [["Володя", OTHER_ID]])
                pending = STORE.rating_removals()
                self.assertEqual(comparison_items(STORE, state, MEMBERS, baseline(STORE), removals=pending), [])
                dialog.open()
                dialog.yes_button.click()
                self.assertTrue(wait_for(lambda: dialog.pages.currentWidget() is dialog.upload_success))
                dialog.upload_ok_button.click()
                self.assertEqual(STORE.rating_removals(), {})
                self.assertEqual(server.items["rating", f"{album.cloud_id}:{OTHER_ID}"]["payload"]["scores"], {})

                synced_store = SimpleNamespace(albums=restored, artists=artists, resolve=STORE.resolve)
                _, old_receipts, _, _ = upload_plan(synced_store, state, {})
                updated = dialog._cloud.shared_status(second_session, download=True)
                preview = comparison_items(synced_store, updated, MEMBERS, old_receipts)
                self.assertEqual(len(preview), 1)
                self.assertIn("Оценка удалена в облаке", preview[0].label)
                refreshed, _, _, _ = download_plan(dialog._cloud, second_session, synced_store, updated, old_receipts)
                self.assertEqual(dict(zip(refreshed[0].ratings.rater_names, refreshed[0].ratings.values[0])),
                                 {"Участник": 9, "Стёпа": 8})

                if sys.platform == "win32":
                    reopened = MainWindow()
                    try:
                        reopened._cloud_upload._cloud = dialog._cloud
                        reopened.show()
                        reopened.start_cloud()
                        self.assertTrue(wait_for(lambda: reopened._cloud_upload.confirm_title.text() == "Базы совпадают"))
                        self.assertIsNone(reopened._cloud_upload._background)
                        reopened._cloud_upload.fetch_close_button.click()
                        self.assertEqual(server.refreshes, 1)
                        settings = reopened._cloud_upload._settings
                        self.assertNotIn(REFRESH_TOKEN, settings.value("CloudSession/current", ""))
                    finally:
                        reopened.close()
            finally:
                window.close()
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])
