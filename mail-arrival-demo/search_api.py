from http import HTTPStatus
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from mail_search import SearchRequest, SearchResponse, SearchService, SearchUnavailable


router = APIRouter()


class SearchErrorResponse(BaseModel):
    detail: str


async def get_search_service(request: Request) -> SearchService:
    return request.app.state.search_service


SearchServiceDep = Annotated[SearchService, Depends(get_search_service)]


@router.post(
    "/messages/search",
    summary="Поиск по всем разрешённым пользователям и папкам",
    description=(
        "Без user и mailbox поиск охватывает всю доступную почту. Фильтры можно задавать отдельно. "
        "Новые письма идут первыми. Пагинация общая. Для точного выбора письма укажите "
        "user, mailbox, uidvalidity и uid без keywords и message_id."
    ),
    responses={HTTPStatus.BAD_GATEWAY: {"model": SearchErrorResponse, "description": "Ошибка Doveadm"}},
)
def search_messages(filters: SearchRequest, service: SearchServiceDep) -> SearchResponse:
    try:
        return service.search(filters)
    except SearchUnavailable as error:
        raise HTTPException(HTTPStatus.BAD_GATEWAY, "Не удалось выполнить поиск в Doveadm.") from error

