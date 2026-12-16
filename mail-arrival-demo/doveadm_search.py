import http.client
from collections import defaultdict
from collections.abc import Iterator, Sequence
from typing import Any

from doveadm import Doveadm, DoveadmError, fetch_mail_content
from mail_arrival import MailboxReadError, MailFolder, MailScope
from mail_content import normalize_message_id, received_datetime
from mail_search import SearchHit, SearchItem, SearchRepository, SearchRequest, SearchUnavailable, normalize_keywords
from settings import SEARCH_TIMEZONE


_DOVEADM_FAILURES = (
    MailboxReadError, DoveadmError, OSError, http.client.HTTPException, ValueError, KeyError, TypeError, OverflowError,
)
FOLDERS_PER_QUERY = 50


class DoveadmSearchRepository(SearchRepository):
    def __init__(self, client: Doveadm, scope: MailScope) -> None:
        self._client = client
        self._scope = scope

    def find_matches(self, filters: SearchRequest) -> Iterator[SearchHit]:
        terms = normalize_keywords(filters.keywords)
        message_id = normalize_message_id(filters.message_id or "")
        if terms == () and not message_id and filters.uid is None:
            return
        try:
            for user in self._scope.users(filters.user):
                statuses = self._scope.folders(user, filters.mailbox)
                names = [
                    name for name, (generation, next_uid) in statuses.items()
                    if next_uid > 1 and filters.uidvalidity in (None, generation)
                ]
                for start in range(0, len(names), FOLDERS_PER_QUERY):
                    group = names[start:start + FOLDERS_PER_QUERY]
                    reader = self._client.for_folder(MailFolder(user, group[0]))
                    conditions = _folder_conditions(reader, group)
                    if not conditions:
                        continue
                    rows = _matching_rows(reader, conditions, filters, message_id, terms)
                    for (mailbox, uid), timestamp in rows.items():
                        if mailbox in group:
                            yield SearchHit(MailFolder(user, mailbox), statuses[mailbox][0], uid, timestamp)
        except _DOVEADM_FAILURES as error:
            raise SearchUnavailable from error

    def fetch_items(self, hits: Sequence[SearchHit]) -> list[SearchItem]:
        groups: dict[MailFolder, list[SearchHit]] = defaultdict(list)
        for hit in hits:
            groups[hit.folder].append(hit)
        items: dict[SearchHit, SearchItem] = {}
        try:
            for folder, group in groups.items():
                reader = self._client.for_folder(folder)
                scope = reader.mailbox_query(folder.mailbox)
                if scope is None:
                    continue
                rows = reader.fetch_by_uids(scope, [hit.uid for hit in group])
                # Между поиском и чтением папка могла быть пересоздана с теми же UID.
                generation, _ = reader.status()
                if generation != group[0].uidvalidity:
                    raise SearchUnavailable
                by_uid = {int(row["uid"]): row for row in rows}
                for hit in group:
                    if hit.uid in by_uid:
                        items[hit] = search_item(by_uid[hit.uid], folder, generation)
        except _DOVEADM_FAILURES as error:
            raise SearchUnavailable from error
        return [items[hit] for hit in hits if hit in items]


def _folder_conditions(reader: Doveadm, names: Sequence[str]) -> list[str]:
    conditions: list[str] = []
    for name in names:
        query = reader.mailbox_query(name)
        if query:
            if conditions:
                conditions.append("OR")
            conditions.extend(query)
    return ["(", *conditions, ")"] if len(conditions) > 2 else conditions


def _message_id_condition(message_id: str) -> list[str]:
    return ["HEADER", "Message-ID", message_id]


def _keyword_conditions(terms: tuple[str, ...]) -> list[str]:
    conditions: list[str] = []
    for term in terms:
        conditions.extend(("(", "SUBJECT", term, "OR", "BODY", term, ")"))
    return conditions


