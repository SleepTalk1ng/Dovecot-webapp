from dataclasses import dataclass

from matching import MailForMatching
from projects import Project


@dataclass(frozen=True)
class Message:
    uidvalidity: int
    uid: int
    subject: str
    sender: str
    recipient: str
    message_id: str
    received_at: int | None
    preview: str
    status: str = "pending"
    project: Project | None = None
    reason: str = ""
    candidates: tuple[Project, ...] = ()


@dataclass(frozen=True)
class IncomingMail:
    message: Message
    matching: MailForMatching
    raw_mime: str


@dataclass(frozen=True)
class InboxSnapshot:
    user: str
    mailbox: str
    connection: str
    error: str
    demo_delivery: bool
    messages: tuple[Message, ...]
