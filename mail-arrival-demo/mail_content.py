import re
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import default


MESSAGE_ID = re.compile(r"<[^<>\s@]+@[^<>\s@]+>")


def normalize_message_id(value: str) -> str:
    value = value.strip()
    if value.startswith("<") and value.endswith(">"):
        return value[1:-1]
    return value


def parse_mime(raw_mime: str) -> EmailMessage:
    return BytesParser(policy=default).parsebytes(raw_mime.encode("utf-8"))


def mime_text(part: EmailMessage | None) -> str:
    if part is None:
        return ""
    try:
        return part.get_content()
    except (LookupError, ValueError):
        return ""
