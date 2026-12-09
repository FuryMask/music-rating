"""Яндекс Музыка — источник автозаполнения альбома по ссылке.

Официального публичного API с ключами у Яндекс Музыки нет
(партнёрский интерфейс — только по договору). Используется
ВНУТРЕННИЙ API официальных приложений (api.music.yandex.net):
данные альбомов публичны и отдаются БЕЗ всякой авторизации —
ни ключей, ни регистрации не требуется (как у Deezer). Достаточно
заголовка клиента X-Yandex-Music-Client, под которым ходят сами
приложения Яндекса.

Особенность сервиса: Яндекс Музыка работает только в России и
нескольких странах СНГ — на запросы из других стран API отвечает
HTTP 451 «Unavailable For Legal Reasons». Пользователю из России
это не мешает; если запрос ушёл «из-за границы» (или включён
зарубежный VPN) — показывается понятная ошибка, а не сетевой
шаблон.

Один запрос GET /albums/<id>/with-tracks даёт всё сразу: шапку
альбома (название, версия издания, год, жанр, обложка coverUri),
исполнителей альбома и треки с ПОЛНЫМ списком исполнителей каждого
трека (главный артист + фиты, в порядке приложения) — дозапросов
по трекам, в отличие от Deezer, не нужно. Для исполнителей
используем изображения с типом from-artist-photos. Поле «версия
издания» у альбома/трека («Deluxe», «Live»)
дописывается к названию в скобках — как у Deezer/Spotify в одном
поле; пользователь может поправить в мастере.

Ссылки: music.yandex.ru|by|kz|uz|com/album/<id> (в том числе
ссылка на конкретный трек /album/<id>/track/<tid> — берётся
альбом) и голый числовой id. Плейлисты (/users/…/playlists/…),
страницы исполнителей и подкасты отклоняются с внятной ошибкой.

Ссылка запоминается за альбомом с префиксом «yandex:» — id разных
сервисов не конфликтуют.

Для тестов адрес API переопределяется переменной окружения
MUSICRATING_YANDEX_API (локальный мок-сервер).
"""

import json
import os
import re
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlencode

from PySide6.QtCore import QEventLoop, QUrl
from PySide6.QtNetwork import (
    QNetworkAccessManager,
    QNetworkReply,
    QNetworkRequest,
)

from app.models import AlbumSearchResult
from app.services.network_feedback import with_vpn_hint

API_BASE = os.environ.get(
    "MUSICRATING_YANDEX_API", "https://api.music.yandex.net"
)
REQUEST_TIMEOUT_MS = 12000
SEARCH_LIMIT = 10
# Заголовок клиента: под ним к API ходят официальные приложения —
# без него часть ответов API может отличаться/отклоняться
_CLIENT_HEADER = (b"X-Yandex-Music-Client", b"YandexMusicAndroid/240236")

_ALBUM_PATH = re.compile(r"/album/(\d+)")
# региональные домены Яндекс Музыки (другие хосты *.yandex.ru —
# почта, диск и т.п. — альбомами не являются)
_HOST_RE = re.compile(r"music\.yandex\.(ru|by|kz|uz|com|tr)")

NOT_ALBUM_MSG = (
    "Это не ссылка на альбом Яндекс Музыки. Пример: "
    "https://music.yandex.ru/album/123456"
)
_PODCAST_MSG = (
    "Это подкаст, а не музыкальный альбом — подкасты не "
    "поддерживаются."
)
_NO_CONNECTION_MSG = with_vpn_hint("Нет соединения с Яндекс Музыкой. Проверьте интернет.")
_GEO_MSG = (
    "Яндекс Музыка недоступна из вашей страны — сервис работает "
    "только в России и странах СНГ. Отключите зарубежный VPN и "
    "попробуйте снова."
)
_NOT_FOUND_MSG = "Яндекс Музыка не нашла такой альбом."
UNEXPECTED_MSG = "Яндекс Музыка вернула неожиданный ответ."


