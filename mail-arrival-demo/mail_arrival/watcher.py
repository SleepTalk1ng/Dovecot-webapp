import asyncio

from .errors import MailboxReadError
from .models import IncomingMail
from .ports import MailboxReader
from .service import InboxService


async def watch_inbox(reader: MailboxReader, inbox: InboxService) -> None:
    known_uidvalidity, last_seen_uid = None, 0
    while True:
        delay = 1
        try:
            current_uidvalidity, next_uid = await asyncio.to_thread(reader.status)
            if next_uid < 1 or current_uidvalidity < 1:
                raise MailboxReadError("Dovecot вернул некорректное состояние почтового ящика.")
            arrivals: list[IncomingMail] = []
            if current_uidvalidity != known_uidvalidity:
                # При смене UIDVALIDITY пропускаем все письма, которые уже есть в ящике.
                known_uidvalidity, last_seen_uid = current_uidvalidity, next_uid - 1
            elif last_seen_uid + 1 < next_uid:
                last_batch_uid = min(next_uid - 1, last_seen_uid + 100)
                arrivals = await asyncio.to_thread(reader.fetch, current_uidvalidity, last_seen_uid + 1, last_batch_uid)
                confirmed_uidvalidity, _ = await asyncio.to_thread(reader.status)
                if confirmed_uidvalidity != current_uidvalidity:
                    continue
                last_seen_uid = last_batch_uid
            await inbox.publish("watching", messages=[arrival.message for arrival in arrivals])
            if arrivals:
                await inbox.match_arrivals(arrivals)
        except MailboxReadError as error:
            await inbox.publish("offline", error=str(error))
            delay = 3
        await asyncio.sleep(delay)
