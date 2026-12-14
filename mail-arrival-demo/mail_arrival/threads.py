import logging
from collections.abc import Sequence
from dataclasses import replace

from matching import ThreadMail

from .errors import MailboxReadError
from .models import IncomingMail
from .ports import ThreadRepository


logger = logging.getLogger(__name__)
MAX_THREAD_ANCESTORS = 4
MAX_THREAD_LOOKUPS = 16


def _parent_ids(entry: ThreadMail) -> tuple[str, ...]:
    ids = tuple(dict.fromkeys(reference for reference in entry.mail.references if reference != entry.message_id))
    if len(ids) <= MAX_THREAD_LOOKUPS:
        return ids
    return (ids[0], *ids[-(MAX_THREAD_LOOKUPS - 1):])


def _thread_entry(arrival: IncomingMail) -> ThreadMail:
    message = arrival.message
    parent = (message.in_reply_to,) if message.in_reply_to else ()
    references = tuple(dict.fromkeys((*message.references, *arrival.matching.references, *parent)))
    return ThreadMail(message.message_id, replace(
        arrival.matching, references=references,
        attachments=tuple(message.attachments) or arrival.matching.attachments,
    ))


def _ordered_ancestor_ids(message_id: str, links: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    ordered_ids: list[str] = []
    visited = {message_id}

    def visit(ancestor_id: str) -> None:
        if ancestor_id in visited:
            return
        visited.add(ancestor_id)
        for reference in links.get(ancestor_id, ()):
            visit(reference)
        ordered_ids.append(ancestor_id)

    for ancestor_id in links[message_id]:
        visit(ancestor_id)
    return tuple(ordered_ids)


class _ThreadLookup:
    def __init__(self, entries: Sequence[ThreadMail], repository: ThreadRepository | None) -> None:
        self._repository = repository
        self._messages: dict[str, ThreadMail | None] = {}
        for entry in entries:
            if entry.message_id:
                self._messages.setdefault(entry.message_id, entry)

    def _load_missing(self, message_ids: tuple[str, ...]) -> None:
        if self._repository is None:
            return
        missing = tuple(message_id for message_id in message_ids if message_id not in self._messages)
        if not missing:
            return
        try:
            found = self._repository.find_thread_messages(missing)
        except MailboxReadError:
            logger.warning("Не удалось загрузить историю из почтового ящика. Используем доступные письма.")
            self._repository = None
        else:
            self._messages.update({message_id: found.get(message_id) for message_id in missing})

    def ancestors(self, entry: ThreadMail) -> tuple[tuple[str, ...], tuple[ThreadMail, ...]]:
        message_id = entry.message_id
        links = {message_id: _parent_ids(entry)}
        frontier = links[message_id][::-1]
        remaining = MAX_THREAD_LOOKUPS
        while frontier and remaining:
            next_ids = tuple(dict.fromkeys(ancestor_id for ancestor_id in frontier if ancestor_id not in links))
            next_ids = next_ids[:remaining]
            self._load_missing(next_ids)

            for ancestor_id in next_ids:
                parent = self._messages.get(ancestor_id)
                links[ancestor_id] = _parent_ids(parent) if parent is not None else ()
            frontier = tuple(reference for ancestor_id in next_ids for reference in reversed(links[ancestor_id]))
            remaining -= len(next_ids)

        ordered_ids = _ordered_ancestor_ids(message_id, links)
        history = tuple(parent for ancestor_id in ordered_ids if (parent := self._messages.get(ancestor_id)) is not None)
        return ordered_ids, history[-MAX_THREAD_ANCESTORS:]


def resolve_threads(
    arrivals: Sequence[IncomingMail], repository: ThreadRepository | None,
) -> list[IncomingMail]:
    entries = [_thread_entry(arrival) for arrival in arrivals]
    lookup = _ThreadLookup(entries, repository)
    resolved = []
    for arrival, entry in zip(arrivals, entries, strict=True):
        ordered_ids, history = lookup.ancestors(entry)
        message_ids = tuple(parent.message_id for parent in history)
        if entry.message_id:
            message_ids += (entry.message_id,)
        message = replace(
            arrival.message, thread_id=next(iter(ordered_ids), entry.message_id or None),
            thread_message_ids=message_ids,
        )
        matching = replace(entry.mail, references=ordered_ids, history=history)
        resolved.append(replace(arrival, message=message, matching=matching))
    return resolved
