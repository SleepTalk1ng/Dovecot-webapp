import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import default
from html.parser import HTMLParser


_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
MESSAGE_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")
_THREAD_TOKEN = re.compile(r"\\[\s\S]|[()]|" + MESSAGE_ID.pattern)
_ENCODED_FILENAME = re.compile(r";\s*(?:filename|name)\s*=\s*((?:=\?[^?\s]+\?[bq]\?[^?\s]+\?=\s*)+)", re.I)


@dataclass(frozen=True)
class MailContent:
    subject: str
    sender: str
    recipient: str
    cc: str
    message_id: str
    # Все ID из In-Reply-To нужны для разбора цепочки. В карточку письма попадает первый.
    reply_to_ids: tuple[str, ...]
    references: list[str]
    body: str
    html_text: str
    attachments: list[str]

    @property
    def in_reply_to(self) -> str | None:
        return self.reply_to_ids[0] if self.reply_to_ids else None


def received_datetime(timestamp: int, zone: timezone) -> datetime:
    return (_UNIX_EPOCH + timedelta(seconds=timestamp)).astimezone(zone)


def normalize_message_id(value: str) -> str:
    value = value.strip()
    if message_id := next(_message_ids(value), None):
        return message_id[1:-1]
    if value.startswith("<") and value.endswith(">"):
        return value[1:-1].strip()
    return value


def parse_mime(raw_mime: str | bytes) -> EmailMessage:
    if isinstance(raw_mime, str):
        raw_mime = raw_mime.encode("utf-8", errors="surrogateescape")
    return BytesParser(policy=default).parsebytes(raw_mime)


def mime_text(part: EmailMessage | None, *, utf8_transport: bool = False) -> str:
    if part is None:
        return ""
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "ascii"
    transfer_encoding = str(part.get("Content-Transfer-Encoding", "")).strip().lower()
    if utf8_transport and transfer_encoding in {"", "7bit", "8bit", "binary"}:
        # A JSON string can already contain Unicode for literal 8-bit body text.
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError:
            pass
    try:
        return payload.decode(charset)
    except LookupError:
        return payload.decode("utf-8", errors="replace")
    except UnicodeDecodeError:
        try:
            return payload.decode("utf-8")
        except UnicodeDecodeError:
            if charset in {"ascii", "us-ascii"}:
                charset = "utf-8"
            return payload.decode(charset, errors="replace")


class _HTMLTextParser(HTMLParser):
    hidden_tags = {"head", "script", "style", "template"}
    line_breaks = {"address", "blockquote", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "p", "tr"}

    def __init__(self) -> None:
        super().__init__()
        self.hidden_elements: list[str] = []
        self.text_chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.hidden_tags:
            self.hidden_elements.append(tag)
        elif tag in self.line_breaks and not self.hidden_elements:
            self.text_chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.hidden_elements:
            if tag == self.hidden_elements[-1]:
                self.hidden_elements.pop()
        elif tag in self.line_breaks:
            self.text_chunks.append("\n")
        elif tag in {"td", "th"}:
            self.text_chunks.append(" ")

    def handle_data(self, data: str) -> None:
        if not self.hidden_elements:
            self.text_chunks.append(data.replace("\r", " ").replace("\n", " "))

    def text(self) -> str:
        lines = (" ".join(line.split()) for line in "".join(self.text_chunks).splitlines())
        return "\n".join(filter(None, lines))


def _attachment_name(part: EmailMessage) -> str | None:
    name = part.get_filename()
    if name is not None:
        return name.strip()

    # Some senders leave an RFC 2047 filename unquoted, so the parameter parser loses it.
    for header, value in part.raw_items():
        if header.lower() in {"content-disposition", "content-type"} and (match := _ENCODED_FILENAME.search(value)):
            return str(default.header_factory("Subject", match[1].strip())).strip()
    return None


@dataclass(frozen=True)
class _BodyText:
    body: str = ""
    html_text: str = ""
    has_plain: bool = False


