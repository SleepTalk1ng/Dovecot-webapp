import asyncio
import logging
from dataclasses import dataclass, field

from .directory import MailScope
from .errors import MailboxReadError
from .models import InboxCursor, IncomingMail, MailFolder
from .ports import ArrivalNotifier, CursorStore, MailboxReader
from .service import InboxService


logger = logging.getLogger(__name__)
PARALLEL_READS = 8
MAX_PENDING_BATCHES = 64
MAX_PER_FOLDER = 4


@dataclass
class _Progress:
    cursor: InboxCursor
    reading: bool = False
    pending: int = 0
    delivery: asyncio.Lock = field(default_factory=asyncio.Lock)


async def fetch_batch(
    reader: MailboxReader, cursor: InboxCursor, next_uid: int,
) -> tuple[InboxCursor, list[IncomingMail]] | None:
    end = InboxCursor(cursor.uidvalidity, min(next_uid - 1, cursor.last_uid + 100))
    arrivals = await asyncio.to_thread(reader.fetch, cursor.uidvalidity, cursor.last_uid + 1, end.last_uid)
    confirmed, _ = await asyncio.to_thread(reader.status)
    if confirmed != cursor.uidvalidity:
        return None
    return end, arrivals


class MailWatcher:
    def __init__(
        self, scope: MailScope, inbox: InboxService, store: CursorStore | None, notifier: ArrivalNotifier | None,
    ) -> None:
        self._scope = scope
        self._inbox = inbox
        self._store = store
        self._notifier = notifier
        self._users: list[str] = []
        self._initial_scan: set[str] = set()
        self._discovered = False
        self._progress: dict[MailFolder, _Progress] = {}
        self._reads = asyncio.Semaphore(PARALLEL_READS)
        self._pending = 0

    async def discover(self) -> None:
        try:
            self._users = await asyncio.to_thread(self._scope.users)
        except MailboxReadError:
            logger.warning("Список пользователей недоступен. Повторим обнаружение.")
            if not self._discovered:
                await self._inbox.publish("offline", error="Не удалось получить список пользователей Dovecot.")
        else:
            if not self._discovered:
                self._initial_scan.update(self._users)
                self._discovered = True

    async def _process(self, folder: MailFolder, progress: _Progress, next_uid: int) -> None:
        try:
            try:
                reader = self._scope.directory.for_folder(folder)
                async with self._reads:
                    batch = await fetch_batch(reader, progress.cursor, next_uid)
                if batch is None:
                    return
                end, arrivals = batch
                await self._inbox.process_batch(folder, arrivals, reader)
                # Доска может читать дальше до подтверждения CRM. На диск пишет только доставка.
                progress.cursor = end
            finally:
                progress.reading = False

            if self._notifier is not None:
                async with progress.delivery:
                    await self._notifier.deliver(folder, end, arrivals)
        except MailboxReadError:
            logger.warning("Не удалось прочитать партию писем. Курсор папки не изменён.")
        finally:
            progress.pending -= 1
            self._pending -= 1

    async def _poll_user(self, user: str, tasks: asyncio.TaskGroup) -> bool:
        try:
            async with self._reads:
                statuses = await asyncio.to_thread(self._scope.folders, user)
        except MailboxReadError:
            logger.warning("Не удалось получить состояние папок. Повтор при следующем опросе.")
            return False

        for mailbox, (generation, next_uid) in statuses.items():
            folder = MailFolder(user, mailbox)
            progress = self._progress.get(folder)
            if progress is not None and (progress.reading or progress.pending >= MAX_PER_FOLDER):
                continue
            if progress is None and self._store is not None:
                saved = self._store.cursor(folder)
                if saved is not None:
                    progress = self._progress[folder] = _Progress(saved)
            if progress is None or generation != progress.cursor.uidvalidity:
                if progress is not None and progress.pending:
                    continue
                # Первую инвентаризацию и смену UIDVALIDITY начинаем с конца.
                # Для появившихся на ходу папок важно забрать и первое письмо.
                new_folder = progress is None and user not in self._initial_scan
                cursor = InboxCursor(generation, 0 if new_folder else next_uid - 1)
                if self._store is not None:
                    await self._store.commit(folder, cursor)
                progress = self._progress[folder] = _Progress(cursor)
            if progress.cursor.last_uid + 1 < next_uid and self._pending < MAX_PENDING_BATCHES:
                progress.reading = True
                progress.pending += 1
                self._pending += 1
                tasks.create_task(self._process(folder, progress, next_uid))
        self._initial_scan.discard(user)
        return True

    async def poll(self, tasks: asyncio.TaskGroup) -> None:
        if not self._discovered:
            return
        failures = 0
        for start in range(0, len(self._users), PARALLEL_READS):
            async with asyncio.TaskGroup() as reads:
                results = [
                    reads.create_task(self._poll_user(user, tasks))
                    for user in self._users[start:start + PARALLEL_READS]
                ]
            failures += sum(not task.result() for task in results)
        if failures and failures == len(self._users):
            await self._inbox.publish("offline", error="Папки Dovecot временно недоступны.")
        else:
            await self._inbox.publish("watching", error="Часть папок временно недоступна." if failures else "")


async def watch_inbox(
    scope: MailScope, inbox: InboxService, store: CursorStore | None = None, notifier: ArrivalNotifier | None = None,
) -> None:
    watcher = MailWatcher(scope, inbox, store, notifier)
    loop = asyncio.get_running_loop()
    next_discovery = 0.0
    async with asyncio.TaskGroup() as tasks:
        while True:
            if loop.time() >= next_discovery:
                await watcher.discover()
                next_discovery = loop.time() + scope.rules.discovery_interval
            await watcher.poll(tasks)
            await asyncio.sleep(1)
