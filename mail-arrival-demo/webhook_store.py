"""Общий файл позиций папок и подтверждённых доставок одного процесса."""

import asyncio
import logging
import os
import tempfile
from pathlib import Path
from typing import Annotated, Literal
from weakref import WeakValueDictionary

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mail_arrival import InboxCursor, MailFolder


logger = logging.getLogger(__name__)
HISTORY_PER_USER = 10_000
Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class _Position(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    uidvalidity: int = Field(ge=1, lt=2**32)
    last_sent_uid: int = Field(ge=0, lt=2**32)


class _State(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal[2]
    users: dict[str, dict[str, _Position]]
    delivered: dict[str, Annotated[list[Digest], Field(max_length=HISTORY_PER_USER)]] = Field(default_factory=dict)

    def updated(self, folder: MailFolder, cursor: InboxCursor | None, digest: str | None) -> "_State":
        state = self.model_copy()
        user = folder.user
        if cursor is not None:
            position = _Position(uidvalidity=cursor.uidvalidity, last_sent_uid=cursor.last_uid)
            folders = {**self.users.get(user, {}), folder.mailbox: position}
            state.users = {**self.users, user: folders}
        if digest is not None:
            history = self.delivered.get(user, []) + [digest]
            state.delivered = {**self.delivered, user: history[-HISTORY_PER_USER:]}
        return state


def _save(path: Path, state: _State) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".webhook-", suffix=".tmp", delete=False,
        ) as output:
            temporary_path = Path(output.name)
            output.write(state.model_dump_json(indent=2))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _load(path: Path, primary: MailFolder) -> _State:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return _State(version=2, users={})
    try:
        return _State.model_validate_json(raw)
    except ValidationError:
        # Единственный курсор старой версии принадлежал доске DEFAULT_MAIL_USER / DEFAULT_MAILBOX.
        try:
            position = _Position.model_validate_json(raw)
        except ValidationError:
            raise ValueError("CRM_WEBHOOK_STATE_FILE: некорректный файл курсоров.") from None
        state = _State(version=2, users={primary.user: {primary.mailbox: position}})
        _save(path, state)
        return state


class WebhookStore:
    def __init__(self, path: Path | None, primary: MailFolder) -> None:
        self._path = path
        self._state = _load(path, primary) if path is not None else _State(version=2, users={})
        self._seen = {user: set(digests) for user, digests in self._state.delivered.items()}
        self._writer = asyncio.Lock()
        self._locks: WeakValueDictionary[tuple[str, str], asyncio.Lock] = WeakValueDictionary()

    def cursor(self, folder: MailFolder) -> InboxCursor | None:
        position = self._state.users.get(folder.user, {}).get(folder.mailbox)
        if position is None:
            return None
        return InboxCursor(position.uidvalidity, position.last_sent_uid)

    def delivery_lock(self, user: str, digest: str) -> asyncio.Lock:
        # Только две копии одного письма должны ждать друг друга во время HTTP-запроса.
        return self._locks.setdefault((user, digest), asyncio.Lock())

    def delivered(self, user: str, digest: str) -> bool:
        return user in self._seen and digest in self._seen[user]

    async def commit(self, folder: MailFolder, cursor: InboxCursor | None, digest: str | None = None) -> None:
        """Подтверждаем письмо сразу, позицию папки — только в конце партии."""
        while True:
            try:
                async with self._writer:
                    state = self._state.updated(folder, cursor, digest)
                    if self._path is not None:
                        await asyncio.to_thread(_save, self._path, state)
                    if digest is not None:
                        history = self._state.delivered.get(folder.user, [])
                        seen = self._seen.setdefault(folder.user, set())
                        if len(history) >= HISTORY_PER_USER:
                            seen.discard(history[0])
                        seen.add(digest)
                    self._state = state
                return
            except OSError as error:
                logger.error("Не удалось сохранить курсор CRM (%s). Повтор через 3 с.", type(error).__name__)
                await asyncio.sleep(3)
