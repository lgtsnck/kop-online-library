"""Учебная реализация Favorites с хранением избранного в памяти."""

from collections.abc import Callable
from datetime import UTC, datetime
from threading import RLock
from uuid import UUID

from ...common.errors import ErrorCode
from ...common.identifiers import BookId, UserId
from ...common.result import Result
from ...common.security import ActorContext, Role
from ..catalog.interfaces import CatalogReader
from .models import Favorite


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _check_reader(actor: ActorContext) -> ErrorCode | None:
    if (
        not isinstance(actor, ActorContext)
        or not isinstance(actor.user_id, UUID)
        or not isinstance(actor.role, Role)
    ):
        return ErrorCode.UNAUTHORIZED
    if actor.role is not Role.READER:
        return ErrorCode.ACCESS_DENIED
    return None


class InMemoryFavorites:
    """Управляет персональными списками без зависимости от физического фонда."""

    def __init__(
        self, catalog: CatalogReader, clock: Callable[[], datetime] = _utc_now
    ) -> None:
        self._catalog = catalog
        self._clock = clock
        self._favorites: dict[tuple[UserId, BookId], Favorite] = {}
        self._lock = RLock()

    def add_favorite(self, actor: ActorContext, book_id: BookId) -> Result[None]:
        error = _check_reader(actor)
        if error is not None:
            return Result[None].failure(error, "Favorite addition denied")
        if not isinstance(book_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book ID")

        with self._lock:
            key = (actor.user_id, book_id)
            # Повторный запрос не создаёт дубликат и не меняет дату добавления.
            if key in self._favorites:
                return Result[None].success(None)

            try:
                # Проверяется запись в каталоге, а не наличие экземпляров книги.
                if self._catalog.get_book(book_id) is None:
                    return Result[None].failure(ErrorCode.BOOK_NOT_FOUND, "Book not found")
                favorite = Favorite(actor.user_id, book_id, self._clock())
                self._favorites[key] = favorite
                return Result[None].success(None)
            except Exception:
                return Result[None].failure(ErrorCode.STORAGE_ERROR, "Unable to add favorite")

    def remove_favorite(self, actor: ActorContext, book_id: BookId) -> Result[None]:
        error = _check_reader(actor)
        if error is not None:
            return Result[None].failure(error, "Favorite removal denied")
        if not isinstance(book_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book ID")

        # Удаление отсутствующей записи также считается успешным.
        # Для удаления не требуется обращаться к каталогу.
        with self._lock:
            self._favorites.pop((actor.user_id, book_id), None)
            return Result[None].success(None)

    def list_favorites(self, actor: ActorContext) -> Result[list[BookId]]:
        error = _check_reader(actor)
        if error is not None:
            return Result[list[BookId]].failure(error, "Favorite list denied")

        with self._lock:
            records = [
                record for record in self._favorites.values()
                if record.reader_id == actor.user_id
            ]
            records.sort(key=lambda record: (record.added_at, record.book_id.hex))
            return Result[list[BookId]].success([record.book_id for record in records])

    def is_favorite(self, actor: ActorContext, book_id: BookId) -> Result[bool]:
        error = _check_reader(actor)
        if error is not None:
            return Result[bool].failure(error, "Favorite read denied")
        if not isinstance(book_id, UUID):
            return Result[bool].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book ID")

        with self._lock:
            return Result[bool].success((actor.user_id, book_id) in self._favorites)

    def find_readers_by_book(self, book_id: BookId) -> list[UserId]:
        """Внутренний поиск получателей для обработчика BookAvailable."""
        if not isinstance(book_id, UUID):
            raise ValueError("Invalid book ID")

        with self._lock:
            return sorted(
                (record.reader_id for record in self._favorites.values() if record.book_id == book_id),
                key=lambda reader_id: reader_id.hex,
            )
