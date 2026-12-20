"""Реализация каталога с хранением данных в оперативной памяти."""

from ...common.identifiers import BookId
from .models import Book
from .service import CatalogService, CatalogStorageError


class InMemoryCatalogStorage:
    def __init__(self) -> None:
        self._books: dict[BookId, Book] = {}

    def get(self, book_id: BookId) -> Book | None:
        return self._books.get(book_id)

    def list_all(self) -> list[Book]:
        return list(self._books.values())

    def insert(self, book: Book) -> None:
        if book.book_id in self._books:
            raise CatalogStorageError("Duplicate book identifier")
        self._books[book.book_id] = book

    def replace(self, book: Book) -> bool:
        if book.book_id not in self._books:
            return False
        self._books[book.book_id] = book
        return True


class InMemoryCatalog(CatalogService):
    """Сервис каталога с адаптером хранения данных в оперативной памяти."""

    def __init__(self) -> None:
        super().__init__(InMemoryCatalogStorage())