class YandexMusicError(Exception):
    """Ошибка сети/ссылки/ответа API — текст показывается пользователю."""


@dataclass
class YandexMusicTrack:
    """Трек из ответа Яндекс Музыки: название + имена исполнителей."""

    title: str
    artists: list[str] = field(default_factory=list)
    track_id: str = ""
    base_title: str = ""
    duration_ms: int = 0


@dataclass
class YandexMusicAlbum:
    """Данные альбома, полученные с Яндекс Музыки (см. fetch_album)."""

    title: str = ""
    year: str = ""
    genre: str = ""
    cover_url: str | None = None
    artist_names: list[str] = field(default_factory=list)  # авторы альбома
    tracks: list[YandexMusicTrack] = field(default_factory=list)
    photos: dict[str, str] = field(default_factory=dict)   # имя → URL фото
    album_id: str = ""   # «yandex:<id>» — запоминается у созданного
                         # альбома, чтобы ссылку нельзя было использовать
                         # второй раз
    artist_ids: dict[str, str] = field(default_factory=dict)  # имя → ID артиста
    release_type: str = ""

    def download_image(self, url: str | None) -> str | None:
        """Скачать картинку этого источника (у DeezerAlbum/SpotifyAlbum
        такой же метод — код мастера не зависит от сервиса)."""
        if not url:
            return None
        return download_image(url)


# --- Низкий уровень: синхронные запросы -----------------------------------
_nam: QNetworkAccessManager | None = None


def _manager() -> QNetworkAccessManager:
    global _nam
    if _nam is None:
        _nam = QNetworkAccessManager()
    return _nam


def _status_of(reply: QNetworkReply) -> int | None:
    return reply.attribute(
        QNetworkRequest.Attribute.HttpStatusCodeAttribute
    )


def _friendly_error(reply: QNetworkReply) -> str:
    """Понятный текст по коду ответа (сетевой сбой или HTTP-статус)."""
    status = _status_of(reply)
    code = reply.error()
    if status is None or status == 0:
        # HTTP-ответа нет вовсе — сетевая проблема
        if code in (
            QNetworkReply.NetworkError.ConnectionRefusedError,
            QNetworkReply.NetworkError.HostNotFoundError,
            QNetworkReply.NetworkError.TimeoutError,
            QNetworkReply.NetworkError.TemporaryNetworkFailureError,
            QNetworkReply.NetworkError.NetworkSessionFailedError,
            QNetworkReply.NetworkError.UnknownNetworkError,
        ):
            return _NO_CONNECTION_MSG
        return with_vpn_hint("Не удалось связаться с Яндекс Музыкой. Проверьте интернет.")
    if status == 451:
        return _GEO_MSG
    if status == 404:
        return _NOT_FOUND_MSG
    if code in (
        QNetworkReply.NetworkError.AuthenticationRequiredError,
        QNetworkReply.NetworkError.ContentAccessDenied,
        QNetworkReply.NetworkError.ContentOperationNotPermittedError,
    ):
        return "Яндекс Музыка отказала в доступе к этому адресу."
    return with_vpn_hint("Не удалось связаться с Яндекс Музыкой. Проверьте интернет.")


def _get_json(url: str, *, form: dict | None = None) -> dict:
    """Синхронный GET с заголовком клиента → разобранный JSON.

    HTTP-ошибки (404/451/…) отдают JSON с описанием ошибки в теле —
    читаем тело и до статуса ошибки, чтобы показать понятный текст
    вместо сетевого шаблона.
    """
    loop = QEventLoop()
    request = _json_request(url)
    if form is None:
        reply = _manager().get(request)
    else:
        request.setTransferTimeout(4000)
        request.setHeader(QNetworkRequest.KnownHeaders.ContentTypeHeader, "application/x-www-form-urlencoded")
        reply = _manager().post(request, urlencode(form, doseq=True).encode("ascii"))
    reply.finished.connect(loop.quit)
    if not reply.isFinished():
        loop.exec()
    return _read_json(reply)


