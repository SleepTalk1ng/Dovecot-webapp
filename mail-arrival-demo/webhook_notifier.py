import asyncio
import json
import logging
import os
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

import httpx

from mail_arrival import ArrivalNotifier, InboxCursor, IncomingMail
from mail_content import received_datetime
from settings import SEARCH_TIMEZONE, WebhookSettings


logger = logging.getLogger(__name__)
REDELIVERY_DELAY = 30


def load_cursor(path: Path) -> InboxCursor | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        raise ValueError("CRM_WEBHOOK_STATE_FILE: не удалось прочитать JSON.") from None

    if not (
        isinstance(data, dict)
        and type(data.get("uidvalidity")) is int and 1 <= data["uidvalidity"] < 2**32
        and type(data.get("last_sent_uid")) is int and 0 <= data["last_sent_uid"] < 2**32
    ):
        raise ValueError("CRM_WEBHOOK_STATE_FILE: некорректный курсор почтового ящика.")
    return InboxCursor(data["uidvalidity"], data["last_sent_uid"])


def save_cursor(path: Path, cursor: InboxCursor) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, prefix=".webhook-", suffix=".tmp", delete=False,
        ) as output:
            temporary_path = Path(output.name)
            json.dump({"uidvalidity": cursor.uidvalidity, "last_sent_uid": cursor.last_uid}, output)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary_path, path)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def message_payload(mailbox: str, arrival: IncomingMail) -> dict[str, object]:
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
        "event": "message.received",
        "mailbox": mailbox,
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


@dataclass(frozen=True)
class _Batch:
    cursor: InboxCursor
    events: tuple[dict[str, object], ...]


class WebhookNotifier(ArrivalNotifier):
    def __init__(self, client: httpx.AsyncClient, settings: WebhookSettings, mailbox: str) -> None:
        self._client = client
        self._settings = settings
        self._mailbox = mailbox
        self._headers = {b"X-Webhook-Secret": settings.secret.encode()} if settings.secret else {}
        self._queue: asyncio.Queue[_Batch] = asyncio.Queue(maxsize=4)

    async def enqueue(self, cursor: InboxCursor, arrivals: Sequence[IncomingMail]) -> None:
        events = tuple(message_payload(self._mailbox, arrival) for arrival in arrivals)
        await self._queue.put(_Batch(cursor, events))
        if not events:
            # Записываем исходную позицию до того, как наблюдатель объявит о готовности.
            await self._queue.join()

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

    async def _commit(self, cursor: InboxCursor) -> None:
        if self._settings.state_file is None:
            return
        # Повторяем только запись, если CRM уже обработала партию.
        while True:
            try:
                await asyncio.to_thread(save_cursor, self._settings.state_file, cursor)
                return
            except OSError as error:
                logger.error("Не удалось сохранить курсор CRM (%s). Повтор через 3 с.", type(error).__name__)
                await asyncio.sleep(3)

    async def run(self) -> None:
        while True:
            batch = await self._queue.get()
            for event in batch.events:
                while await self.send(event) is DeliveryResult.DEFERRED:
                    await asyncio.sleep(REDELIVERY_DELAY)
            await self._commit(batch.cursor)
            self._queue.task_done()
