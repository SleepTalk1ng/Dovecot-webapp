from .directory import MailScope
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
from .models import InboxCursor, InboxSnapshot, IncomingMail, MailFolder, Message
from .ports import ArrivalNotifier, DemoMailDelivery, MailboxReader, MailDirectory, MatchResolver, ThreadRepository
from .service import InboxService
from .threads import resolve_threads
from .watcher import MailWatcher, watch_inbox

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
    "MailDirectory",
    "MailFolder",
    "MailScope",
    "MailWatcher",
    "MatchResolver",
    "Message",
    "MessageNotFound",
    "MessageStateChanged",
    "ThreadRepository",
    "UnknownProject",
    "resolve_threads",
    "watch_inbox",
]
