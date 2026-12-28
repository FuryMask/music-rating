"""Открытие, повторный показ и непрозрачность всплывающих окон."""

import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QPropertyAnimation, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QGraphicsOpacityEffect, QMainWindow, QMenu, QWidget

APP = Path(__file__).resolve().parents[1]
if os.environ.get("MUSICRATING_CHECK_ROOT") != str(APP):
    raise SystemExit("Run this check through checks/run.py.")
sys.path.insert(0, str(APP))

from app import theme
from app.services.cloud_library import CloudSession
from app.ui.main_window import MainWindow
from app.models import Album
from app.ui.widgets.combo_box import DarkComboBox
from app.ui.dialogs.autofill_tip_dialog import AutofillTipOverlay
from app.ui.dialogs.autofill_warning_dialog import AutofillWarningOverlay
from app.ui.dialogs.create_choice_dialog import CreateChoiceOverlay
from app.ui.dialogs.delete_confirm_dialog import DeleteConfirmOverlay
from app.ui.dialogs.exit_confirm_dialog import ExitConfirmOverlay
from app.ui.dialogs.profile_dialog import ProfileOverlay, TAB_SETTINGS
from app.ui.dialogs.rate_after_create_dialog import RateAfterCreateOverlay
from app.ui.dialogs.playback_choice_dialog import PlaybackChoiceDialog
from app.ui.dialogs.news_dialog import NewsDialog
from app.ui.dialogs.cloud_upload_dialog import CloudUploadDialog
from app.ui.dialogs.track_notes_dialog import TrackNotesDialog
from app.ui.dialogs.album_import_progress import AlbumImportProgress
from app.ui.dialogs.track_dialog import TrackDialogOverlay
from app.ui.widgets.motion import BASE_MS, fade_in
from app.ui.widgets.toast import notify


def opacity(card):
    effect = card.graphicsEffect()
    return effect.opacity() if effect else 1.0


