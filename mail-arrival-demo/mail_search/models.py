from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, Field

from .flags import SearchFlag


def _reject_boolean(value: object) -> object:
    if isinstance(value, bool):
        raise ValueError("Ожидается целое число.")
    return value


_integer_input = BeforeValidator(_reject_boolean)


class SearchRequest(BaseModel):
    uid: Annotated[int, Field(ge=1, le=2**32 - 1), _integer_input] | None = None
    message_id: str | None = None
    keywords: str | None = Field(
        default=None,
        description="Каждое значимое слово ищется в теме или теле одного письма. Служебные слова пропускаются.",
    )
    sender: str | None = Field(default=None, description="Адрес, домен или имя отправителя из заголовка From.")
    recipient: str | None = Field(default=None, description="Адрес, домен или имя получателя из заголовка To.")
    flags: list[SearchFlag] | None = Field(
        default=None,
        description=r"Все перечисленные флаги письма, например \Seen и $Label1.",
        examples=[[r"\Seen"]],
    )
    user: str | None = Field(default=None, min_length=1, description="Владелец. По умолчанию все доступные пользователи.")
    mailbox: str | None = Field(
        default=None, min_length=1, description="Полное имя папки. По умолчанию все доступные папки.",
    )
    uidvalidity: Annotated[int, Field(ge=1, le=2**32 - 1), _integer_input] | None = None
    page: Annotated[int, Field(ge=1), _integer_input] = 1
    per_page: Annotated[int, Field(ge=1, le=100), _integer_input] = 20


class SearchItem(BaseModel):
    user: str
    uidvalidity: int
    uid: int
    message_id: str
    mailbox: str
    subject: str
    sender: str
    recipient: str
    received_at: datetime | None = Field(description="Дата и время получения письма со смещением UTC из SEARCH_UTC_OFFSET.")
    flags: list[str]
    preview: str
    body: str
    html_text: str = Field(description="Текст HTML-части письма без разметки. Пустая строка, если текста нет.")
    in_reply_to: str | None # Первый ID из In-Reply-To, обычно ID письма, на которое ответили.
    references: list[str] # ID из заголовка References этого письма в исходном порядке, без повторов.
    cc: str = "" # Имена и адреса получателей копии из заголовка Cc.
    attachments: list[str] = Field(default_factory=list)


class SearchResponse(BaseModel):
    items: list[SearchItem]
    total: int
    page: int
    per_page: int
    pages: int
