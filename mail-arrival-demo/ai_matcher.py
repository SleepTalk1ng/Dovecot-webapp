"""Разрешает неоднозначность локального сопоставления с помощью GigaChat SDK для Python."""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import TypedDict

from ai_prompts import get_prompt
from matching import MailForMatching, Match, fresh_body
from projects import Project
from settings import PROJECT_ROOT, environment_flag, environment_timeout, environment_value


logger = logging.getLogger(__name__)
MAX_CANDIDATES = 10
MAX_ATTACHMENTS = 10


class MailContext(TypedDict):
    subject: str
    sender: str
    body: str
    attachments: list[str]


class ParentContext(MailContext):
    message_id: str


def _mail_context(mail: MailForMatching, *, body_limit: int) -> MailContext:
    return {
        "subject": mail.subject[:300],
        "sender": mail.sender[:320],
        "body": " ".join(fresh_body(mail.body).split())[:body_limit],
        "attachments": [filename[:240] for filename in mail.attachments[:MAX_ATTACHMENTS]],
    }


class GigaChatMatcher:
    def __init__(self, credentials: str) -> None:
        self.credentials = credentials
        self._prompt = get_prompt(environment_value("GIGACHAT_PROMPT_VERSION"))
        self.total_timeout = environment_timeout("GIGACHAT_TOTAL_TIMEOUT", 25)
        self.client = None

    @classmethod
    def from_environment(cls) -> "GigaChatMatcher | None":
        credentials = environment_value("GIGACHAT_CREDENTIALS").strip()
        return cls(credentials) if credentials else None

    async def aclose(self):
        if self.client is not None:
            await self.client.aclose()

    async def resolve(
        self, mail: MailForMatching, received_at: int | None,
        candidates: tuple[Project, ...], contexts: dict[str, str],
        *, client_names: dict[str, str] | None = None,
    ) -> Match:
        if len(candidates) > MAX_CANDIDATES:
            return Match("ai_too_many_candidates", "Слишком много проектов для разбора GigaChat.", candidates=candidates)

        current = _mail_context(mail, body_limit=4000)
        history: list[ParentContext] = [
            {"message_id": parent.message_id, **_mail_context(parent.mail, body_limit=600)}
            for parent in mail.history
        ]
        context = {
            "Текущее письмо": {
                **current,
                "received_date": datetime.fromtimestamp(received_at, timezone.utc).date().isoformat()
                if received_at is not None else None,
            },
            "Контекст предыдущей переписки по цепочке": history,
            "projects": [
                {
                    "number": number, "title": project.title,
                    "contract": project.contract, "context": contexts.get(project.code, "")[:600],
                    **({"client_name": client_names.get(project.code)} if client_names else {}),
                }
                for number, project in enumerate(candidates, start=1)
            ],
        }
        payload = {
            "messages": [
                {"role": "system", "content": self._prompt},
                {"role": "user", "content": json.dumps(context, ensure_ascii=False)},
            ],
            "temperature": 0.1,
            "max_tokens": 250,
        }
        try:
            if self.client is None:
                from gigachat import GigaChat

                ca_bundle = environment_value("GIGACHAT_CA_BUNDLE_FILE", "russian_trusted_root_ca_pem.crt")
                self.client = GigaChat(
                    credentials=self.credentials,
                    base_url=environment_value("GIGACHAT_BASE_URL") or None,
                    auth_url=environment_value("GIGACHAT_AUTH_URL") or None,
                    scope=environment_value("GIGACHAT_SCOPE", "GIGACHAT_API_PERS"),
                    model=environment_value("GIGACHAT_MODEL", "GigaChat-2"),
                    verify_ssl_certs=environment_flag("GIGACHAT_VERIFY_SSL_CERTS", default=True),
                    ca_bundle_file=str(PROJECT_ROOT / ca_bundle) if ca_bundle else None,
                    timeout=environment_timeout("GIGACHAT_TIMEOUT", 20),
                    max_retries=int(environment_value("GIGACHAT_MAX_RETRIES", "0")),
                )
            response = await asyncio.wait_for(self.client.achat(payload), timeout=self.total_timeout)
        except Exception as error:
            # Исключения SDK могут содержать тела ответов провайдера. Записываем в журнал только тип исключения.
            logger.warning("GigaChat request failed (%s)", type(error).__name__)
            return Match("ai_api_error", "Ошибка API GigaChat.", candidates=candidates)

        try:
            return read_match(
                response.choices[0].message.content, current["subject"], current["body"],
                candidates, attachments=tuple(current["attachments"]), history=history,
            )
        except (AttributeError, IndexError, TypeError, ValueError):
            return Match("ai_invalid_response", "GigaChat вернул некорректный ответ.", candidates=candidates)


def read_match(
    content: str, subject: str, body: str, candidates: tuple[Project, ...], *,
    attachments: tuple[str, ...] = (), history: list[ParentContext] | None = None,
) -> Match:
    content = content.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", content, flags=re.IGNORECASE | re.DOTALL)
    result = json.loads(fenced[1] if fenced else content)
    if not isinstance(result, dict) or not {"selected_number", "reason", "evidence"} <= result.keys():
        raise ValueError("Incomplete match response")

    number = result["selected_number"]
    reason = result["reason"]
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("Missing match reason")
    reason = " ".join(reason.split())[:250]
    if number is None:
        return Match("ai_no_match", f"Недостаточно контекста. GigaChat: {reason}", candidates=candidates)

    # Номер относится к тому же списку после фильтрации, который видела модель.
    if type(number) is not int or not 1 <= number <= len(candidates):
        raise ValueError("Invalid candidate number")
    project = candidates[number - 1]

    evidence = result["evidence"]
    quote = " ".join(evidence.split()) if isinstance(evidence, str) else ""
    source = ""
    if quote and len(quote) <= 240:
        if any(quote in " ".join(value.split()) for value in (subject, body, *attachments)):
            source = "текущего письма"
        else:
            for parent in reversed(history or []):
                fields = (parent["subject"], parent["body"], *parent["attachments"])
                if any(quote in " ".join(value.split()) for value in fields):
                    source = f'письма {parent["message_id"]} в цепочке'
                    break
    if not source:
        return Match("ai_no_match", "Недостаточно контекста. GigaChat не подтвердил выбор цитатой из письма.", candidates=candidates)

    confidence = result.get("confidence")
    if confidence is not None and (type(confidence) not in (int, float) or not 0 <= confidence <= 1):
        raise ValueError("Invalid confidence")
    return Match(
        "gigachat", f"GigaChat: {reason} Цитата из {source}: «{quote}»", project=project,
        model_confidence=confidence,
    )
