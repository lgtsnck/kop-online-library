from typing import Protocol

from ...common.identifiers import BookId
from ...common.result import Result
from ...common.security import ActorContext

from .models import Book, BookData, BookFilters


CONTRACT_VERSION = "1.0.0"


class CatalogReader(Protocol):

    def get_book(
        self,
        book_id: BookId,
    ) -> Book | None:
        ...

    def search_books(
        self,
        query: str,
        filters: BookFilters,
    ) -> list[Book]:
        ...


class CatalogManager(Protocol):

    def add_book(
        self,
        actor: ActorContext,
        book_data: BookData,
    ) -> Result[Book]:
        ...

    def update_book(
        self,
        actor: ActorContext,
        book_id: BookId,
        book_data: BookData,
    ) -> Result[Book]:
        ...