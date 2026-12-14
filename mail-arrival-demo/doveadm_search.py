import http.client
from datetime import datetime, timedelta, timezone
from typing import Any

from doveadm import Doveadm, DoveadmError, fetch_mail_content
from mail_content import normalize_message_id
from mail_search import SearchItem, SearchMatches, SearchRequest, SearchUnavailable, normalize_keywords
from settings import SEARCH_TIMEZONE


_DOVEADM_FAILURES = (DoveadmError, OSError, http.client.HTTPException, ValueError, KeyError, TypeError, OverflowError)
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


class DoveadmSearchRepository:
    def __init__(self, client: Doveadm) -> None:
        self._client = client

    def find_matches(self, filters: SearchRequest) -> SearchMatches | None:
        try:
            mailbox_query = self._client.mailbox_query(filters.mailbox)
            if not mailbox_query:
                return None
            uids = _matching_uids(self._client, mailbox_query, filters)
        except _DOVEADM_FAILURES as error:
            raise SearchUnavailable from error

        return _DoveadmMatches(self._client, filters.mailbox, mailbox_query, uids)


class _DoveadmMatches:
    def __init__(self, client: Doveadm, mailbox: str, mailbox_query: list[str], uids: set[int]) -> None:
        self._client = client
        self._mailbox = mailbox
        self._mailbox_query = mailbox_query
        self.uids = uids

    def fetch_items(self, uids: list[int]) -> list[SearchItem]:
        try:
            rows = self._client.fetch_by_uids(self._mailbox_query, uids)
            rows_by_uid = {int(row["uid"]): row for row in rows}
            return [search_item(rows_by_uid[uid], self._mailbox) for uid in uids if uid in rows_by_uid]
        except _DOVEADM_FAILURES as error:
            raise SearchUnavailable from error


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


def _matching_uids(client: Doveadm, mailbox_query: list[str], filters: SearchRequest) -> set[int]:
    scope = [*mailbox_query]
    for header, value in (("FROM", filters.sender), ("TO", filters.recipient)):
        if term := (value or "").strip():
            scope.extend((header, term))
    for flag in dict.fromkeys(filters.flags or []):
        if flag.startswith("\\"):
            scope.append(flag[1:].upper())
        else:
            scope.extend(("KEYWORD", flag))

    terms = normalize_keywords(filters.keywords)
    message_id = normalize_message_id(filters.message_id or "")
    query = _build_search_query(scope, uid=filters.uid, message_id=message_id, terms=terms)
    if query is None:
        return set()
    matching_uids = client.search_uids(query)
    if not message_id or not matching_uids:
        return matching_uids

    # HEADER ищет по подстроке, поэтому перед разбиением на страницы сравниваем идентификаторы целиком.
    header_matches = client.command(
        "fetch", field=["uid", "hdr.message-id"], query=[*scope, *_message_id_condition(message_id)],
    )
    exact_id_uids = {
        int(row["uid"]) for row in header_matches
        if normalize_message_id(row.get("hdr.message-id") or "") == message_id
    }
    if filters.uid is None and not terms:
        return matching_uids & exact_id_uids

    partial_id_uids = (matching_uids & {int(row["uid"]) for row in header_matches}) - exact_id_uids
    if filters.uid is not None:
        partial_id_uids.discard(filters.uid)
    if not partial_id_uids or not terms:
        return matching_uids - partial_id_uids

    # Письмо с частичным совпадением ID может подходить по всем ключевым словам.
    keyword_query = [*scope, *_keyword_conditions(terms)]
    partial_id_uids -= client.search_uids(keyword_query)
    return matching_uids - partial_id_uids


def search_item(row: dict[str, Any], mailbox: str) -> SearchItem:
    content = fetch_mail_content(row)
    received_timestamp = row.get("date.received.unixtime")
    received_at = None
    if received_timestamp not in (None, ""):
        received_at_utc = _UNIX_EPOCH + timedelta(seconds=int(received_timestamp))
        received_at = received_at_utc.astimezone(SEARCH_TIMEZONE)

    return SearchItem(
        uid=int(row["uid"]),
        message_id=content.message_id,
        mailbox=mailbox,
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
