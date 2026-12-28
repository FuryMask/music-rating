"""Заметки к трекам общей библиотеки. Запросы выполняются в рабочем потоке."""

from dataclasses import dataclass
from urllib.parse import urlencode
from uuid import UUID

from app.services.cloud_library import CloudError, CloudLibrary, CloudSession

MAX_BODY = 2000
MAX_TIME = 86399
_PATH = "/rest/v1/music_rating_track_notes"
_REACTION_PATH = "/rest/v1/music_rating_note_reactions"
REACTIONS = {"heart": "❤️", "laugh": "😂", "fire": "🔥", "skull": "💀"}


@dataclass(frozen=True)
class TrackNote:
    id: str
    author_id: str
    author_name: str
    position_s: int
    body: str
    revision: int
    created_at: str

    @classmethod
    def from_record(cls, row: dict) -> "TrackNote":
        try:
            return cls(str(UUID(row["id"])), str(UUID(row["author_id"])),
                       row["author_name"].strip(), int(row["position_s"]), row["body"].strip(),
                       int(row["revision"]), row["created_at"])
        except (ValueError, KeyError, TypeError, AttributeError):
            raise CloudError("Облако вернуло некорректную заметку.") from None


def time_label(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    return f"{minutes}:{seconds:02d}"


def parse_time(value: str, duration: int = 0) -> int:
    minutes, _, seconds = value.strip().partition(":")
    if not (1 <= len(minutes) <= 4 and len(seconds) == 2 and minutes.isdecimal()
            and seconds.isdecimal() and int(seconds) < 60):
        raise ValueError("Укажите минуты и секунды, например 1:25.")
    result = int(minutes) * 60 + int(seconds)
    if result > MAX_TIME or (duration and result > duration):
        raise ValueError(f"Укажите время до {time_label(duration or MAX_TIME)} включительно.")
    return result


class TrackNotes:
    def __init__(self, cloud: CloudLibrary, session: CloudSession) -> None:
        self.cloud = cloud
        self.session = session

    def load(self, key: tuple[str, str]) -> list[TrackNote]:
        album, track = key
        query = urlencode({"album_id": f"eq.{album}", "track_key": f"eq.{track}"})
        path = (f"{_PATH}?{query}"
                "&order=position_s.asc,created_at.asc,id.asc")
        notes = []
        while True:
            rows = self.cloud._request(f"{path}&limit=100&offset={len(notes)}", session=self.session)
            if not isinstance(rows, list):
                raise CloudError("Не удалось прочитать заметки из облака.")
            notes.extend(TrackNote.from_record(row) for row in rows)
            if len(rows) < 100:
                return notes

    def reactions(self, note: TrackNote) -> dict[str, set[str]]:
        result = {kind: set() for kind in REACTIONS}
        path = (f"{_REACTION_PATH}?note_id=eq.{note.id}&select=user_id,kind"
                "&order=user_id.asc,kind.asc")
        offset = 0
        while True:
            rows = self.cloud._request(f"{path}&limit=100&offset={offset}", session=self.session)
            if not isinstance(rows, list):
                raise CloudError("Не удалось загрузить реакции.")
            for row in rows:
                if isinstance(row, dict) and row.get("kind") in result and row.get("user_id"):
                    result[row["kind"]].add(row["user_id"])
            if len(rows) < 100:
                return result
            offset += len(rows)

    def set_reaction(self, note: TrackNote, kind: str, active: bool) -> None:
        if kind not in REACTIONS:
            raise CloudError("Неизвестная реакция.")
        if not active:
            query = urlencode({"note_id": f"eq.{note.id}", "user_id": f"eq.{self.session.user_id}",
                               "kind": f"eq.{kind}"})
            self.cloud._request(f"{_REACTION_PATH}?{query}", method="DELETE", session=self.session)
            return
        try:
            self.cloud._request(_REACTION_PATH, method="POST", session=self.session,
                                body={"note_id": note.id, "kind": kind})
        except CloudError as error:
            if error.code == "23503":
                raise CloudError("Эта заметка уже удалена.") from None
            if error.code != "23505":  # Повторный клик с другого устройства уже учтён.
                raise

    def save(self, key: tuple[str, str], note_id: str, original: TrackNote | None,
             position: int, body: str) -> TrackNote:
        values = {"body": body.strip(), "position_s": position}
        if original is None:
            values.update(id=note_id, album_id=key[0], track_key=key[1])
            return self._write("POST", _PATH, values)
        return self._write("PATCH", self._target(original), values)

    def remove(self, note: TrackNote) -> TrackNote:
        return self._write("DELETE", self._target(note))

    def _target(self, note: TrackNote) -> str:
        if note.author_id != self.session.user_id:
            raise CloudError("Изменить заметку может только её автор.")
        return f"{_PATH}?id=eq.{note.id}&revision=eq.{note.revision}"

    def _write(self, method: str, path: str, body=None) -> TrackNote:
        try:
            rows = self.cloud._request(path, body=body, session=self.session, method=method,
                                       return_rows=True)
        except CloudError as error:
            if error.code == "23505":
                raise CloudError("Заметка уже сохранена. Откройте список заново.") from None
            raise
        if not isinstance(rows, list) or len(rows) != 1:
            raise CloudError("Заметка уже изменена или удалена. Откройте список заново.")
        return TrackNote.from_record(rows[0])
