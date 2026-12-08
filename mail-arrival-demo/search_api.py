from http import HTTPStatus

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from mail_search import SearchRequest, SearchResponse, SearchService, SearchUnavailable


router = APIRouter()


class SearchErrorResponse(BaseModel):
    detail: str


@router.post(
    "/messages/search",
    responses={HTTPStatus.BAD_GATEWAY: {"model": SearchErrorResponse, "description": "Ошибка Doveadm"}},
)
def search_messages(filters: SearchRequest, request: Request) -> SearchResponse:
    service: SearchService = request.app.state.search_service
    try:
        return service.search(filters)
    except SearchUnavailable as error:
        raise HTTPException(HTTPStatus.BAD_GATEWAY, "Не удалось выполнить поиск в Doveadm.") from error

