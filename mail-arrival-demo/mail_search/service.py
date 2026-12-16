from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from heapq import nsmallest

from mail_arrival import MailFolder

from .models import SearchItem, SearchRequest, SearchResponse


class SearchUnavailable(Exception):
    pass


@dataclass(frozen=True)
class SearchHit:
    folder: MailFolder
    uidvalidity: int
    uid: int
    received_at: int | None

    def order(self) -> tuple[bool, int, str, str, int, int]:
        return (
            self.received_at is None, -(self.received_at or 0),
            self.folder.user, self.folder.mailbox, self.uidvalidity, -self.uid,
        )


class SearchRepository(ABC):
    @abstractmethod
    def find_matches(self, filters: SearchRequest) -> Iterable[SearchHit]:
        """Возвращает только метаданные, достаточные для общей сортировки."""

    @abstractmethod
    def fetch_items(self, hits: Sequence[SearchHit]) -> list[SearchItem]:
        """Загружает доступные письма в порядке выбранной страницы."""


class SearchService:
    def __init__(self, repository: SearchRepository) -> None:
        self._repository = repository

    def search(self, filters: SearchRequest) -> SearchResponse:
        page, per_page = filters.page, filters.per_page
        total = 0

        def counted() -> Iterable[SearchHit]:
            nonlocal total
            for hit in self._repository.find_matches(filters):
                total += 1
                yield hit

        end = page * per_page
        hits = nsmallest(end, counted(), key=SearchHit.order)[end - per_page:]
        items = self._repository.fetch_items(hits) if hits else []
        return SearchResponse(
            items=items, total=total, page=page, per_page=per_page, pages=(total + per_page - 1) // per_page,
        )
