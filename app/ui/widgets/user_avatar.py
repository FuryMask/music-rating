"""Подготовка аватаров аккаунтов и круглая отрисовка для профиля и плиток."""

from base64 import b64decode, b64encode
from functools import lru_cache

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QImageReader, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QLabel, QWidget

from app.models import _stable_color
from app.services.cloud_library import MAX_PROFILE_AVATAR, profile_avatar_data

PHOTO_SIZE = 96


def prepare_user_avatar(path: str) -> str:
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid() or size.isEmpty():
        return ""
    scaled = size.scaled(QSize(384, 384), Qt.AspectRatioMode.KeepAspectRatio)
    reader.setScaledSize(QSize(max(1, scaled.width()), max(1, scaled.height())))
    photo = reader.read()
    if photo.isNull():
        return ""
    side = min(photo.width(), photo.height())
    photo = photo.copy((photo.width() - side) // 2, (photo.height() - side) // 2, side, side)
    photo = photo.scaled(PHOTO_SIZE, PHOTO_SIZE, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    data = QByteArray()
    buffer = QBuffer(data)
    if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
        return ""
    for quality in (82, 65, 50):
        buffer.seek(0)
        data.clear()
        if photo.save(buffer, "JPEG", quality):
            encoded = b64encode(bytes(data)).decode("ascii")
            if len(encoded) <= MAX_PROFILE_AVATAR:
                return encoded
    return ""


def _read_avatar(avatar: str) -> QImage:
    if not profile_avatar_data(avatar):
        return QImage()
    buffer = QBuffer()
    buffer.setData(b64decode(avatar))
    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        return QImage()
    reader = QImageReader(buffer, b"jpeg")
    if reader.size() != QSize(PHOTO_SIZE, PHOTO_SIZE):
        return QImage()
    return reader.read()


@lru_cache(maxsize=80)
def user_avatar_icon(name: str, avatar: str = "", size: int = 56) -> QIcon:
    photo = _read_avatar(avatar)
    icon = QIcon()
    rect = QRectF(1, 1, size - 2, size - 2)
    for scale in (1, 2):
        pixmap = QPixmap(size * scale, size * scale)
        pixmap.setDevicePixelRatio(scale)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing |
                               QPainter.RenderHint.SmoothPixmapTransform)
        path = QPainterPath()
        path.addEllipse(rect)
        painter.setClipPath(path)
        if not photo.isNull():
            painter.drawImage(rect, photo)
        else:
            painter.fillRect(rect, QColor(_stable_color(name)))
            painter.setPen(QColor("#f0f0f0"))
            font = QFont()
            font.setPixelSize(round(size * 0.39))
            font.setBold(True)
            painter.setFont(font)
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, (name[:1] or "?").upper())
        painter.end()
        icon.addPixmap(pixmap)
    return icon


class UserAvatar(QLabel):
    SIZE = 56

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(self.SIZE, self.SIZE)

    def set_user(self, username: str, avatar: str = "") -> None:
        pixmap = user_avatar_icon(username, avatar, self.SIZE).pixmap(
            QSize(self.SIZE, self.SIZE), self.devicePixelRatioF(),
        )
        self.setPixmap(pixmap)