def _json_request(url: str) -> QNetworkRequest:
    request = QNetworkRequest(QUrl(url))
    request.setTransferTimeout(REQUEST_TIMEOUT_MS)
    request.setRawHeader(_CLIENT_HEADER[0], _CLIENT_HEADER[1])
    return request


def _read_json(reply: QNetworkReply) -> dict:
    error = reply.error()
    raw = bytes(reply.readAll())
    reply.deleteLater()

    # сетевой сбой: HTTP-ответа нет вовсе (тело пустое или мусор)
    if error != QNetworkReply.NetworkError.NoError and not raw:
        raise YandexMusicError(_friendly_error(reply))
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        # HTTP-ошибка без JSON — понятный текст по статусу;
        # «успешный» ответ без JSON — неожиданный формат
        if error != QNetworkReply.NetworkError.NoError:
            raise YandexMusicError(_friendly_error(reply)) from None
        raise YandexMusicError(UNEXPECTED_MSG) from None
    if not isinstance(payload, dict):
        raise YandexMusicError(UNEXPECTED_MSG)
    # ошибки API приходят и в теле HTTP-ответа ({"error": {...}})
    if isinstance(payload.get("error"), dict):
        name = str(payload["error"].get("name") or "").casefold()
        if "not-found" in name or "not found" in name:
            raise YandexMusicError(_NOT_FOUND_MSG)
        if "unavailable for legal" in name:
            raise YandexMusicError(_GEO_MSG)
        message = payload["error"].get("message") or payload["error"].get("name")
        raise YandexMusicError(f"Яндекс Музыка: {message or 'ошибка запроса'}.")
    if error != QNetworkReply.NetworkError.NoError:
        # HTTP-ошибка, но тело — не описание ошибки API
        raise YandexMusicError(_friendly_error(reply))
    return payload


# --- Разбор ссылок ---------------------------------------------------------
def is_yandex_music_host(host: str) -> bool:
    """Хост Яндекс Музыки (music.yandex.ru|by|kz|uz|com|tr).

    Прочие хосты *.yandex.* (почта, диск, афиша…) — не музыка.
    """
    return bool(_HOST_RE.fullmatch((host or "").casefold()))


def resolve_album_id(link_text: str) -> str:
    """id альбома из ссылки Яндекс Музыки; не ссылка на альбом →
    YandexMusicError с текстом для пользователя."""
    text = link_text.strip()
    if not text:
        raise YandexMusicError("Вставьте ссылку на альбом Яндекс Музыки.")
    # голый id (скопировали прямо из адресной строки)
    if text.isdigit():
        return text
    if "://" not in text:
        text = "https://" + text
    parsed = QUrl(text)
    if not parsed.isValid() or not parsed.host():
        raise YandexMusicError(NOT_ALBUM_MSG)

    host = parsed.host().casefold()
    if not is_yandex_music_host(host):
        raise YandexMusicError(NOT_ALBUM_MSG)
    match = _ALBUM_PATH.search(parsed.path())
    if match:
        return match.group(1)
    # плейлисты (/users/…/playlists/…), исполнители, подборки — не альбомы
    raise YandexMusicError(NOT_ALBUM_MSG)


# --- Разбор ответа ---------------------------------------------------------
def _append_version(title: str, version: str) -> str:
    """Название с версией издания («Deluxe», «Live») в скобках.

    Пустая версия или уже входящая в название — без изменений.
    """
    version = (version or "").strip()
    if not version:
        return title
    if version.casefold() in (title or "").casefold():
        return title
    return f"{title} ({version})"


def _cover_url(entry: dict) -> str | None:
    """URL обложки из coverUri/ogImage: плейсхолдер %%size%% заменяется
    на крупный размер (как в приложении Яндекса)."""
    return _image_url(entry.get("coverUri") or entry.get("ogImage"))


