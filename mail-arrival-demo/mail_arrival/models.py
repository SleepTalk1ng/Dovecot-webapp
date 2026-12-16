from dataclasses import dataclass, field

from matching import MailForMatching, MatchSource
from projects import Project


MessageKey = tuple[str, str, int, int]


@dataclass(frozen=True)
class Message:
    uidvalidity: int# Поколение почтовой папки. При смене UIDVALIDITY прежние UID могут указывать на другие письма.
    uid: int # Номер письма внутри папки и её текущего поколения.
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
    cc: str = "" # Имена и адреса получателей копии.
    in_reply_to: str | None = None
    references: list[str] = field(default_factory=list) # ID из заголовка References этого письма в исходном порядке, без повторов.
    attachments: list[str] = field(default_factory=list)# Декодированные имена вложений.
    thread_id: str | None = None# Message-ID предполагаемого корня цепочки. Для письма без ссылок берётся его собственный Message-ID.
    thread_message_ids: tuple[str, ...] = ()# ID найденных писем-предков (до MAX_THREAD_ANCESTORS), затем ID текущего письма, если он есть.
    matched_by: MatchSource | None = None
    confidence: float | None = None
    user: str = ""
    mailbox: str = ""

    @property
    def key(self) -> MessageKey:
        return self.user, self.mailbox, self.uidvalidity, self.uid


@dataclass(frozen=True)
class IncomingMail:
    message: Message
    matching: MailForMatching
    raw_mime: str
    html_text: str = ""
    guid: str = ""


@dataclass(frozen=True)
class MailFolder:
    user: str
    mailbox: str


@dataclass(frozen=True)
class InboxCursor:
    uidvalidity: int
    last_uid: int


@dataclass(frozen=True)
class InboxSnapshot:
    user: str
    mailbox: str
    connection: str
    error: str
    demo_delivery: bool
    messages: tuple[Message, ...]
