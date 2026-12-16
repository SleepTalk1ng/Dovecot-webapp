import base64
import http.client
import json
import os
import re
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from copy import copy
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any
from urllib.parse import urlsplit

from mail_arrival import (
    IncomingMail, MailboxReadError, MailboxWriteError, MailDirectory, MailFolder, Message, ThreadRepository,
)
from mail_content import MailContent, normalize_mail, normalize_message_id
from matching import MailForMatching, ThreadMail
from settings import DiscoveryMode, FILE_ENVIRONMENT, environment_flag, environment_timeout, environment_value


DEMO_URL = "http://127.0.0.1:18080/doveadm/v1"
DEMO_URLS = {
    DEMO_URL,
    "http://host.docker.internal:18080/doveadm/v1",
    "http://dovecot:8080/doveadm/v1",
    "https://127.0.0.1:18080/doveadm/v1",
    "https://dovecot:8080/doveadm/v1",
}
DEMO_USER = "demo@example.test"
# У старых установок этот адрес и папка нужны для привязки одиночного курсора.
MAILBOX = environment_value("DEFAULT_MAILBOX") or "INBOX"
FETCH_FIELDS = [
    "uid", "hdr.subject.utf8", "hdr.from.utf8", "hdr.to.utf8", "hdr.message-id",
    "date.received.unixtime", "body.preview", "text", "guid",
]
SEARCH_FETCH_FIELDS = [*FETCH_FIELDS, "flags"]


def fetch_mail_content(row: dict[str, Any]) -> MailContent:
    return normalize_mail(row.get("text") or "", header_fallbacks={
        "Subject": row.get("hdr.subject.utf8") or "",
        "From": row.get("hdr.from.utf8") or "",
        "To": row.get("hdr.to.utf8") or "",
        "Message-ID": row.get("hdr.message-id") or "",
    })


def _matching_mail(content: MailContent) -> MailForMatching:
    sender = parseaddr(content.sender)[1]
    references = tuple(dict.fromkeys((*content.references, *content.reply_to_ids)))
    return MailForMatching(
        content.subject or "Без темы", content.body, sender if "@" in sender else "",
        references=references, attachments=tuple(content.attachments),
    )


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


