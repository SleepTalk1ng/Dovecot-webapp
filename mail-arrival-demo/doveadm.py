import base64
import http.client
import json
import os
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import urlsplit

from mail_arrival import IncomingMail, MailboxReadError, MailboxWriteError, Message
from mail_content import MESSAGE_ID, mime_text, parse_mime
from matching import MailForMatching
from settings import DEFAULT_MAILBOX as MAILBOX
from settings import FILE_ENVIRONMENT, environment_flag, environment_timeout, environment_value


DEMO_URL = "http://127.0.0.1:18080/doveadm/v1"
DEMO_URLS = {
    DEMO_URL,
    "http://host.docker.internal:18080/doveadm/v1",
    "http://dovecot:8080/doveadm/v1",
    "https://127.0.0.1:18080/doveadm/v1",
    "https://dovecot:8080/doveadm/v1",
}
DEMO_USER = "demo@example.test"
FETCH_FIELDS = [
    "uid", "hdr.subject.utf8", "hdr.from.utf8", "hdr.to.utf8", "hdr.message-id",
    "date.received.unixtime", "body.preview", "text",
]
SEARCH_FETCH_FIELDS = [*FETCH_FIELDS, "guid", "flags"]


class DoveadmError(Exception):
    pass


@contextmanager
def _translate_mailbox_read_errors() -> Iterator[None]:
    try:
        yield
    except DoveadmError as error:
        raise MailboxReadError(str(error)) from error
    except (OSError, http.client.HTTPException) as error:
        raise MailboxReadError("Связь с Doveadm прервалась. Повторяем подключение.") from error
    except (ValueError, KeyError, TypeError) as error:
        raise MailboxReadError("Ответ Doveadm не удалось прочитать. Повторяем подключение.") from error


