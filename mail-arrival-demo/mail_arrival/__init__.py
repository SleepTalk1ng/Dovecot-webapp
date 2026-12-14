from .draft import MailDraft
from .errors import (
    ArrivalError,
    CatalogUnavailable,
    DemoDeliveryForbidden,
    InvalidMailDraft,
    MailboxNotReady,
    MailboxReadError,
    MailboxWriteError,
    MessageNotFound,
    MessageStateChanged,
    UnknownProject,
)
from .models import InboxSnapshot, IncomingMail, Message
from .ports import DemoMailDelivery, MailboxReader, MatchResolver, ThreadRepository
from .service import InboxService
from .watcher import watch_inbox

__all__ = [
    "ArrivalError",
    "CatalogUnavailable",
    "DemoDeliveryForbidden",
    "DemoMailDelivery",
    "InboxService",
    "InboxSnapshot",
    "IncomingMail",
    "InvalidMailDraft",
    "MailDraft",
    "MailboxNotReady",
    "MailboxReadError",
    "MailboxReader",
    "MailboxWriteError",
    "MatchResolver",
    "Message",
    "MessageNotFound",
    "MessageStateChanged",
    "ThreadRepository",
    "UnknownProject",
    "watch_inbox",
]
