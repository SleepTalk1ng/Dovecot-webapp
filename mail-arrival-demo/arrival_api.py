import asyncio
import json
from collections.abc import AsyncIterator, Callable, Coroutine
from dataclasses import asdict
from http import HTTPStatus
from pathlib import Path
from typing import Annotated, Any, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field

from mail_arrival import (
    CatalogUnavailable,
    DemoDeliveryForbidden,
    InboxService,
    InvalidMailDraft,
    MailDraft,
    MailboxNotReady,
    MailboxWriteError,
    Message,
    MessageNotFound,
    MessageStateChanged,
    UnknownProject,
)
from projects import Project, ProjectInputError, ProjectService


router = APIRouter()
CatalogResult = TypeVar("CatalogResult")
MailUid = Annotated[int, PathParam(ge=1, le=2**32 - 1)]

_ERROR_STATUS: dict[type[Exception], HTTPStatus] = {
    MessageNotFound: HTTPStatus.NOT_FOUND,
    MessageStateChanged: HTTPStatus.CONFLICT,
    UnknownProject: HTTPStatus.UNPROCESSABLE_ENTITY,
    CatalogUnavailable: HTTPStatus.SERVICE_UNAVAILABLE,
    DemoDeliveryForbidden: HTTPStatus.FORBIDDEN,
    MailboxNotReady: HTTPStatus.CONFLICT,
    InvalidMailDraft: HTTPStatus.UNPROCESSABLE_ENTITY,
    MailboxWriteError: HTTPStatus.BAD_GATEWAY,
}


async def arrival_error_response(_request: Request, error: Exception) -> JSONResponse:
    return JSONResponse(status_code=_ERROR_STATUS[type(error)], content={"detail": str(error)})


class Draft(BaseModel):
    sender: str = Field(min_length=1, max_length=320)
    sender_name: str = Field(default="", max_length=120)
    recipient: str = Field(min_length=1, max_length=320)
    subject: str = Field(min_length=1, max_length=240)
    body: str = Field(min_length=1, max_length=30000)
    in_reply_to: str = Field(default="", max_length=320)


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_code: str | None = Field(default=None, min_length=1, max_length=128)