class Doveadm(ThreadRepository, MailDirectory):
    def __init__(self) -> None:
        url = environment_value("DOVEADM_URL", DEMO_URL)
        self.endpoint = urlsplit(url)
        if self.endpoint.scheme not in {"http", "https"} or not self.endpoint.hostname:
            raise DoveadmError("DOVEADM_URL должен указывать на HTTP- или HTTPS-адрес Doveadm.")
        self.user = environment_value("DEFAULT_MAIL_USER", legacy_name="DOVEADM_MAILBOX_USER") or DEMO_USER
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

    def _request(self, name: str, arguments: dict[str, Any]) -> Any:
        endpoint = self.endpoint
        if self.tls is None:
            connection = http.client.HTTPConnection(endpoint.hostname, endpoint.port, timeout=self.timeout)
        else:
            connection = http.client.HTTPSConnection(
                endpoint.hostname, endpoint.port, timeout=self.timeout, context=self.tls,
            )
        try:
            request = [[name, arguments, "inbox-demo"]]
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
        return entry[1]

    def command(self, name: str, **arguments: Any) -> list[dict[str, Any]]:
        rows = self._request(name, {"user": self.user, **arguments})
        if name == "save" and rows is None:
            return []
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise DoveadmError(f"Doveadm вернул неожиданные данные для {name}.")
        return rows

    def list_users(self, mode: DiscoveryMode) -> list[str]:
        if mode is DiscoveryMode.MANUAL:
            raise ValueError("В режиме manual список пользователей задаётся в MAIL_USERS.")
        with _translate_mailbox_read_errors():
            if mode is DiscoveryMode.FILESYSTEM:
                rows = self._request("fsIterDirs", {"filterName": "users", "path": "./"})
                if not isinstance(rows, list):
                    raise DoveadmError("Doveadm вернул некорректный список каталогов.")
                users = [row["path"] for row in rows]
                return [name for name in users if re.fullmatch(r"[\w@.+-]+", name) and not name.startswith(".")]
            response = self._request("user", {"userMask": ["*"]})
            users = response["userList"]
            if not isinstance(users, list) or not all(isinstance(user, str) and user.strip() for user in users):
                raise DoveadmError("Doveadm вернул некорректный список пользователей.")
            return users

    def mailbox_statuses(self, user: str) -> dict[str, tuple[int, int]]:
        with _translate_mailbox_read_errors():
            rows = self.command("mailboxStatus", user=user, field=["uidvalidity", "uidnext"], mailboxMask=["*"])
            return {
                row["mailbox"]: (int(row["uidvalidity"]), int(row["uidnext"]))
                for row in rows if isinstance(row["mailbox"], str) and row["mailbox"]
            }

    def for_folder(self, folder: MailFolder) -> "Doveadm":
        reader = copy(self)
        reader.user, reader.mailbox = folder.user, folder.mailbox
        reader.demo_delivery = False
        return reader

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
            rows = [row for row in rows if row.get("mailbox", self.mailbox) == self.mailbox]
            if len(rows) != 1:
                raise DoveadmError(f"Не удалось прочитать состояние {self.mailbox}.")
            uidvalidity, uidnext = int(rows[0]["uidvalidity"]), int(rows[0]["uidnext"])
        return uidvalidity, uidnext

    def fetch(self, uidvalidity: int, first_uid: int, last_uid: int) -> list[IncomingMail]:
        messages: list[IncomingMail] = []
        with _translate_mailbox_read_errors():
            scope = self.mailbox_query(self.mailbox)
            if scope is None:
                raise DoveadmError("Папка больше не доступна.")
            rows = self.command(
                "fetch", field=FETCH_FIELDS, query=[*scope, "uid", f"{first_uid}:{last_uid}"],
            )
            for row in rows:
                uid = int(row["uid"])
                if not first_uid <= uid <= last_uid:
                    raise DoveadmError("Doveadm вернул письмо за пределами запроса.")
                received_at = row.get("date.received.unixtime")
                content = fetch_mail_content(row)
                card = Message(
                    uidvalidity=uidvalidity,
                    uid=uid,
                    subject=content.subject or "Без темы",
                    sender=content.sender or "Отправитель не указан",
                    recipient=content.recipient,
                    message_id=content.message_id,
                    received_at=int(received_at) if received_at not in (None, "") else None,
                    preview=str(row.get("body.preview") or "").strip(),
                    cc=content.cc,
                    in_reply_to=content.in_reply_to,
                    references=content.references,
                    attachments=content.attachments,
                )
                raw_mime = str(row.get("text") or "")
                messages.append(IncomingMail(
                    card, _matching_mail(content), raw_mime, html_text=content.html_text,
                    guid=str(row.get("guid") or "").strip(),
                ))
        return sorted(messages, key=lambda arrival: arrival.message.uid)

    def find_thread_messages(self, message_ids: tuple[str, ...]) -> dict[str, ThreadMail]:
        if not message_ids:
            return {}

        with _translate_mailbox_read_errors():
            scope = self.mailbox_query(self.mailbox)
            if scope is None:
                return {}
            # HEADER ищет по подстроке. Скобки Message-ID сужают запрос, затем сверяем заголовки целиком.
            conditions = ["HEADER", "Message-ID", message_ids[0]]
            for message_id in message_ids[1:]:
                conditions.extend(("OR", "HEADER", "Message-ID", message_id))
            query = [*scope, "(", *conditions, ")"] if len(message_ids) > 1 else [*scope, *conditions]
            rows = self.command("fetch", field=["uid", "hdr.message-id"], query=query)
            requested = set(message_ids)
            uids: dict[str, int] = {}
            for row in sorted(rows, key=lambda item: int(item["uid"])):
                message_id = f'<{normalize_message_id(row.get("hdr.message-id") or "")}>'
                if message_id in requested:
                    uids.setdefault(message_id, int(row["uid"]))
            result = {}
            for row in self.fetch_by_uids(scope, list(uids.values())):
                content = fetch_mail_content(row)
                if uids.get(content.message_id) == int(row["uid"]):
                    result[content.message_id] = ThreadMail(content.message_id, _matching_mail(content))
            return result

    def save_message(self, mailbox: str, message: EmailMessage) -> None:
        try:
            self.command("save", mailbox=mailbox, file=message.as_bytes().decode("ascii"))
        except (DoveadmError, OSError, http.client.HTTPException, ValueError) as error:
            raise MailboxWriteError("Не удалось подтвердить сохранение письма в Dovecot.") from error
