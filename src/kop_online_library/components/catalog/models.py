from dataclasses import dataclass

from ...common.identifiers import BookId


@dataclass(frozen=True, slots=True)
class BookData:
    title: str
    author: str
    isbn: str | None = None
    publisher: str | None = None
    publication_year: int | None = None
    genre: str | None = None
    description: str = ""


@dataclass(frozen=True, slots=True)
class Book:
    book_id: BookId
    data: BookData


@dataclass(frozen=True, slots=True)
class BookFilters:
    author: str | None = None
    publisher: str | None = None
    publication_year: int | None = None
    genre: str | None = None