class NewProject(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    contract: str = Field(default="", max_length=128)
    client_id: str | None = Field(default=None, min_length=1, max_length=128)
    client_name: str = Field(default="", max_length=200)


class ClientResponse(BaseModel):
    id: str
    name: str


class DemoMessageResponse(BaseModel):
    message_id: str


class ErrorResponse(BaseModel):
    detail: str


class ValidationIssue(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class RequestValidationResponse(BaseModel):
    detail: list[ValidationIssue]


_CATALOG_ERRORS = {
    HTTPStatus.SERVICE_UNAVAILABLE: {"model": ErrorResponse, "description": "Справочник проектов недоступен"},
}
_MESSAGE_ERRORS = {
    HTTPStatus.NOT_FOUND: {"model": ErrorResponse, "description": "Письмо отсутствует в текущем сеансе"},
    HTTPStatus.CONFLICT: {"model": ErrorResponse, "description": "Статус письма уже изменился"},
}


class JsonRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        route_handler = super().get_route_handler()

        async def handle_json(request: Request) -> Response:
            media_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if media_type != "application/json":
                raise HTTPException(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Данные должны быть в формате JSON.")
            return await route_handler(request)

        return handle_json


json_router = APIRouter(
    route_class=JsonRoute,
    responses={
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE: {"model": ErrorResponse, "description": "Требуется application/json"},
        HTTPStatus.UNPROCESSABLE_ENTITY: {
            "model": ErrorResponse | RequestValidationResponse,
            "description": "Ошибка входных данных или отклонённая операция",
        },
    },
)


async def get_inbox(request: Request) -> InboxService:
    return request.app.state.inbox


async def get_project_service(request: Request) -> ProjectService:
    return request.app.state.project_service


InboxDep = Annotated[InboxService, Depends(get_inbox)]
ProjectServiceDep = Annotated[ProjectService, Depends(get_project_service)]


@router.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(Path(__file__).with_name("static") / "index.html", headers={"Cache-Control": "no-store"})


async def event_stream(inbox: InboxService, timeout: float = 15) -> AsyncIterator[str]:
    revision = -1
    while True:
        try:
            revision, snapshot = await inbox.wait_for_snapshot(revision, timeout)
        except TimeoutError:
            yield ": keep-alive\n\n"
            continue
        yield f"data: {json.dumps(asdict(snapshot), ensure_ascii=False)}\n\n"


class EventStreamResponse(StreamingResponse):
    media_type = "text/event-stream"


@router.get("/api/events", response_class=EventStreamResponse)
async def events(inbox: InboxDep) -> EventStreamResponse:
    return EventStreamResponse(
        event_stream(inbox),
        headers={"Cache-Control": "no-cache, no-store", "X-Accel-Buffering": "no"},
    )


async def read_project_catalog(operation: Callable[[], CatalogResult]) -> CatalogResult:
    try:
        return await asyncio.to_thread(operation)
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise HTTPException(HTTPStatus.SERVICE_UNAVAILABLE, "Справочник проектов не удалось прочитать.") from error


@router.get("/api/projects", responses=_CATALOG_ERRORS)
async def projects(service: ProjectServiceDep) -> list[Project]:
    return await read_project_catalog(service.list_projects)


@router.get("/api/clients", response_model=list[ClientResponse], responses=_CATALOG_ERRORS)
async def clients(service: ProjectServiceDep) -> list[dict[str, str]]:
    return await read_project_catalog(service.list_clients)


@json_router.post("/api/messages/{uidvalidity}/{uid}/review", responses={**_MESSAGE_ERRORS, **_CATALOG_ERRORS})
async def review_message(
    uidvalidity: MailUid, uid: MailUid, review: Review, inbox: InboxDep,
    user: str | None = None, mailbox: str | None = None,
) -> Message:
    return await inbox.review(uidvalidity, uid, review.project_code, user=user, mailbox=mailbox)


@json_router.post(
    "/api/messages/{uidvalidity}/{uid}/project",
    status_code=HTTPStatus.CREATED,
    responses={
        **_MESSAGE_ERRORS,
        HTTPStatus.SERVICE_UNAVAILABLE: {"model": ErrorResponse, "description": "Не удалось создать проект"},
    },
)
async def create_project(
    uidvalidity: MailUid, uid: MailUid, draft: NewProject, inbox: InboxDep,
    user: str | None = None, mailbox: str | None = None,
) -> Message:
    try:
        return await inbox.create_project(
            uidvalidity, uid, user=user, mailbox=mailbox, title=draft.title, contract=draft.contract,
            client_id=draft.client_id, client_name=draft.client_name,
        )
    except ProjectInputError as error:
        raise HTTPException(HTTPStatus.UNPROCESSABLE_ENTITY, str(error)) from error
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise HTTPException(
            HTTPStatus.SERVICE_UNAVAILABLE, "Не удалось создать проект.",
        ) from error


@json_router.post(
    "/api/demo/messages",
    status_code=HTTPStatus.CREATED,
    responses={
        HTTPStatus.FORBIDDEN: {"model": ErrorResponse, "description": "Доставка доступна только для демоящика"},
        HTTPStatus.CONFLICT: {"model": ErrorResponse, "description": "Наблюдатель ещё не подключён"},
        HTTPStatus.BAD_GATEWAY: {"model": ErrorResponse, "description": "Ошибка записи письма в Doveadm"},
    },
)
async def create_demo_message(draft: Draft, inbox: InboxDep) -> DemoMessageResponse:
    message_id = await inbox.create_demo_message(MailDraft(**draft.model_dump()))
    return DemoMessageResponse(message_id=message_id)


router.include_router(json_router)
