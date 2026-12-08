from email.message import EmailMessage
from typing import Protocol

from matching import MailForMatching, Match
from projects import Project

from .models import IncomingMail


class MailboxReader(Protocol):
    def status(self) -> tuple[int, int]:
        """Возвращает UIDVALIDITY и UIDNEXT или возбуждает исключение MailboxReadError."""
        ...

    def fetch(self, uidvalidity: int, first_uid: int, last_uid: int) -> list[IncomingMail]: ...


class DemoMailDelivery(Protocol):
    def save_message(self, mailbox: str, message: EmailMessage) -> None: ...


class MatchResolver(Protocol):
    async def resolve(
        self, mail: MailForMatching, received_at: int | None,
        candidates: tuple[Project, ...], contexts: dict[str, str],
    ) -> Match: ...
