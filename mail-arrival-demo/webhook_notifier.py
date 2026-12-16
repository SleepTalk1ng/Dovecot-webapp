import asyncio
import hashlib
import logging
from collections.abc import Sequence
from enum import Enum, auto

import httpx

from mail_arrival import ArrivalNotifier, InboxCursor, IncomingMail, MailFolder
from mail_content import received_datetime
from settings import SEARCH_TIMEZONE, MailSettings, WebhookSettings
from webhook_store import WebhookStore


logger = logging.getLogger(__name__)
REDELIVERY_DELAY = 30


def message_digest(folder: MailFolder, arrival: IncomingMail) -> str:
    message = arrival.message
    if arrival.guid:
        identity = f"guid:{arrival.guid}"
    elif message.message_id:
        identity = f"id:{message.message_id}"
    else:
        # Без устойчивого идентификатора не объединяем разные письма по теме или тексту.
        identity = f"uid:{folder.mailbox}:{message.uidvalidity}:{message.uid}"
    return hashlib.sha256(identity.encode()).hexdigest()


def message_payload(folder: MailFolder, arrival: IncomingMail, *, sent: bool) -> dict[str, object]:
    message = arrival.message
    received_at = None
    if message.received_at is not None:
        try:
            received_at = received_datetime(message.received_at, SEARCH_TIMEZONE).isoformat()
        except OverflowError:
            logger.warning(
                "Дата получения вне допустимого диапазона uidvalidity=%s uid=%s.", message.uidvalidity, message.uid,
            )
    return {
        "event": "message.sent" if sent else "message.received",
        "user": folder.user,
        "mailbox": folder.mailbox,
        "uidvalidity": message.uidvalidity,
        "uid": message.uid,
        "message_id": message.message_id,
        "received_at": received_at,
        "sender": message.sender,
        "recipient": message.recipient,
        "cc": message.cc,
        "subject": message.subject,
        "in_reply_to": message.in_reply_to,
        "references": message.references,
        "attachments": message.attachments,
        "preview": message.preview,
        "body": arrival.matching.body,
        "html_text": arrival.html_text,
    }


class DeliveryResult(Enum):
    DELIVERED = auto()
    REJECTED = auto()
    DEFERRED = auto()


class WebhookNotifier(ArrivalNotifier):
    def __init__(
        self, client: httpx.AsyncClient, settings: WebhookSettings, rules: MailSettings, store: WebhookStore,
    ) -> None:
        self._client = client
        self._settings = settings
        self._rules = rules
        self._store = store
        self._headers = {b"X-Webhook-Secret": settings.secret.encode()} if settings.secret else {}

    async def send(self, event: dict[str, object]) -> DeliveryResult:
        for attempt in range(self._settings.max_retries + 1):
            try:
                async with (
                    asyncio.timeout(self._settings.timeout),
                    self._client.stream(
                        "POST", self._settings.url, json=event, headers=self._headers, follow_redirects=False,
                    ) as response,
                ):
                    if response.is_success:
                        return DeliveryResult.DELIVERED
                    status = response.status_code
            except (httpx.RequestError, TimeoutError) as error:
                reason = type(error).__name__
            else:
                reason = f"HTTP {status}"
                if status != 429 and not 500 <= status < 600:
                    logger.error(
                        "CRM отклонила вебхук uidvalidity=%s uid=%s (%s). Повтора не будет.",
                        event["uidvalidity"], event["uid"], reason,
                    )
                    return DeliveryResult.REJECTED
            if attempt < self._settings.max_retries:
                await asyncio.sleep(2**attempt)

        logger.error(
            "CRM недоступна uidvalidity=%s uid=%s (%s). Доставка отложена на %s с.",
            event["uidvalidity"], event["uid"], reason, REDELIVERY_DELAY,
        )
        return DeliveryResult.DEFERRED

    async def deliver(self, folder: MailFolder, cursor: InboxCursor, arrivals: Sequence[IncomingMail]) -> None:
        sent = folder.mailbox.casefold() in self._rules.sent_mailboxes
        for index, arrival in enumerate(arrivals):
            digest = message_digest(folder, arrival)
            async with self._store.delivery_lock(folder.user, digest):
                if self._store.delivered(folder.user, digest):
                    continue
                payload = message_payload(folder, arrival, sent=sent)
                while (result := await self.send(payload)) is DeliveryResult.DEFERRED:
                    await asyncio.sleep(REDELIVERY_DELAY)
                if result is DeliveryResult.DELIVERED:
                    last = index == len(arrivals) - 1
                    await self._store.commit(folder, cursor if last else None, digest)
                    if last:
                        return
        # Пустой диапазон UID, дубликат или окончательный отказ в конце партии.
        await self._store.commit(folder, cursor)
