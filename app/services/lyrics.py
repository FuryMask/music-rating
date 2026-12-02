"""Asynchronous LRCLIB lookup and a local cache for listening mode."""

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from math import isfinite
from pathlib import Path
from time import monotonic
from urllib.parse import urlencode

from PySide6.QtCore import QIODevice, QObject, QSaveFile, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from app.services.desktop_playback import _normalized
from app.services.network_feedback import with_vpn_hint
from app.store import DATA_DIR

LRCLIB_URL = "https://lrclib.net"
MAX_TEXT_BYTES = 192_000
MAX_REPLY_BYTES = 2_000_000
MAX_DURATION_ERROR_MS = 2500
_TIMESTAMP = re.compile(r"\[(\d{1,4}):([0-5]\d)(?:[.:](\d{1,3}))?\]")
_LRC_OFFSET = re.compile(r"^\[offset:\s*([+-]?\d{1,6})\s*\]\s*$", re.IGNORECASE | re.MULTILINE)
_ARTIST_SEPARATOR = re.compile(r"\s*(?:[,;]|\s[&×x]\s|\s(?:feat|ft|featuring)\.?\s)\s*",
                               re.IGNORECASE)


@dataclass(frozen=True)
class LyricsQuery:
    title: str
    artists: tuple[str, ...]
    album: str
    duration_ms: int = 0

    def cache_name(self, *, manual: bool = False) -> str:
        key = [_normalized(self.title), [_normalized(name) for name in self.artists],
               _normalized(self.album)]
        if not manual:
            key.append(round(self.duration_ms / 1000))
        digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
        return f"{'manual-' if manual else ''}{digest}.json"


@dataclass(frozen=True)
class TrackLyrics:
    plain: str = ""
    timed: str = ""
    instrumental: bool = False


def parse_lrc(source: str) -> list[tuple[int, str]]:
    """Read LRC timestamps in milliseconds, including repeated tags and offsets."""
    offset_match = _LRC_OFFSET.search(source)
    offset = int(offset_match[1]) if offset_match else 0
    lines: dict[int, list[str]] = {}
    for raw in source.splitlines():
        raw = raw.strip()
        stamps = []
        end = 0
        while stamp := _TIMESTAMP.match(raw, end):
            minute, second, fraction = stamp.groups()
            milliseconds = int((fraction or "").ljust(3, "0"))
            stamps.append(max(0, (int(minute) * 60 + int(second)) * 1000 + milliseconds - offset))
            end = stamp.end()
        if stamps:
            line = raw[end:].strip()
            for timestamp in stamps:
                group = lines.setdefault(timestamp, [])
                if line not in group:
                    group.append(line)
    return [(timestamp, "\n".join(filter(None, group))) for timestamp, group in sorted(lines.items())]


def _pick_lyrics(query: LyricsQuery, records: list) -> TrackLyrics | None:
    artist = _normalized(query.artists[0]) if query.artists else ""
    all_artists = _normalized(" ".join(query.artists))
    title = _normalized(query.title)
    album = _normalized(query.album)
    matches = []
    for record in records:
        if not isinstance(record, dict):
            continue
        name, credit = record.get("trackName") or record.get("name"), record.get("artistName")
        if not isinstance(name, str) or not isinstance(credit, str) or _normalized(name) != title:
            continue
        credits = {_normalized(name) for name in _ARTIST_SEPARATOR.split(credit)}
        if artist and artist not in credits and _normalized(credit) != all_artists:
            continue
        record_album = record.get("albumName")
        album_matches = bool(album and isinstance(record_album, str) and _normalized(record_album) == album)
        if not artist and not album_matches:
            continue
        duration = record.get("duration")
        delta = 0
        if query.duration_ms:
            if type(duration) not in (int, float) or not isfinite(duration) or duration <= 0:
                continue
            delta = abs(query.duration_ms - duration * 1000)
            if delta > MAX_DURATION_ERROR_MS:
                continue
        elif not album_matches:
            continue
        plain = record.get("plainLyrics")
        timed = record.get("syncedLyrics")
        lyrics = TrackLyrics(plain.strip() if isinstance(plain, str) and len(plain) <= MAX_TEXT_BYTES else "",
                             timed.strip() if isinstance(timed, str) and len(timed) <= MAX_TEXT_BYTES else "",
                             record.get("instrumental") is True)
        if lyrics.plain or lyrics.timed or lyrics.instrumental:
            matches.append(((not album_matches, delta, not bool(lyrics.timed)), lyrics))
    return min(matches, key=lambda match: match[0])[1] if matches else None


