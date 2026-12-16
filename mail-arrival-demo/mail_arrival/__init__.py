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
from .models import InboxCursor, InboxSnapshot, IncomingMail, Message
from .ports import ArrivalNotifier, DemoMailDelivery, MailboxReader, MatchResolver, ThreadRepository
from .service import InboxService
from .watcher import watch_inbox

__all__ = [
    "ArrivalError",
    "ArrivalNotifier",
    "CatalogUnavailable",
    "DemoDeliveryForbidden",
    "DemoMailDelivery",
    "InboxCursor",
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
