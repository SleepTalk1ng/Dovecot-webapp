from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from mail_arrival import MailboxReadError
from mail_match import AmbiguousMailScope, MatchRequest, MatchResponse, MatchService
from mail_search import SearchUnavailable


router = APIRouter()


class MatchErrorResponse(BaseModel):
    detail: str


async def get_match_service(request: Request) -> MatchService:
    return request.app.state.match_service


@router.post(
    "/match",
    summary="Сопоставить письмо с проектами CRM",
    description=(
        "Укажите user, mailbox, uidvalidity и uid из вебхука или найдите письмо по message_id. "
        "Если указаны оба идентификатора, они должны относиться к одному письму. "
        "Сервис не сохраняет привязку. Без совпадения возвращает matched=false."
    ),
    responses={
        HTTPStatus.BAD_REQUEST: {"model": MatchErrorResponse, "description": "Нужно уточнить user или mailbox"},
        HTTPStatus.NOT_FOUND: {"model": MatchErrorResponse, "description": "Письмо не найдено"},
        HTTPStatus.CONFLICT: {"model": MatchErrorResponse, "description": "Несколько копий или конфликт идентификаторов"},
        HTTPStatus.BAD_GATEWAY: {"model": MatchErrorResponse, "description": "Ошибка Doveadm"},
    },
)
async def match_mail(
    request: MatchRequest, service: Annotated[MatchService, Depends(get_match_service)],
) -> MatchResponse:
    try:
        return await service.match(request)
    except AmbiguousMailScope as error:
        raise HTTPException(HTTPStatus.BAD_REQUEST, str(error)) from error
    except (MailboxReadError, SearchUnavailable) as error:
        raise HTTPException(HTTPStatus.BAD_GATEWAY, "Не удалось прочитать письмо в Doveadm.") from error