class Doveadm:
    def __init__(self) -> None:
        url = environment_value("DOVEADM_URL", DEMO_URL)
        self.endpoint = urlsplit(url)
        if self.endpoint.scheme not in {"http", "https"} or not self.endpoint.hostname:
            raise DoveadmError("DOVEADM_URL должен указывать на HTTP- или HTTPS-адрес Doveadm.")
        self.user = environment_value("DEFAULT_MAIL_USER", DEMO_USER, legacy_name="DOVEADM_MAILBOX_USER")
        self.mailbox = MAILBOX
        self.timeout = environment_timeout("DOVEADM_TIMEOUT", 5)
        is_demo_url = url in DEMO_URLS
        self.demo_delivery = is_demo_url and self.user == DEMO_USER
        # При переопределении URL через переменную окружения процесса нельзя использовать пароль из .env для другого адреса.
        file_url = FILE_ENVIRONMENT.get("DOVEADM_URL", DEMO_URL)
        file_password = FILE_ENVIRONMENT.get("DOVEADM_PASSWORD", "") if url == file_url else ""
        password = os.getenv("DOVEADM_PASSWORD", file_password)
        username = environment_value("DOVEADM_USER", "doveadm")
        credentials = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
        self.headers = {"Authorization": f"Basic {credentials}", "Content-Type": "application/json"}
        self.tls: ssl.SSLContext | None = None
        if self.endpoint.scheme == "https":
            if environment_flag("DOVEADM_VERIFY_TLS", default=not is_demo_url):
                self.tls = ssl.create_default_context()
            else:
                self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                self.tls.check_hostname = False
                self.tls.verify_mode = ssl.CERT_NONE

    def command(self, name, **arguments):
        endpoint = self.endpoint
        if self.tls is None:
            connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=self.timeout)
        else:
            connection = http.client.HTTPSConnection(
                endpoint.hostname, endpoint.port, timeout=self.timeout, context=self.tls,
            )
        try:
            request = [[name, {"user": self.user, **arguments}, "inbox-demo"]]
            connection.request("POST", self.endpoint.path or "/doveadm/v1", json.dumps(request), self.headers)
            response = connection.getresponse()
            if response.status != 200:
                raise DoveadmError(f"Doveadm вернул HTTP {response.status}.")
            envelope = json.loads(response.read())
        finally:
            connection.close()

        if not isinstance(envelope, list) or len(envelope) != 1:
            raise DoveadmError("Неожиданный ответ Doveadm.")
        entry = envelope[0]
        if not isinstance(entry, list) or len(entry) != 3 or entry[2] != "inbox-demo":
            raise DoveadmError("Неожиданный ответ Doveadm.")
        if entry[0] != "doveadmResponse":
            raise DoveadmError(f"Doveadm не выполнил {name}.")
        if name == "save" and entry[1] is None:
            return []
        if not isinstance(entry[1], list) or any(not isinstance(row, dict) for row in entry[1]):
            raise DoveadmError(f"Doveadm вернул неожиданные данные для {name}.")
        return entry[1]

    def mailbox_query(self, mailbox: str) -> list[str] | None:
        if "*" not in mailbox and "%" not in mailbox:
            return ["mailbox", mailbox]

        # MAILBOX интерпретирует эти символы как часть маски. Ищем ящик с точным именем и используем его GUID.
        for row in self.command("mailboxStatus", field=["guid"], mailboxMask=[mailbox]):
            if row["mailbox"] == mailbox:
                return ["mailbox-guid", row["guid"]]
        return None

    def search_uids(self, query: list[str]) -> set[int]:
        return {int(row["uid"]) for row in self.command("search", query=query)}

    def fetch_by_uids(self, mailbox_query: list[str], uids: list[int]) -> list[dict]:
        if not uids:
            return []
        uid_set = ",".join(map(str, uids))
        return self.command("fetch", field=SEARCH_FETCH_FIELDS, query=[*mailbox_query, "UID", uid_set])

    def status(self) -> tuple[int, int]:
        with _translate_mailbox_read_errors():
            rows = self.command("mailboxStatus", field=["uidvalidity", "uidnext"], mailboxMask=[self.mailbox])
            if len(rows) != 1:
                raise DoveadmError(f"Не удалось прочитать состояние {self.mailbox}.")
            uidvalidity, uidnext = int(rows[0]["uidvalidity"]), int(rows[0]["uidnext"])
        return uidvalidity, uidnext

    def fetch(self, uidvalidity: int, first_uid: int, last_uid: int) -> list[IncomingMail]:
        messages: list[IncomingMail] = []
        with _translate_mailbox_read_errors():
            rows = self.command(
                "fetch", field=FETCH_FIELDS, query=["mailbox", self.mailbox, "uid", f"{first_uid}:{last_uid}"],
            )
            for row in rows:
                uid = int(row["uid"])
                if not first_uid <= uid <= last_uid:
                    raise DoveadmError("Doveadm вернул письмо за пределами запроса.")
                received_at = row.get("date.received.unixtime")
                card = Message(
                    uidvalidity=uidvalidity,
                    uid=uid,
                    subject=str(row.get("hdr.subject.utf8") or "Без темы").strip(),
                    sender=str(row.get("hdr.from.utf8") or "Отправитель не указан").strip(),
                    recipient=str(row.get("hdr.to.utf8") or "").strip(),
                    message_id=str(row.get("hdr.message-id") or "").strip(),
                    received_at=int(received_at) if received_at else None,
                    preview=str(row.get("body.preview") or "").strip(),
                )
                raw_mime = str(row.get("text") or "")
                raw = parse_mime(raw_mime)
                body = mime_text(raw.get_body(preferencelist=("plain",)))
                headers = (*raw.get_all("In-Reply-To", []), *raw.get_all("References", []))
                references = tuple(dict.fromkeys(MESSAGE_ID.findall(" ".join(map(str, headers)))))
                sender = parseaddr(card.sender)[1]
                matching = MailForMatching(card.subject, body, sender if "@" in sender else "", references)
                messages.append(IncomingMail(card, matching, raw_mime))
        return sorted(messages, key=lambda arrival: arrival.message.uid)

    def save_message(self, mailbox: str, message: EmailMessage) -> None:
        try:
            self.command("save", mailbox=mailbox, file=message.as_bytes().decode("ascii"))
        except (DoveadmError, OSError, http.client.HTTPException, ValueError) as error:
            raise MailboxWriteError("Не удалось подтвердить сохранение письма в Dovecot.") from error
