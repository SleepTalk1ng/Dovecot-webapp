import asyncio

from .errors import MailboxReadError
from .models import InboxCursor, IncomingMail
from .ports import MailboxReader
from .service import InboxService


async def watch_inbox(reader: MailboxReader, inbox: InboxService, cursor: InboxCursor | None = None) -> None:
    while True:
        delay = 1
        try:
            current_uidvalidity, next_uid = await asyncio.to_thread(reader.status)
            if next_uid < 1 or current_uidvalidity < 1:
                raise MailboxReadError("Dovecot вернул некорректное состояние почтового ящика.")
            arrivals: list[IncomingMail] = []
            if cursor is None or current_uidvalidity != cursor.uidvalidity:
                # При первом запуске или смене UIDVALIDITY пропускаем уже имеющиеся письма.
                batch_end = InboxCursor(current_uidvalidity, next_uid - 1)
            elif cursor.last_uid + 1 < next_uid:
                batch_end = InboxCursor(current_uidvalidity, min(next_uid - 1, cursor.last_uid + 100))
                arrivals = await asyncio.to_thread(
                    reader.fetch, current_uidvalidity, cursor.last_uid + 1, batch_end.last_uid,
                )
                confirmed_uidvalidity, _ = await asyncio.to_thread(reader.status)
                if confirmed_uidvalidity != current_uidvalidity:
                    continue
            else:
                batch_end = None

            if batch_end is not None:
                await inbox.process_batch(batch_end, arrivals)
                cursor = batch_end
            if not arrivals:
                await inbox.publish("watching")
        except MailboxReadError as error:
            await inbox.publish("offline", error=str(error))
            delay = 3
        await asyncio.sleep(delay)
