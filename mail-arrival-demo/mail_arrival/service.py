import asyncio
from collections.abc import Sequence
from dataclasses import replace
from email.errors import MessageError

from matching import MailForMatching, Match, match_project
from projects import Project, ProjectService, ProjectSource

from .draft import MailDraft
from .errors import (
    CatalogUnavailable,
    DemoDeliveryForbidden,
    InvalidMailDraft,
    MailboxNotReady,
    MessageNotFound,
    MessageStateChanged,
    UnknownProject,
)
from .models import InboxSnapshot, IncomingMail, MailFolder, Message, MessageKey
from .ports import DemoMailDelivery, MatchResolver, ThreadRepository
from .threads import resolve_threads


class InboxService:
    def __init__(
        self, *, user: str, mailbox: str, demo_delivery: bool, project_service: ProjectService,
        delivery: DemoMailDelivery, resolver: MatchResolver | None = None,
        thread_repository: ThreadRepository | None = None,
    ) -> None:
        self._user = user
        self._mailbox = mailbox
        self._demo_delivery = demo_delivery
        self._project_service = project_service
        self._delivery = delivery
        self._resolver = resolver
        self._thread_repository = thread_repository
        self._catalog, self._thread_projects = project_service.load_for_board()
        self._ai_queue: asyncio.Queue[IncomingMail] = asyncio.Queue()
        self._messages: dict[MessageKey, Message] = {}
        self._received: dict[MessageKey, IncomingMail] = {}
        self._connection = "connecting"
        self._error = ""
        self._revision = 0
        self._changed = asyncio.Condition()

    async def publish(self, connection: str, error: str = "", messages: Sequence[Message] = ()) -> None:
        async with self._changed:
            if connection == self._connection and error == self._error and not messages:
                return
            self._connection = connection
            self._error = error
            for message in messages:
                self._messages[message.key] = message
            self._notify()

    def _notify(self) -> None:
        self._revision += 1
        self._changed.notify_all()

    def _match_locally(self, user: str, mail: MailForMatching) -> Match:
        projects_by_code = {project.code: project for project in self._catalog.projects}
        referenced_projects: dict[str, Project] = {}
        for reference in mail.references:
            project_code = self._thread_projects.get((user, reference))
            if project_code is None:
                continue
            project = projects_by_code.get(project_code)
            if project is not None:
                referenced_projects[reference] = project
        return match_project(mail, self._catalog, referenced_projects)

    def _apply_match(self, message: Message, result: Match) -> Message:
        key = message.key
        if result.project is not None and message.message_id:
            self._thread_projects[message.user, message.message_id] = result.project.code
        if result.project is not None:
            self._received.pop(key, None)
        resolved = replace(
            message, status="processed" if result.project else "failed",
            project=result.project, reason=result.reason, candidates=result.candidates,
            matched_by=result.matched_by, confidence=result.confidence,
        )
        self._messages[key] = resolved
        return resolved

    def _submit_match(self, arrival: IncomingMail) -> Message:
        message = arrival.message
        result = self._match_locally(message.user, arrival.matching)
        if self._resolver is None or result.rule != "ambiguous_project":
            return self._apply_match(message, result)

        pending = replace(message, reason="Ожидаем разбор GigaChat.")
        self._messages[message.key] = pending
        self._ai_queue.put_nowait(arrival)
        return pending

    async def process_batch(
        self, folder: MailFolder, arrivals: Sequence[IncomingMail], reader: ThreadRepository,
    ) -> None:
        if not arrivals:
            return
        scoped = [
            replace(item, message=replace(item.message, user=folder.user, mailbox=folder.mailbox))
            for item in arrivals
        ]
        await self.publish("watching", messages=[item.message for item in scoped])
        await self.match_arrivals(scoped, reader)

    async def match_arrivals(
        self, arrivals: Sequence[IncomingMail], reader: ThreadRepository | None = None,
    ) -> None:
        repository = reader if reader is not None else self._thread_repository
        resolved_arrivals = await asyncio.to_thread(resolve_threads, arrivals, repository)
        async with self._changed:
            for arrival in resolved_arrivals:
                message = arrival.message
                if not message.user or not message.mailbox:
                    message = replace(message, user=self._user, mailbox=self._mailbox)
                    arrival = replace(arrival, message=message)
                self._received[message.key] = arrival
                self._submit_match(arrival)
            self._notify()

    async def process_ai(self) -> None:
        resolver = self._resolver
        if resolver is None:
            return
        while True:
            arrival = await self._ai_queue.get()
            try:
                await self._match_with_ai(arrival, resolver)
            finally:
                self._ai_queue.task_done()

    async def _match_with_ai(self, arrival: IncomingMail, resolver: MatchResolver) -> None:
        message = arrival.message
        async with self._changed:
            initial_match = self._match_locally(message.user, arrival.matching)
            if initial_match.rule != "ambiguous_project":
                self._apply_match(message, initial_match)
                self._notify()
                return
            candidate_contexts = {
                project.code: self._catalog.project_contexts.get(project.code, "")
                for project in initial_match.candidates
            }

        result = await resolver.resolve(
            arrival.matching, message.received_at, initial_match.candidates, candidate_contexts,
        )

        async with self._changed:
            current_match = self._match_locally(message.user, arrival.matching)
            if current_match.rule != "ambiguous_project":
                result = current_match
            elif current_match.candidates != initial_match.candidates or any(
                self._catalog.project_contexts.get(code, "") != context
                for code, context in candidate_contexts.items()
            ):
                result = Match(
                    "ai_catalog_changed", "Справочник изменился во время разбора. Нужно повторить разбор.",
                    candidates=current_match.candidates,
                )
            self._apply_match(message, result)
            self._notify()

    def _failed_message(
        self, uidvalidity: int, uid: int, user: str | None, mailbox: str | None,
    ) -> Message:
        if user is not None and mailbox is not None:
            message = self._messages.get((user, mailbox, uidvalidity, uid))
        else:
            matches = [
                entry for entry in self._messages.values()
                if entry.uidvalidity == uidvalidity and entry.uid == uid
                and (user is None or entry.user == user) and (mailbox is None or entry.mailbox == mailbox)
            ]
            if len(matches) > 1:
                raise MessageStateChanged("Найдено несколько писем. Укажите user и mailbox.")
            message = matches[0] if matches else None
        if message is None:
            raise MessageNotFound("Письмо отсутствует в текущем сеансе.")
        if message.status != "failed":
            raise MessageStateChanged("Статус письма уже изменился.")
        return message

    async def review(
        self, uidvalidity: int, uid: int, project_code: str | None, *,
        user: str | None = None, mailbox: str | None = None,
    ) -> Message:
        async with self._changed:
            message = self._failed_message(uidvalidity, uid, user, mailbox)
            try:
                self._catalog = await asyncio.to_thread(self._project_service.catalog)
            except (OSError, ValueError, TypeError, KeyError) as error:
                raise CatalogUnavailable("Справочник проектов не удалось прочитать.") from error

            if project_code is None:
                resolved = self._submit_match(self._received[message.key])
                self._notify()
                return resolved

            project = next((item for item in self._catalog.projects if item.code == project_code), None)
            if project is None:
                raise UnknownProject("Проект отсутствует в справочнике.")
            resolved = self._apply_match(message, Match("manual", "Проект выбран вручную.", project=project))
            self._notify()
            return resolved

    async def create_project(
        self, uidvalidity: int, uid: int, *, title: str, contract: str, client_id: str | None, client_name: str,
        user: str | None = None, mailbox: str | None = None,
    ) -> Message:
        async with self._changed:
            message = self._failed_message(uidvalidity, uid, user, mailbox)
            arrival = self._received[message.key]
            source: ProjectSource = {
                "account": message.user, "mailbox": message.mailbox, "uidvalidity": uidvalidity, "uid": uid,
                "message_id": message.message_id, "received_at": message.received_at,
                "subject": message.subject, "sender": message.sender, "recipient": message.recipient,
                "sender_address": arrival.matching.sender, "references": message.references,
                "body": arrival.matching.body, "raw_mime": arrival.raw_mime,
                "cc": message.cc, "in_reply_to": message.in_reply_to, "attachments": message.attachments,
            }
            # Сохраняем проект и его источник вместе, а затем перемещаем карточку.
            project, self._catalog = self._project_service.create(
                title=title, contract=contract, client_id=client_id,
                client_name=client_name, source=source,
            )
            resolved = self._apply_match(message, Match("created", "Проект создан из этого письма.", project=project))
            self._notify()
            return resolved

    async def create_demo_message(self, draft: MailDraft) -> str:
        if not self._demo_delivery:
            raise DemoDeliveryForbidden("Ручное создание доступно для локального демоящика.")
        if self._connection != "watching":
            raise MailboxNotReady("Нужно дождаться подключения наблюдателя к Dovecot.")
        try:
            message = draft.to_message()
        except (MessageError, ValueError) as error:
            raise InvalidMailDraft(str(error)) from error

        await asyncio.to_thread(self._delivery.save_message, self._mailbox, message)
        return str(message["Message-ID"])

    async def wait_for_snapshot(self, after_revision: int, timeout: float) -> tuple[int, InboxSnapshot]:
        async with self._changed:
            await asyncio.wait_for(self._changed.wait_for(lambda: self._revision != after_revision), timeout)
            return self._revision, InboxSnapshot(
                user=self._user if self._demo_delivery else "",
                mailbox=self._mailbox if self._demo_delivery else "",
                connection=self._connection,
                error=self._error,
                demo_delivery=self._demo_delivery,
                messages=tuple(sorted(
                    reversed(self._messages.values()), key=lambda card: card.received_at or 0, reverse=True,
                )),
            )
