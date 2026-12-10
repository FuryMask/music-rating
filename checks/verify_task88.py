"""Регрессии итогов года и переноса настройки Light."""

import json
import os
from pathlib import Path
import sys
from datetime import date
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(ROOT):
    raise SystemExit("Run this check through checks/run.py.")
sys.path.insert(0, str(ROOT))
os.environ["MUSICRATING_REDUCED_MOTION"] = "1"

from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from app import theme
from app.models import AlbumDraft, TrackDraft
from app.services.annual_recap import recap_for_year, recap_records
from app.services.cloud_library import CloudSession
from app.ui.widgets.hoverable import HoverButton
from app.store import DATA_DIR, STORE
from app.ui.main_window import MainWindow

app = QApplication([])
app.setStyle("Fusion")
app.setFont(QFont("Segoe UI", 10))

theme._appearance_settings = lambda: QSettings(str(ROOT / "appearance.ini"), QSettings.Format.IniFormat)
settings = theme._appearance_settings()
settings.setValue("appearance/theme", "Dark")
settings.sync()
assert theme.saved_theme() == "Light"
theme.apply_theme(app)
light_background = theme.themed_color(theme.BG_MAIN)
theme.apply_theme(app, "Dark", persist=True)
assert theme.saved_theme() == "Dark" and theme.themed_color(theme.BG_MAIN).value() < light_background.value()

records = [
    dict(title="Together", artists=["First", "Coauthor"], tracks=["Invitation"], participants=["A", "B"], ratings=[[11, 9]]),
    dict(title="Agreed", artists=["First", "COAUTHOR"], tracks=["Duo"], participants=["A", "B"], ratings=[[9, 9]]),
    dict(title="Split", artists=["Other"], tracks=["Divided", "Blank"], participants=["A", "B", "Inactive"],
         ratings=[[2, 10, None], [None, None, None]]),
]
snapshots = DATA_DIR / "recaps"
snapshots.mkdir()
(snapshots / "2025.json").write_text(json.dumps({"albums": records}), encoding="utf-8")
records[0].update(origin="excel", source_id="spotify:fixture")
records[0]["participant_ids"] = ["member-a", None]
(snapshots / "2025.json").write_text(json.dumps({"albums": records}), encoding="utf-8")
ep = STORE.add_album(AlbumDraft(title="New EP", release_type="EP", tracks=[TrackDraft("New recording")]))
single = STORE.add_album(AlbumDraft(title="Single", release_type="single", tracks=[TrackDraft("Secret rating")]))
for album, score in ((ep, 9.0), (single, 11.0)):
    STORE.rate_album(album, ["A", "B"], [[score, 4.0]], rater_ids=["member-a", None])
    album.rated_at = "2026-03-01T10:00:00"

assert set(recap_records(snapshots, STORE.albums, STORE.resolve, today=date(2026, 12, 30))) == {2025}
source = recap_records(snapshots, STORE.albums, STORE.resolve, today=date(2026, 12, 31))
assert set(source) == {2025, 2026}
recap = recap_for_year(snapshots, source, 2025, account_id="member-a", display_name="A")
recent = recap_for_year(snapshots, source, 2026, account_id="member-a", display_name="A")
assert recent.album_count == 1 and recent.track_count == 2 and recent.best_album.title == "New EP"
assert recent.personal is not None and recent.personal.perfect_count == 1
assert recent.personal.perfect_tracks[0].title == "Secret rating"
assert recent.personal.underrated is not None and recent.personal.underrated[2] == (("B", 4.0),)
assert recap.personal is not None and recap.personal.album_count == 3 and recap.personal.companions == ("B",)
assert (recap.year, recap.album_count, recap.track_count, recap.participants) == (2025, 3, 3, ("A", "B"))
assert recap.best_album.title == "Together"
assert recap.top_artists == (("Coauthor", 9.5), ("First", 9.5), ("Other", 6.0))
assert recap.top_tracks[0].votes == (("A", 11), ("B", 9))
assert recap.agreement.title == "Agreed" and recap.agreement.spread == 0
assert recap.debate.title == "Split" and recap.debate.spread == 8
assert {name: album.title for name, _, album in recap.favorites} == {"A": "Together", "B": "Split"}

