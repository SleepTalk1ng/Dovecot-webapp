from math import ceil
from typing import Protocol

from .models import SearchItem, SearchRequest, SearchResponse


class SearchUnavailable(Exception):
    pass


class SearchMatches(Protocol):
    @property
    def uids(self) -> set[int]: ...

    def fetch_items(self, uids: list[int]) -> list[SearchItem]:
        """Получает доступные письма в порядке переданных UID."""
        ...


class SearchRepository(Protocol):
    def find_matches(self, filters: SearchRequest) -> SearchMatches | None:
        """Находит UID подходящих писем в указанном ящике. Если ящик не найден, возвращает None."""
        ...


class SearchService:
    def __init__(self, repository: SearchRepository) -> None:
        self._repository = repository

    def search(self, filters: SearchRequest) -> SearchResponse:
        matches = self._repository.find_matches(filters)
        page, per_page = filters.page, filters.per_page
        uids = sorted(matches.uids, reverse=True) if matches is not None else []
        page_uids = uids[(page - 1) * per_page : page * per_page]
        items = matches.fetch_items(page_uids) if matches is not None and page_uids else []
        total = len(uids)
        return SearchResponse(items=items, total=total, page=page, per_page=per_page, pages=ceil(total / per_page))
