"""Публичные программные контракты компонента Favorites."""

from typing import Protocol

from ...common.identifiers import BookId, UserId
from ...common.result import Result
from ...common.security import ActorContext


CONTRACT_VERSION = "1.0.0"


class FavoritesService(Protocol):
    def add_favorite(self, actor: ActorContext, book_id: BookId) -> Result[None]: ...

    def remove_favorite(self, actor: ActorContext, book_id: BookId) -> Result[None]: ...

    def list_favorites(self, actor: ActorContext) -> Result[list[BookId]]: ...

    def is_favorite(self, actor: ActorContext, book_id: BookId) -> Result[bool]: ...


class FavoritesLookup(Protocol):
    def find_readers_by_book(self, book_id: BookId) -> list[UserId]: ...
