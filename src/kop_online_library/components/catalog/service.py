"""Общая реализация контрактов CatalogReader и CatalogManager."""

from typing import Protocol
from uuid import UUID, uuid4

from ...common.errors import ErrorCode
from ...common.identifiers import BookId
from ...common.result import Result
from ...common.security import ActorContext, Role
from .models import Book, BookData, BookFilters


class CatalogStorageError(RuntimeError):
    """Техническая ошибка хранения, не связанная с отсутствием книги."""


class CatalogStorage(Protocol):
    """Внутренний интерфейс хранилища. Конкретное хранилище передаётся в CatalogService."""

    def get(self, book_id: BookId) -> Book | None: ...

    def list_all(self) -> list[Book]: ...

    def insert(self, book: Book) -> None: ...

    def replace(self, book: Book) -> bool: ...


def _non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _optional_text(value: object) -> bool:
    return value is None or _non_blank(value)


def _optional_year(value: object) -> bool:
    return value is None or (type(value) is int and value > 0)


def _valid_book_data(data: BookData) -> bool:
    return (
        isinstance(data, BookData)
        and _non_blank(data.title)
        and _non_blank(data.author)
        and _optional_text(data.isbn)
        and _optional_text(data.publisher)
        and _optional_year(data.publication_year)
        and _optional_text(data.genre)
        and isinstance(data.description, str)
    )


def _valid_filters(filters: BookFilters) -> bool:
    return (
        isinstance(filters, BookFilters)
        and _optional_text(filters.author)
        and _optional_text(filters.publisher)
        and _optional_year(filters.publication_year)
        and _optional_text(filters.genre)
    )


def _normalized(value: str | None) -> str:
    return (value or "").strip().casefold()


def _matches(book: Book, query: str, filters: BookFilters) -> bool:
    data = book.data

    if query and not any(
        query in _normalized(value)
        for value in (data.title, data.author, data.isbn)
    ):
        return False

    for expected, actual in (
        (filters.author, data.author),
        (filters.publisher, data.publisher),
        (filters.genre, data.genre),
    ):
        if expected is not None and _normalized(expected) != _normalized(actual):
            return False

    return (
        filters.publication_year is None
        or filters.publication_year == data.publication_year
    )


def _check_manager(actor: ActorContext) -> Result[Book] | None:
    if (
        not isinstance(actor, ActorContext)
        or not isinstance(actor.user_id, UUID)
        or not isinstance(actor.role, Role)
    ):
        return Result[Book].failure(
            ErrorCode.UNAUTHORIZED, "A trusted actor context is required"
        )

    if actor.role is not Role.LIBRARIAN:
        return Result[Book].failure(
            ErrorCode.ACCESS_DENIED, "Only librarians can modify the catalog"
        )

    return None


class CatalogService:
    """Предметные правила, общие для всех реализаций хранилища каталога."""

    def __init__(self, storage: CatalogStorage) -> None:
        self._storage = storage

    def get_book(self, book_id: BookId) -> Book | None:
        if not isinstance(book_id, UUID):
            raise ValueError(f"{ErrorCode.INVALID_BOOK_ID}: expected UUID")
        return self._storage.get(book_id)

    def search_books(self, query: str, filters: BookFilters) -> list[Book]:
        if not isinstance(query, str) or not _valid_filters(filters):
            raise ValueError(f"{ErrorCode.INVALID_FILTERS}: invalid query or filters")

        normalized_query = _normalized(query)
        books = [
            book
            for book in self._storage.list_all()
            if _matches(book, normalized_query, filters)
        ]
        return sorted(
            books,
            key=lambda book: (
                _normalized(book.data.title),
                _normalized(book.data.author),
                book.book_id.hex,
            ),
        )

    def add_book(
        self, actor: ActorContext, book_data: BookData
    ) -> Result[Book]:
        denied = _check_manager(actor)
        if denied is not None:
            return denied

        if not _valid_book_data(book_data):
            return Result[Book].failure(
                ErrorCode.INVALID_BOOK_DATA, "Invalid bibliographic metadata"
            )

        book = Book(book_id=BookId(uuid4()), data=book_data)
        try:
            self._storage.insert(book)
        except CatalogStorageError:
            return Result[Book].failure(
                ErrorCode.STORAGE_ERROR, "Unable to save the book"
            )
        return Result[Book].success(book)

    def update_book(
        self, actor: ActorContext, book_id: BookId, book_data: BookData
    ) -> Result[Book]:
        denied = _check_manager(actor)
        if denied is not None:
            return denied

        if not isinstance(book_id, UUID):
            return Result[Book].failure(
                ErrorCode.INVALID_BOOK_ID, "Expected a UUID book identifier"
            )

        if not _valid_book_data(book_data):
            return Result[Book].failure(
                ErrorCode.INVALID_BOOK_DATA, "Invalid bibliographic metadata"
            )

        book = Book(book_id=book_id, data=book_data)
        try:
            updated = self._storage.replace(book)
        except CatalogStorageError:
            return Result[Book].failure(
                ErrorCode.STORAGE_ERROR, "Unable to update the book"
            )

        if not updated:
            return Result[Book].failure(
                ErrorCode.BOOK_NOT_FOUND, "Book not found"
            )
        return Result[Book].success(book)
