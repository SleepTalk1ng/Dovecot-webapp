from dataclasses import replace

from mail_arrival import (
    IncomingMail, MailFolder, MailScope, MessageNotFound, MessageStateChanged, resolve_threads,
)
from mail_search import SearchRepository, SearchRequest

from .models import TargetMail


class AmbiguousMailScope(Exception):
    pass


class MailLookup:
    def __init__(self, scope: MailScope, search: SearchRepository) -> None:
        self._scope = scope
        self._search = search

    def _uid_folder(self, target: TargetMail) -> tuple[MailFolder, int]:
        users = self._scope.users(target.user)
        if not users:
            raise MessageNotFound("Письмо не найдено.")
        if len(users) != 1:
            raise AmbiguousMailScope("Для поиска по uid укажите user.")
        user = users[0]
        folders = self._scope.folders(user, target.mailbox)
        if not folders:
            raise MessageNotFound("Письмо не найдено.")
        if len(folders) != 1:
            raise AmbiguousMailScope("Для поиска по uid укажите mailbox.")
        mailbox, (generation, _) = next(iter(folders.items()))
        return MailFolder(user, mailbox), generation

    def read(self, target: TargetMail) -> IncomingMail:
        if target.uid is not None:
            folder, generation = self._uid_folder(target)
            uid = target.uid
        else:
            # Поиск уже учитывает MailScope и отсеивает частичные совпадения HEADER.
            filters = SearchRequest(user=target.user, mailbox=target.mailbox, message_id=target.message_id)
            hits = iter(self._search.find_matches(filters))
            hit = next(hits, None)
            if hit is None:
                raise MessageNotFound("Письмо не найдено.")
            if next(hits, None) is not None:
                raise MessageStateChanged("Найдено несколько копий письма. Уточните user, mailbox или uid.")
            folder, generation, uid = hit.folder, hit.uidvalidity, hit.uid

        if target.uidvalidity is not None and target.uidvalidity != generation:
            raise MessageStateChanged("Указанный uidvalidity не совпадает с поколением папки.")
        reader = self._scope.directory.for_folder(folder)
        arrivals = reader.fetch(generation, uid, uid)
        if not arrivals:
            raise MessageNotFound("Письмо не найдено.")
        arrival = arrivals[0]
        if target.message_id is not None and target.message_id != arrival.message.message_id:
            raise MessageStateChanged("Message-ID найденного письма не совпадает с указанным.")

        (resolved,) = resolve_threads([arrival], reader)
        if reader.status()[0] != generation:
            raise MessageStateChanged("Во время чтения изменился uidvalidity папки.")
        message = replace(resolved.message, user=folder.user, mailbox=folder.mailbox)
        return replace(resolved, message=message)