def rendered_card(card):
    image = QImage(card.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    card.render(image, renderFlags=QWidget.RenderFlag.DrawChildren)
    return image


class PopupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication([])
        cls.app.setStyle("Fusion")
        cls.motion = patch.dict(os.environ, {"MUSICRATING_REDUCED_MOTION": "0"})
        cls.motion.start()
        cls.addClassCleanup(cls.motion.stop)

    def setUp(self):
        theme.apply_theme(self.app, "Dark")
        self.window = QWidget()
        self.window.resize(1000, 680)
        self.window.show()
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)

    def check_news_fade(self, widget, animation, read_opacity):
        # У «Новостей» один цикл 320 мс. Прокручиваем по кадрам без задержек
        # таймера Qt и проверяем фактическое значение и положение виджета.
        self.assertEqual(animation.duration(), 320)
        origin = widget.pos()
        for ms, alpha in ((0, 0), (80, 0.14645), (160, 0.5), (240, 0.85355)):
            animation.setCurrentTime(ms)
            self.assertAlmostEqual(read_opacity(), alpha, delta=0.005)
            self.assertEqual(widget.pos(), origin)
        animation.setCurrentTime(0)

    def check_reveal(self, card):
        self.assertTrue(card.isVisible())
        self.assertEqual(opacity(card), 0.0)
        animation = next(a for a in card.findChildren(QPropertyAnimation)
                         if a.targetObject() is card.graphicsEffect())
        self.check_news_fade(card, animation.group() or animation, lambda: opacity(card))
        origin = card.pos()
        QTest.qWait(120)
        self.assertGreater(opacity(card), 0.0)
        self.assertLess(opacity(card), 1.0)
        QTest.qWait(BASE_MS)
        self.assertEqual(opacity(card), 1.0)
        self.assertEqual(card.pos(), origin)
        if card.objectName() == "dialogCard":
            image = rendered_card(card)
            self.assertEqual(image.pixelColor(54, 11).alpha(), 255)

    def test_dialogs(self):
        cloud = CloudUploadDialog(self.window)
        for cls, args in (
            (ProfileOverlay, (CloudSession("abc", "t"), "Тест")),
            (AutofillWarningOverlay, ()),
            (AutofillTipOverlay, ()),
            (CreateChoiceOverlay, ()),
            (RateAfterCreateOverlay, ()),
            (DeleteConfirmOverlay, ("Удалить?", "Отменить действие нельзя")),
            (ExitConfirmOverlay, ()),
            (PlaybackChoiceDialog, ()),
            (NewsDialog, ()),
            (CloudUploadDialog, ()),
            (TrackNotesDialog, (Album("Пример"),)),
            (AlbumImportProgress, ("Загрузка…",)),
        ):
            with self.subTest(dialog=cls.__name__):
                dialog = cls(self.window, cloud) if cls is TrackNotesDialog else cls(self.window)
                try:
                    if cls is TrackNotesDialog:
                        dialog.open_album(*args)
                    else:
                        dialog.open(*args)
                    self.check_reveal(dialog.card)
                    self.assertIsNone(dialog.card.graphicsEffect())
                    delta = dialog.card.geometry().center() - dialog.rect().center()
                    self.assertLessEqual(delta.manhattanLength(), 2)
                finally:
                    dialog.hide()
                    dialog.deleteLater()

        track = TrackDialogOverlay(self.window)
        track.open()
        self.check_reveal(track.track_card)
        track._open_artist()
        self.check_reveal(track.artist_card)
        track.close()

    def test_all_themes_have_solid_fill_and_rounded_corners(self):
        with patch.dict(os.environ, {"MUSICRATING_REDUCED_MOTION": "1"}):
            news = NewsDialog(self.window)
            for name in theme.THEMES:
                with self.subTest(theme=name):
                    theme.apply_theme(self.app, name)
                    news.open()
                    self.assertIsNone(news.card.graphicsEffect())
                    image = rendered_card(news.card)
                    self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                    for y in range(3, image.height() - 3):
                        self.assertEqual(image.pixelColor(48, y).alpha(), 255)
                    news.reject()

    def test_reopen_during_page_change(self):
        dialog = CloudUploadDialog(self.window)
        dialog.open()
        QTest.qWait(BASE_MS + 80)
        dialog._show_page(dialog.upload_success)
        self.assertEqual(opacity(dialog.card), 1.0)
        self.assertEqual(opacity(dialog.confirm_title), 0.0)
        dialog.reject()
        dialog.open_sign_in()
        self.assertIsNone(dialog.confirm_title.graphicsEffect())
        self.assertIsNone(dialog.upload_success.graphicsEffect())
        self.check_reveal(dialog.card)
        self.assertFalse(dialog.card.findChildren(QGraphicsOpacityEffect, "fadeIn"))
        dialog.reject()

    def test_restarted_fade_keeps_its_own_effect(self):
        label = QWidget(self.window)
        label.show()
        fade_in(label, 150)
        QTest.qWait(60)
        fade_in(label)
        QTest.qWait(145)
        self.assertGreater(opacity(label), 0)
        self.assertLess(opacity(label), 1)
        QTest.qWait(BASE_MS)
        self.assertIsNone(label.graphicsEffect())

    def test_theme_change_keeps_profile_in_place(self):
        main = QMainWindow()
        main.setCentralWidget(QWidget())
        main.resize(930, 640)
        self.addCleanup(main.deleteLater)
        self.addCleanup(main.close)
        main.show()
        profile = ProfileOverlay(main)
        profile.open(CloudSession("abc", "t"), "Тест")
        profile._select_tab(TAB_SETTINGS)
        QTest.qWait(BASE_MS + 80)
        position = profile.card.pos()
        profile.theme_select.setCurrentText("Emerald")
        self.assertTrue(profile.card.isVisible())
        self.assertIsNone(profile.card.graphicsEffect())
        self.assertEqual(profile.card.pos(), position)

    def test_notification_and_search(self):
        main = MainWindow()
        self.addCleanup(main.deleteLater)
        self.addCleanup(main.close)
        main.show()
        main.search_panel.show_faded()
        self.check_reveal(main.search_panel)
        toast = notify(main, "Готово")
        self.check_news_fade(toast, toast._appear, lambda: toast._alpha)
        toast._appear.setCurrentTime(80)
        initial = toast._alpha
        toast.dismiss()
        self.assertLessEqual(toast._alpha, initial)
        QTest.qWait(BASE_MS)
        self.assertFalse(main.toasts.active)

    def test_menu_and_combo(self):
        main = MainWindow()
        self.addCleanup(main.deleteLater)
        self.addCleanup(main.close)
        main.show()
        combo = DarkComboBox(main)
        combo.addItems(["Первый", "Второй"])
        combo.show()
        menu = QMenu(main)
        menu.addAction("Выбор")
        for _ in range(2):
            combo.showPopup()
            popup = combo.view().window()
            self.assertTrue(popup.isVisible())
            self.assertEqual(popup.windowOpacity(), 1.0)
            self.assertFalse(any(a.propertyName() == b"windowOpacity"
                                 for a in popup.findChildren(QPropertyAnimation)))
            combo.hidePopup()

        menu.popup(main.mapToGlobal(QPoint(2, 2)))
        self.assertEqual(menu.windowOpacity(), 0.0)
        animation = next(a for a in menu.findChildren(QPropertyAnimation)
                         if a.propertyName() == b"windowOpacity")
        self.check_news_fade(menu, animation, menu.windowOpacity)
        QTest.qWait(80)
        self.assertGreater(menu.windowOpacity(), 0.0)
        self.assertLess(menu.windowOpacity(), 1.0)
        QTest.qWait(BASE_MS)
        self.assertEqual(menu.windowOpacity(), 1.0)
        menu.hide()


if __name__ == "__main__":
    unittest.main(argv=[__file__])
