"""Модели данных, передаваемых между сервером и клиентом."""

from uuid import UUID

from pydantic import BaseModel


class BookView(BaseModel):
    """Библиографическая запись и актуальное число свободных экземпляров."""

    book_id: UUID
    title: str
    author: str
    genre: str | None
    description: str
    available_count: int


class FavoritesView(BaseModel):
    """Идентификаторы книг из избранного демонстрационного читателя."""

    book_ids: list[UUID]