def _image_url(uri: str | None) -> str | None:
    if not isinstance(uri, str) or not uri.strip():
        return None
    raw = uri.strip().replace("%%size%%", "400x400").replace("%%", "400x400")
    if "://" not in raw:
        raw = "https://" + raw.removeprefix("//")
    url = QUrl(raw)
    return raw if url.isValid() and url.host() and url.scheme() in ("https", "http") else None


def _artist_photo(entry: dict) -> str | None:
    for key in ("cover", "cutoutCover"):
        cover = entry.get(key)
        if isinstance(cover, dict) and cover.get("type") == "from-artist-photos":
            if photo := _image_url(cover.get("uri")):
                return photo
    return None


def _dedup(names: list[str]) -> list[str]:
    """Список имён без повторов (порядок сохраняется)."""
    seen: set[str] = set()
    result: list[str] = []
    for name in names:
        if name and name not in seen:
            seen.add(name)
            result.append(name)
    return result


def _parse_album(payload: dict, requested_id: str) -> "YandexMusicAlbum":
    """Ответ /albums/<id>/with-tracks → YandexMusicAlbum."""
    result = payload.get("result")
    if not isinstance(result, dict):
        raise YandexMusicError(UNEXPECTED_MSG)
    if str(result.get("type") or "album") == "podcast":
        raise YandexMusicError(_PODCAST_MSG)

    title = str(result.get("title") or "").strip()
    title = _append_version(title, str(result.get("version") or ""))
    if not title:
        raise YandexMusicError("Яндекс Музыка не вернула название альбома.")

    # жанр у Яндекса — английское имя («rock») — тот же словарь,
    # что и для Deezer; неизвестные жанры остаются как есть
    from app.services.deezer import map_genre  # локальный импорт

    genre = map_genre(str(result.get("genre") or ""))

    photos: dict[str, str] = {}
    artist_ids: dict[str, str] = {}

    def read_artists(entries: list) -> list[str]:
        names = []
        for entry in entries:
            if not isinstance(entry, dict) or not (name := str(entry.get("name") or "").strip()):
                continue
            names.append(name)
            artist_id = str(entry.get("id") or "")
            if artist_id.isascii() and artist_id.isdigit():
                artist_ids.setdefault(name, artist_id)
            if name not in photos and (photo := _artist_photo(entry)):
                photos[name] = photo
        return _dedup(names)

    artist_names = read_artists(result.get("artists") or [])

    tracks: list[YandexMusicTrack] = []
    entries = result.get("tracks") or [
        entry for volume in result.get("volumes") or []
        if isinstance(volume, list) for entry in volume
    ]
    for raw in entries:
        if not isinstance(raw, dict):
            continue
        base_title = str(raw.get("title") or "").strip()
        track_title = _append_version(base_title, str(raw.get("version") or ""))
        if not track_title:
            continue
        names = read_artists(raw.get("artists") or [])
        if not names:
            # у трека нет исполнителей (бывает у редких записей) —
            # остаются исполнители альбома
            names = list(artist_names)
        track_id = str(raw.get("id") or "")
        duration = raw.get("durationMs")
        tracks.append(YandexMusicTrack(
            title=track_title,
            artists=names,
            track_id=track_id if track_id.isascii() and track_id.isdigit() else "",
            base_title=base_title,
            duration_ms=duration if type(duration) is int and duration > 0 else 0,
        ))

    if not tracks:
        raise YandexMusicError(
            "В альбоме Яндекс Музыки не нашлось треков."
        )

    album_id = str(result.get("id") or "").strip() or requested_id
    return YandexMusicAlbum(
        title=title,
        year=str(result.get("year") or ""),
        genre=genre,
        cover_url=_cover_url(result),
        artist_names=artist_names,
        tracks=tracks,
        photos=photos,
        album_id=f"yandex:{album_id}",
        artist_ids=artist_ids,
        release_type=str(result.get("type") or ""),
    )


