"""Точка входа Music Rating."""

import sys
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication

from app.theme import apply_theme
from app.ui import MainWindow
from app.version import VERSION


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Music Rating")
    app.setApplicationVersion(VERSION)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("resources") / "music-rating.ico")))
    app.setStyle("Fusion")  # нейтральная база, чтобы QSS выглядел одинаково везде
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
    app.setFont(QFont("Segoe UI", 10))
    apply_theme(app)

    window = MainWindow()
    window.showMaximized()  # развёрнутое окно (не полноэкранный режим)
    window.updates.start()
    QTimer.singleShot(0, window.start_cloud)

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
