"""Модель данных компонента Favorites."""

from dataclasses import dataclass
from datetime import datetime

from ...common.identifiers import BookId, UserId


@dataclass(frozen=True, slots=True)
class Favorite:
    reader_id: UserId
    book_id: BookId
    added_at: datetime

    def __post_init__(self) -> None:
        if self.added_at.utcoffset() is None:
            raise ValueError("Favorite creation time must include timezone")