# --- Публичный интерфейс --------------------------------------------------
def search_albums(query: str) -> list[AlbumSearchResult]:
    query = query.strip()
    if not query:
        return []
    params = urlencode({"text": query, "type": "album", "page": 0})
    payload = _get_json(f"{API_BASE}/search?{params}")
    result = payload.get("result")
    if not isinstance(result, dict):
        raise YandexMusicError(UNEXPECTED_MSG)
    albums = result.get("albums")
    if albums is None:
        return []
    items = albums.get("results") if isinstance(albums, dict) else None
    if not isinstance(items, list):
        raise YandexMusicError(UNEXPECTED_MSG)

    results = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        album_id = str(item.get("id") or "")
        title = item.get("title")
        release_type = str(item.get("type") or "")
        if (not album_id.isascii() or not album_id.isdigit() or album_id in seen
                or not isinstance(title, str) or not title.strip() or release_type.casefold() == "podcast"):
            continue
        raw_artists = item.get("artists")
        artists = tuple(_dedup([
            artist["name"].strip() for artist in raw_artists
            if isinstance(artist, dict) and isinstance(artist.get("name"), str)
        ])) if isinstance(raw_artists, list) else ()
        year = str(item.get("year") or "")
        results.append(AlbumSearchResult(album_id, _append_version(title.strip(), str(item.get("version") or "")),
                                         artists, year if len(year) == 4 and year.isdigit() else "", release_type))
        seen.add(album_id)
        if len(results) == SEARCH_LIMIT:
            break
    return results


def fetch_album(album_id: str) -> YandexMusicAlbum:
    """id альбома (число) → данные альбома.

    Одного запроса /albums/<id>/with-tracks достаточно: в ответе и
    шапка альбома, и треки с полными списками исполнителей.
    """
    album_id = (album_id or "").strip()
    if not album_id.isdigit():
        raise YandexMusicError(NOT_ALBUM_MSG)
    payload = _get_json(f"{API_BASE}/albums/{album_id}/with-tracks")
    return _parse_album(payload, album_id)


def request_playback_album(album_id: str) -> QNetworkReply:
    if not (album_id.isascii() and album_id.isdigit()):
        raise YandexMusicError(NOT_ALBUM_MSG)
    return _manager().get(_json_request(f"{API_BASE}/albums/{album_id}/with-tracks"))


def read_playback_album(reply: QNetworkReply, album_id: str) -> YandexMusicAlbum:
    return _parse_album(_read_json(reply), album_id)


def load_album_from_link(link_text: str) -> YandexMusicAlbum:
    """Ссылка → данные альбома (разобрать ссылку + запросить API)."""
    album = fetch_album(resolve_album_id(link_text))
    missing = {artist_id: name for name, artist_id in album.artist_ids.items() if name not in album.photos}
    if not missing:
        return album
    try:
        details = _get_json(f"{API_BASE}/artists", form={"artist-ids": list(missing)[:100]}).get("result")
    except YandexMusicError:
        return album
    if isinstance(details, list):
        for artist in details:
            if isinstance(artist, dict):
                name = missing.get(str(artist.get("id")))
                if name is not None and (photo := _artist_photo(artist)):
                    album.photos[name] = photo
    return album


def save_image_bytes(raw: bytes) -> str | None:
    """Сохранить скачанную картинку в data/covers (путь от корня)."""
    if not raw:
        return None
    # Локальный импорт: app.store не зависит от сервисов — цикла нет
    from app.store import COVERS_DIR, DATA_DIR

    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        COVERS_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{uuid.uuid4().hex}.jpg"
        (COVERS_DIR / name).write_bytes(raw)
    except OSError:
        return None
    return f"data/covers/{name}"


def download_image(url: str) -> str | None:
    """Скачать картинку по URL в data/covers; путь или None при ошибке."""
    loop = QEventLoop()
    request = QNetworkRequest(QUrl(url))
    request.setTransferTimeout(REQUEST_TIMEOUT_MS)
    reply = _manager().get(request)
    reply.finished.connect(loop.quit)
    loop.exec()

    ok = reply.error() == QNetworkReply.NetworkError.NoError
    raw = bytes(reply.readAll()) if ok else b""
    reply.deleteLater()
    return save_image_bytes(raw)