class LyricsClient(QObject):
    finished = Signal(object, str)  # TrackLyrics | None, user-facing status on failure

    def __init__(self, parent: QObject | None = None, *, base_url: str = LRCLIB_URL,
                 cache_dir: Path = DATA_DIR / "lyrics") -> None:
        super().__init__(parent)
        self._manager = QNetworkAccessManager(self)
        self._manager.setRedirectPolicy(QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        self._base_url = base_url.rstrip("/")
        self._cache_dir = cache_dir
        self._reply: QNetworkReply | None = None
        self._retry_after = 0.0

    def cancel(self) -> None:
        if self._reply is not None:
            reply, self._reply = self._reply, None
            reply.abort()
            reply.deleteLater()

    def load(self, query: LyricsQuery) -> None:
        self.cancel()
        for manual in (True, False):
            cached = self._read_cache(query.cache_name(manual=manual))
            if cached is not None:
                self.finished.emit(cached, "")
                return
        if monotonic() < self._retry_after:
            self.finished.emit(None, "LRCLIB просит подождать. Попробуйте позже.")
        elif _normalized(query.title):
            self._request(query, search=not query.artists)
        else:
            self.finished.emit(None, "Текст для этого трека не найден.")

    def _request(self, query: LyricsQuery, *, search: bool) -> None:
        params = {"track_name": query.title}
        if query.artists:
            params["artist_name"] = query.artists[0]
        if not search:
            if query.album:
                params["album_name"] = query.album
            if 1 <= (seconds := round(query.duration_ms / 1000)) <= 3600:
                params["duration"] = str(seconds)
        endpoint = "search" if search else "get"
        request = QNetworkRequest(QUrl(f"{self._base_url}/api/{endpoint}?{urlencode(params)}"))
        request.setTransferTimeout(7000)
        request.setRawHeader(b"User-Agent", b"Music Rating (https://github.com/FuryMask/music-rating)")
        request.setRawHeader(b"Accept", b"application/json")
        reply = self._manager.get(request)
        self._reply = reply
        reply.downloadProgress.connect(
            lambda received, total: reply.abort() if max(received, total) > MAX_REPLY_BYTES else None
        )
        reply.finished.connect(lambda: self._received(reply, query, search=search))

    def _received(self, reply: QNetworkReply, query: LyricsQuery, *, search: bool) -> None:
        if reply is not self._reply:
            return
        self._reply = None
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        error = reply.error()
        if status == 429 or (status == 503 and reply.hasRawHeader("Retry-After")):
            delay = bytes(reply.rawHeader("Retry-After")).strip()
            seconds = int(delay) if delay.isdigit() and len(delay) <= 9 else 60
            self._retry_after = monotonic() + max(1, seconds)
            reply.deleteLater()
            self.finished.emit(None, "LRCLIB просит подождать. Попробуйте позже.")
            return
        data = bytes(reply.read(MAX_REPLY_BYTES + 1))
        reply.deleteLater()
        if status != 404 and error != QNetworkReply.NetworkError.NoError:
            self.finished.emit(None, with_vpn_hint("Не удалось загрузить текст."))
            return
        try:
            records = json.loads(data) if status == 200 and len(data) <= MAX_REPLY_BYTES else None
        except (ValueError, UnicodeError):
            records = None
        if not isinstance(records, list):
            records = [records]
        lyrics = _pick_lyrics(query, records)
        if lyrics is not None:
            self._save_cache(query.cache_name(), lyrics)
            self.finished.emit(lyrics, "")
        elif not search:
            self._request(query, search=True)
        else:
            self.finished.emit(None, "Текст для этого трека не найден.")

    def import_file(self, query: LyricsQuery, path: str) -> TrackLyrics:
        with Path(path).open("rb") as file:
            data = file.read(MAX_TEXT_BYTES + 1)
        if len(data) > MAX_TEXT_BYTES:
            raise ValueError("Файл с текстом слишком большой.")
        encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        try:
            text = data.decode(encoding).strip()
        except UnicodeDecodeError:
            text = data.decode("cp1251", errors="replace").strip()
        if not text or "\x00" in text:
            raise ValueError("Файл не содержит текста песни.")
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        timed = any(line for _, line in parse_lrc(text))
        lyrics = TrackLyrics(timed=text) if timed else TrackLyrics(plain=text)
        if not self._save_cache(query.cache_name(manual=True), lyrics):
            raise OSError("Не удалось сохранить текст на этом компьютере.")
        return lyrics

    def _read_cache(self, filename: str) -> TrackLyrics | None:
        try:
            with (self._cache_dir / filename).open("rb") as file:
                record = json.loads(file.read(MAX_REPLY_BYTES + 1))
            if isinstance(record["plain"], str) and isinstance(record["timed"], str):
                return TrackLyrics(record["plain"], record["timed"], record.get("instrumental") is True)
        except (OSError, ValueError, UnicodeError, KeyError, TypeError):
            pass
        return None

    def _save_cache(self, filename: str, lyrics: TrackLyrics) -> bool:
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return False
        path = self._cache_dir / filename
        file = QSaveFile(str(path))
        data = json.dumps(asdict(lyrics), ensure_ascii=False).encode("utf-8")
        if not file.open(QIODevice.OpenModeFlag.WriteOnly):
            return False
        if file.write(data) != len(data):
            file.cancelWriting()
            return False
        return file.commit()
