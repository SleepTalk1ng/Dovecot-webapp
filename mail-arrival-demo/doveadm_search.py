import http.client
from html.parser import HTMLParser
from typing import Any

from doveadm import Doveadm, DoveadmError
from mail_content import MESSAGE_ID, mime_text, normalize_message_id, parse_mime
from mail_search import SearchItem, SearchMatches, SearchRequest, SearchUnavailable


_DOVEADM_FAILURES = (DoveadmError, OSError, http.client.HTTPException, ValueError, KeyError, TypeError)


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


def build_search_query(
    mailbox_query: list[str], *, uid: int | None = None, message_id: str | None = None, keywords: str | None = None,
) -> list[str]:
    conditions = []
    if uid is not None:
        conditions.append(["UID", str(uid)])
    normalized_id = normalize_message_id(message_id or "")
    if normalized_id:
        conditions.append(_message_id_condition(normalized_id))
    for term in dict.fromkeys((keywords or "").split()):
        conditions.extend((["SUBJECT", term], ["BODY", term]))

    if not conditions:
        return [*mailbox_query, "ALL"]
    if len(conditions) == 1:
        return [*mailbox_query, *conditions[0]]

    # Группируем условия OR, чтобы ограничения по ящику, адресам и флагам действовали на каждую ветвь.
    query = [*mailbox_query, "(", *conditions[0]]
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

    query = build_search_query(
        scope, uid=filters.uid, message_id=filters.message_id, keywords=filters.keywords,
    )
    matching_uids = client.search_uids(query)
    message_id = normalize_message_id(filters.message_id or "")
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
    if filters.uid is None and not (filters.keywords or "").strip():
        return matching_uids & exact_id_uids

    partial_id_uids = (matching_uids & {int(row["uid"]) for row in header_matches}) - exact_id_uids
    if filters.uid is not None:
        partial_id_uids.discard(filters.uid)
    if not partial_id_uids or not (filters.keywords or "").strip():
        return matching_uids - partial_id_uids

    # При частичном совпадении идентификатора письмо всё ещё может удовлетворять условию поиска по ключевому слову в исходном выражении OR.
    keyword_query = build_search_query(scope, keywords=filters.keywords)
    partial_id_uids -= client.search_uids(keyword_query)
    return matching_uids - partial_id_uids


class _HTMLTextParser(HTMLParser):
    hidden_tags = {"head", "script", "style", "template"}
    line_breaks = {"address", "blockquote", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "tr"}

    def __init__(self) -> None:
        super().__init__()
        self.hidden_elements: list[str] = []
        self.text_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.hidden_tags:
            self.hidden_elements.append(tag)
            return
        if tag in self.line_breaks and not self.hidden_elements:
            self.text_chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden_elements and tag == self.hidden_elements[-1]:
            self.hidden_elements.pop()
            return
        if tag in self.line_breaks and not self.hidden_elements:
            self.text_chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden_elements:
            self.text_chunks.append(data.replace("\r", " ").replace("\n", " "))

    def text(self) -> str:
        lines = (" ".join(line.split()) for line in "".join(self.text_chunks).splitlines())
        return "\n".join(filter(None, lines))


def search_item(row: dict[str, Any], mailbox: str) -> SearchItem:
    message = parse_mime(row.get("text") or "")
    body_part = message.get_body(preferencelist=("plain", "html"))
    body = mime_text(body_part)
    if body_part is not None and body_part.get_content_subtype() == "html":
        parser = _HTMLTextParser()
        parser.feed(body)
        parser.close()
        body = parser.text()

    reply_to = MESSAGE_ID.search(str(message.get("In-Reply-To", "")))
    references = MESSAGE_ID.findall(" ".join(map(str, message.get_all("References", []))))
    message_id = normalize_message_id(row.get("hdr.message-id") or "")
    received_at = row.get("date.received.unixtime")
    return SearchItem(
        uid=int(row["uid"]),
        message_id=f"<{message_id}>" if message_id else "",
        mailbox=mailbox,
        subject=(row.get("hdr.subject.utf8") or "").strip(),
        sender=(row.get("hdr.from.utf8") or "").strip(),
        recipient=(row.get("hdr.to.utf8") or "").strip(),
        received_at=int(received_at) if received_at not in (None, "") else None,
        flags=(row.get("flags") or "").split(),
        preview=(row.get("body.preview") or "").strip(),
        body=body.strip(),
        in_reply_to=reply_to.group() if reply_to else None,
        references=list(dict.fromkeys(references)),
    )
