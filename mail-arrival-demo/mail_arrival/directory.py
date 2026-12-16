from dataclasses import dataclass

from settings import DiscoveryMode, MailSettings

from .errors import MailboxReadError
from .ports import MailDirectory


@dataclass(frozen=True)
class MailScope:
    """Имена из HTTP-запроса только сужают доступную область Dovecot."""

    directory: MailDirectory
    rules: MailSettings

    def users(self, requested: str | None = None) -> list[str]:
        if requested is not None and not self.rules.includes_user(requested):
            return []
        if self.rules.discovery_mode is DiscoveryMode.MANUAL:
            names = list(self.rules.users)
        else:
            names = self.directory.list_users(self.rules.discovery_mode)
        selected = {
            name.casefold(): name for name in names
            if self.rules.includes_user(name) and (requested is None or requested.casefold() == name.casefold())
        }
        return list(selected.values())

    def folders(self, user: str, requested: str | None = None) -> dict[str, tuple[int, int]]:
        if not self.rules.includes_user(user) or (requested is not None and not self.rules.includes_mailbox(requested)):
            return {}
        folders = {
            name: status for name, status in self.directory.mailbox_statuses(user).items()
            if self.rules.includes_mailbox(name) and (requested is None or name == requested)
        }
        for generation, next_uid in folders.values():
            if not 1 <= generation < 2**32 or not 1 <= next_uid <= 2**32:
                raise MailboxReadError("Некорректное состояние папки Dovecot.")
        return folders
