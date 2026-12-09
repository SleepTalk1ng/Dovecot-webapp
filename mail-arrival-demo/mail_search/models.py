from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field

from settings import DEFAULT_MAILBOX

from .flags import SearchFlag


def _reject_boolean(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Ожидается целое число.")
    return value


_integer_input = BeforeValidator(_reject_boolean)


class SearchRequest(BaseModel):
    uid: Annotated[int, Field(ge=1, le=2**32 - 1), _integer_input] | None = None
    message_id: str | None = None
    keywords: str | None = None
    sender: str | None = Field(default=None, description="Адрес, домен или имя отправителя из заголовка From.")
    recipient: str | None = Field(default=None, description="Адрес, домен или имя получателя из заголовка To.")
    flags: list[SearchFlag] | None = Field(
        default=None,
        description=r"Все перечисленные флаги письма, например \Seen и $Label1.",
        examples=[[r"\Seen"]],
    )
    mailbox: str = Field(default=DEFAULT_MAILBOX, min_length=1)
    page: Annotated[int, Field(ge=1), _integer_input] = 1
    per_page: Annotated[int, Field(ge=1, le=100), _integer_input] = 20


class SearchItem(BaseModel):
    uid: int
    message_id: str
    mailbox: str
    subject: str
    sender: str
    recipient: str
    received_at: int | None
    flags: list[str]
    preview: str
    body: str
    in_reply_to: str | None
    references: list[str]


class SearchResponse(BaseModel):
    items: list[SearchItem]
    total: int
    page: int
    per_page: int
    pages: int