def build_search_query(
    mailbox_query: list[str], *, uid: int | None = None, message_id: str | None = None, keywords: str | None = None,
) -> list[str]:
    query = _build_search_query(
        mailbox_query, uid=uid, message_id=normalize_message_id(message_id or ""), terms=normalize_keywords(keywords),
    )
    return query if query is not None else [*mailbox_query, "NOT", "ALL"]


def _build_search_query(
    scope: list[str], *, uid: int | None, message_id: str, terms: tuple[str, ...] | None,
) -> list[str] | None:
    conditions: list[list[str]] = []
    if uid is not None:
        conditions.append(["UID", str(uid)])
    if message_id:
        conditions.append(_message_id_condition(message_id))
    if terms:
        keyword_conditions = _keyword_conditions(terms)
        # Соседние группы в Doveadm соединяются через AND. В общем OR это одна ветвь.
        if conditions and len(terms) > 1:
            keyword_conditions = ["(", *keyword_conditions, ")"]
        conditions.append(keyword_conditions)

    if not conditions:
        return [*scope, "ALL"] if terms is None else None
    if len(conditions) == 1:
        return [*scope, *conditions[0]]

    # Группируем условия OR, чтобы ограничения по ящику, адресам и флагам действовали на каждую ветвь.
    query = [*scope, "(", *conditions[0]]
    for condition in conditions[1:]:
        query.extend(("OR", *condition))
    return [*query, ")"]


def _matching_rows(
    client: Doveadm, mailbox_query: list[str], filters: SearchRequest, message_id: str, terms: tuple[str, ...] | None,
) -> dict[tuple[str, int], int | None]:
    scope = [*mailbox_query]
    for header, value in (("FROM", filters.sender), ("TO", filters.recipient)):
        if term := (value or "").strip():
            scope.extend((header, term))
    for flag in dict.fromkeys(filters.flags or []):
        if flag.startswith("\\"):
            scope.append(flag[1:].upper())
        else:
            scope.extend(("KEYWORD", flag))

    query = _build_search_query(scope, uid=filters.uid, message_id=message_id, terms=terms)
    if query is None:
        return {}
    fields = ["mailbox", "uid", "date.received.unixtime"]
    if message_id:
        fields.append("hdr.message-id")
    matches: dict[tuple[str, int], int | None] = {}
    partial: set[tuple[str, int]] = set()
    for row in client.command("fetch", field=fields, query=query):
        key = row["mailbox"], int(row["uid"])
        timestamp = row.get("date.received.unixtime")
        matches[key] = int(timestamp) if timestamp not in (None, "") else None
        if message_id and key[1] != filters.uid:
            stored = normalize_message_id(row.get("hdr.message-id") or "")
            if stored != message_id:
                partial.add(key)

    # HEADER ищет подстроку. Неточное совпадение допустимо только по другой ветви OR.
    if partial and terms:
        rows = client.command("fetch", field=["mailbox", "uid"], query=[*scope, *_keyword_conditions(terms)])
        partial.difference_update((row["mailbox"], int(row["uid"])) for row in rows)
    for key in partial:
        matches.pop(key)
    return matches


def search_item(row: dict[str, Any], folder: MailFolder, uidvalidity: int) -> SearchItem:
    content = fetch_mail_content(row)
    received_timestamp = row.get("date.received.unixtime")
    received_at = None
    if received_timestamp not in (None, ""):
        received_at = received_datetime(int(received_timestamp), SEARCH_TIMEZONE)

    return SearchItem(
        uid=int(row["uid"]),
        message_id=content.message_id,
        user=folder.user, mailbox=folder.mailbox, uidvalidity=uidvalidity,
        subject=content.subject,
        sender=content.sender,
        recipient=content.recipient,
        cc=content.cc,
        received_at=received_at,
        flags=(row.get("flags") or "").split(),
        preview=(row.get("body.preview") or "").strip(),
        body=content.body,
        html_text=content.html_text,
        in_reply_to=content.in_reply_to,
        references=content.references,
        attachments=content.attachments,
    )
