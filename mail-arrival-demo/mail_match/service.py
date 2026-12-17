import asyncio
import logging

from mail_arrival import IncomingMail, MailboxReadError, MatchResolver, Message
from mail_content import received_datetime
from matching import Match, MatchSource
from settings import SEARCH_TIMEZONE

from .candidates import match_candidates
from .lookup import MailLookup
from .models import MatchRequest, MatchResponse, ResolvedMailSummary


logger = logging.getLogger(__name__)


def _summary(message: Message) -> ResolvedMailSummary:
    received_at = None
    if message.received_at is not None:
        try:
            received_at = received_datetime(message.received_at, SEARCH_TIMEZONE)
        except OverflowError as error:
            raise MailboxReadError("Дата получения письма вне допустимого диапазона.") from error
    return ResolvedMailSummary(
        user=message.user, mailbox=message.mailbox, uidvalidity=message.uidvalidity, uid=message.uid,
        message_id=message.message_id, subject=message.subject, sender=message.sender,
        recipient=message.recipient, received_at=received_at,
    )


class MatchService:
    def __init__(self, lookup: MailLookup, resolver: MatchResolver | None = None) -> None:
        self._lookup = lookup
        self._resolver = resolver

    def _match_locally(self, request: MatchRequest) -> tuple[IncomingMail, Match]:
        arrival = self._lookup.read(request.mail)
        return arrival, match_candidates(arrival, request.candidates)

    async def match(self, request: MatchRequest) -> MatchResponse:
        arrival, result = await asyncio.to_thread(self._match_locally, request)
        summary = _summary(arrival.message)
        # Противоречия номеров, клиентов и привязок требуют проверки человеком.
        if request.use_ai and self._resolver is not None and result.rule in {"unknown_client", "ambiguous_project"}:
            contexts = {item.project_id: item.context for item in request.candidates}
            names = {item.project_id: item.client_name for item in request.candidates if item.client_name}
            try:
                result = await self._resolver.resolve(
                    arrival.matching, arrival.message.received_at, result.candidates, contexts, client_names=names,
                )
            except Exception as error:
                logger.warning("Ошибка при сопоставлении в GigaChat (%s)", type(error).__name__)
                result = Match("ai_api_error", "Не удалось получить ответ GigaChat.")

        project = result.project
        return MatchResponse(
            matched=project is not None,
            project_id=project.code if project else None,
            confidence=result.confidence or 0.0,
            method="none" if not project else "ai" if result.matched_by == MatchSource.LLM else "rule",
            rule=result.rule,
            reason=result.reason,
            mail=summary,
        )
