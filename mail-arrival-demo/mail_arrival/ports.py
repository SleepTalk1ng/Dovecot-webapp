from abc import ABC, abstractmethod
from collections.abc import Sequence
from email.message import EmailMessage
from typing import Protocol

from matching import MailForMatching, Match, ThreadMail
from projects import Project

from .models import InboxCursor, IncomingMail


class ArrivalNotifier(ABC):
    @abstractmethod
    async def enqueue(self, cursor: InboxCursor, arrivals: Sequence[IncomingMail]) -> None:
        """Принимает партию целиком. Пустая партия задаёт начальный курсор или пропуск UID."""


class MailboxReader(Protocol):
    def status(self) -> tuple[int, int]:
        """Возвращает UIDVALIDITY и UIDNEXT. При сбое возникает исключение MailboxReadError."""
        ...

    def fetch(self, uidvalidity: int, first_uid: int, last_uid: int) -> list[IncomingMail]: ...


class DemoMailDelivery(Protocol):
    def save_message(self, mailbox: str, message: EmailMessage) -> None: ...


class ThreadRepository(ABC):
    @abstractmethod
    def find_thread_messages(self, message_ids: tuple[str, ...]) -> dict[str, ThreadMail]:
        """Ищет точные Message-ID в текущем ящике. При сбое возникает исключение MailboxReadError."""


class MatchResolver(Protocol):
    async def resolve(
        self, mail: MailForMatching, received_at: int | None,
        candidates: tuple[Project, ...], contexts: dict[str, str],
    ) -> Match: ...