def _preferred_alternative(branches: list[_BodyText]) -> _BodyText:
    # Для каждого формата берём последнюю непустую версию независимо от другой.
    plain_body = next((part.body for part in reversed(branches) if part.has_plain), "")
    html_text = next((part.html_text for part in reversed(branches) if part.html_text), "")
    return _BodyText(body=plain_body or html_text, html_text=html_text, has_plain=bool(plain_body))


def _body_text(
    part: EmailMessage, attachments: list[str], *, utf8_transport: bool, include_body: bool = True,
) -> _BodyText:
    name = _attachment_name(part)
    if name is not None or part.is_attachment():
        if name:
            attachments.append(name)
        return _BodyText()

    content_type = part.get_content_type()
    if part.get_content_maintype() == "multipart":
        children = list(part.iter_parts())
        related_root = None
        if content_type == "multipart/related" and children:
            start = part.get_param("start")
            related_root = next((child for child in children if start and child.get("Content-ID") == start), children[0])
        branches = [
            _body_text(
                child, attachments, utf8_transport=utf8_transport,
                include_body=include_body and (related_root is None or child is related_root),
            )
            for child in children
        ]
        if content_type == "multipart/alternative":
            return _preferred_alternative(branches)
        return _BodyText(
            body="\n\n".join(branch.body for branch in branches if branch.body),
            html_text="\n\n".join(branch.html_text for branch in branches if branch.html_text),
            has_plain=any(branch.has_plain for branch in branches),
        )

    if not include_body or content_type not in {"text/plain", "text/html"}:
        return _BodyText()
    body = mime_text(part, utf8_transport=utf8_transport)
    if content_type == "text/html":
        parser = _HTMLTextParser()
        parser.feed(body)
        parser.close()
        html_text = parser.text()
        return _BodyText(body=html_text, html_text=html_text)
    body = body.replace("\r\n", "\n").replace("\r", "\n").strip()
    return _BodyText(body=body, has_plain=bool(body))


def _message_ids(value: str) -> Iterator[str]:
    comment_depth = 0
    for token in _THREAD_TOKEN.findall(value):
        if token == "(":
            comment_depth += 1
        elif token == ")" and comment_depth:
            comment_depth -= 1
        elif not comment_depth and token.startswith("<"):
            yield token


def _header_message_ids(message: EmailMessage, name: str) -> Iterator[str]:
    for value in message.get_all(name, []):
        yield from _message_ids(str(value))


def _decode_header(name: str, value: str) -> str:
    try:
        return str(default.header_fetch_parse(name, value)).strip()
    except (AttributeError, IndexError):
        # Some malformed address headers break the structured parser. Keep their display text.
        return str(default.header_fetch_parse("Subject", value)).strip()


def normalize_mail(raw_mime: str | bytes, *, header_fallbacks: Mapping[str, str] | None = None) -> MailContent:
    message = parse_mime(raw_mime)
    fallbacks = header_fallbacks or {}
    raw_headers: dict[str, str] = {}
    for name, value in message.raw_items():
        raw_headers.setdefault(name.lower(), value)

    def header(name: str) -> str:
        return _decode_header(name, raw_headers.get(name.lower(), "")) or _decode_header(name, fallbacks.get(name, ""))

    message_id = normalize_message_id(header("Message-ID"))
    attachments: list[str] = []
    text = _body_text(message, attachments, utf8_transport=isinstance(raw_mime, str))
    return MailContent(
        subject=header("Subject"), sender=header("From"), recipient=header("To"), cc=header("Cc"),
        message_id=f"<{message_id}>" if message_id else "",
        reply_to_ids=tuple(dict.fromkeys(_header_message_ids(message, "In-Reply-To"))),
        references=list(dict.fromkeys(_header_message_ids(message, "References"))),
        body=text.body,
        html_text=text.html_text,
        attachments=attachments,
    )
