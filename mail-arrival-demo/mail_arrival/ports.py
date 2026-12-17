from abc import ABC, abstractmethod
from collections.abc import Sequence
from email.message import EmailMessage
from typing import Protocol

from matching import MailForMatching, Match, ThreadMail
from projects import Project
from settings import DiscoveryMode

from .models import InboxCursor, IncomingMail, MailFolder


class ArrivalNotifier(ABC):
    @abstractmethod
    async def deliver(self, folder: MailFolder, cursor: InboxCursor, arrivals: Sequence[IncomingMail]) -> None:
        """Подтверждает позицию после завершения обработки партии."""


class CursorStore(Protocol):
    def cursor(self, folder: MailFolder) -> InboxCursor | None: ...

    async def commit(self, folder: MailFolder, cursor: InboxCursor) -> None: ...


class ThreadRepository(Protocol):
    def find_thread_messages(self, message_ids: tuple[str, ...]) -> dict[str, ThreadMail]: ...


class MailboxReader(ThreadRepository, Protocol):
    def status(self) -> tuple[int, int]:
        """Возвращает UIDVALIDITY и UIDNEXT. При сбое возникает исключение MailboxReadError."""
        ...

    def fetch(self, uidvalidity: int, first_uid: int, last_uid: int) -> list[IncomingMail]: ...


class MailDirectory(ABC):
    @abstractmethod
    def list_users(self, mode: DiscoveryMode) -> list[str]:
        """Получает пользователей из выбранного источника. При сбое поднимает MailboxReadError."""

    @abstractmethod
    def mailbox_statuses(self, user: str) -> dict[str, tuple[int, int]]:
        """Возвращает UIDVALIDITY и UIDNEXT существующих папок одним запросом."""

    @abstractmethod
    def for_folder(self, folder: MailFolder) -> MailboxReader:
        """Возвращает независимый контекст чтения папки."""


class DemoMailDelivery(Protocol):
    def save_message(self, mailbox: str, message: EmailMessage) -> None: ...


class MatchResolver(Protocol):
    async def resolve(
        self, mail: MailForMatching, received_at: int | None,
        candidates: tuple[Project, ...], contexts: dict[str, str],
        *, client_names: dict[str, str] | None = None,
    ) -> Match: ...