as_of = date(2026, 12, 30)
recap_clock = patch("app.ui.main_window.recap_records", side_effect=lambda *args: recap_records(*args, today=as_of))
recap_clock.start()
win = MainWindow()
win._start_art_backfill = lambda: None
win._cloud_upload._session = CloudSession("member-a", "test-token", display_name="A")
win.show()
QTest.qWait(20)
assert win.top_bar.logo.year == 2025
win._open_recap_year(2026)
assert win._annual_recap is None
QTest.mouseClick(win.top_bar.logo, Qt.MouseButton.LeftButton)
screen = win._annual_recap
assert screen is not None and screen.isVisible() and screen.recap.year == 2025
screen.close_button.click()
win.open_profile()
profile = win._profile_overlay
QTest.qWait(300)
for tab in (1, 3):
    profile.tab_buttons[tab].click()
    buttons = profile.tab_content.currentWidget().findChildren(HoverButton)
    if tab == 1:
        assert all(item.text() != "Итоги года" for item in buttons)
        continue
    button = next(item for item in buttons if item.text() == "Итоги года")
    button.click()
    menu = profile._recap_menu
    years = {action.text(): action for action in menu.actions() if action.text().isdigit()}
    assert set(years) == {"2025"}
    image = menu.grab().toImage()
    assert not image.isNull()
    assert all(image.pixelColor(x, y).alpha() == 0
               for x in (0, image.width() - 1) for y in (0, image.height() - 1))
    assert image.pixelColor(image.width() // 2, image.height() // 2).alpha() == 255
    QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(years["2025"]).center())
assert screen.isVisible() and screen.part_indicator.text() == "1/2" and screen.recap.year == 2025
assert screen._comparison(1, 0) == ""
assert screen.recap.personal is not None

QTest.mouseClick(screen.next_button, Qt.MouseButton.LeftButton)
QTest.mouseClick(screen.next_button, Qt.MouseButton.LeftButton)
assert screen.grains[1].fraction == 2 / 3
QTest.mouseClick(screen.grains[2], Qt.MouseButton.LeftButton)
assert screen._step == 4 and screen.grains[2].fraction == 1 / 3
QTest.mouseClick(screen.grains[4], Qt.MouseButton.LeftButton)
QTest.mouseClick(screen.next_button, Qt.MouseButton.LeftButton)
assert screen.part_indicator.text() == "1/2" and screen.next_button.isEnabled()
assert sum(grain.isVisible() for grain in screen.grains.values()) == 6
assert screen.heading.text() == "Личное" and screen.heading.isVisible()
assert screen.heading.y() > screen._grains.geometry().bottom()
assert screen.heading.geometry().bottom() < screen.stage.y()
QTest.mouseClick(screen.grains[0], Qt.MouseButton.LeftButton)
assert not screen.heading.isVisible()
QTest.mouseClick(screen.grains[5], Qt.MouseButton.LeftButton)
assert screen.heading.text() == "Личное"
assert [item.text() for item in screen.stage.findChildren(QLabel) if item.objectName() == "recapTitle"] == ["Together", "Split"]
QTest.mouseClick(screen.next_button, Qt.MouseButton.LeftButton)
assert any("Раз уж заговорили" in item.text() for item in screen.stage.findChildren(QLabel))
QTest.qWait(1450)
assert screen.part_indicator.text() == "2/2" and screen.heading.text() == "Твой год в цифрах"
assert sum(grain.isVisible() for grain in screen.grains.values()) == 6
screen.grains[12].click()
assert screen.heading.text() == "Конец?" and not screen.next_button.isEnabled()
win.resize(1120, 710)
QTest.qWait(20)
assert screen.geometry() == win.centralWidget().rect()
QTest.mouseClick(screen.close_button, Qt.MouseButton.LeftButton)
assert not screen.isVisible() and win.pages.currentWidget() is win.home_page
as_of = date(2026, 12, 31)
win._refresh_recap_year()
assert win.top_bar.logo.year == 2026
win._open_recap_year(2026)
assert screen.recap.year == 2026
assert screen._comparison(1, 0) == "На 2 меньше, чем в прошлом году"
assert screen._comparison(7, 0) == "На 2 меньше, чем в прошлом году"
screen.close_button.click()
win.open_album(single)
assert "Сингл" in win.album_page.lbl_meta.text() and win.album_page.lbl_old_mark.isHidden()
single.source_id = "spotify:fixture"
win.album_page.set_album(single)
assert not win.album_page.lbl_old_mark.isHidden()
win._open_edit_album(ep)
assert win._overlay.input_release_type.text() == "EP"
win._overlay.input_release_type.setText("Микстейп")
assert win._overlay.draft.release_type == "Микстейп"
win._overlay._create_album()
assert ep.release_type == "Микстейп"
STORE._load()
assert any(album.release_type == "Микстейп" for album in STORE.albums)
win.close()
recap_clock.stop()
STORE._conn.close()
print("Итоги года, навигация и темы проверены.")
