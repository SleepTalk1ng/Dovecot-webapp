class ArrivalError(Exception):
    pass


class MessageNotFound(ArrivalError):
    pass


class MessageStateChanged(ArrivalError):
    pass


class UnknownProject(ArrivalError):
    pass


class CatalogUnavailable(ArrivalError):
    pass


class DemoDeliveryForbidden(ArrivalError):
    pass


class MailboxNotReady(ArrivalError):
    pass


class InvalidMailDraft(ArrivalError):
    pass


class MailboxWriteError(ArrivalError):
    pass


class MailboxReadError(Exception):
    pass
