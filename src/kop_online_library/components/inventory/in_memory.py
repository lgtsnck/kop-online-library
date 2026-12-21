"""Учебная реализация Inventory с хранением экземпляров в памяти."""

from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from threading import RLock
from uuid import UUID, uuid4

from ...common.errors import ErrorCode
from ...common.identifiers import BookId, CopyId, HoldId, UserId
from ...common.result import Result
from ...common.security import ActorContext, Role
from ..catalog.interfaces import CatalogReader
from .models import BookAvailable, BookCopy, CopyStatus, HoldInfo


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _non_blank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _check_manager(actor: ActorContext) -> ErrorCode | None:
    if (
        not isinstance(actor, ActorContext)
        or not isinstance(actor.user_id, UUID)
        or not isinstance(actor.role, Role)
    ):
        return ErrorCode.UNAUTHORIZED
    if actor.role is not Role.LIBRARIAN:
        return ErrorCode.ACCESS_DENIED
    return None


class InMemoryInventory:
    """Управляет фондом и допустимыми переходами состояний экземпляров."""

    def __init__(
        self, catalog: CatalogReader, clock: Callable[[], datetime] = _utc_now
    ) -> None:
        self._catalog = catalog
        self._clock = clock
        self._copies: dict[CopyId, BookCopy] = {}
        self._used_holds: set[HoldId] = set()
        self._events: list[BookAvailable] = []
        self._lock = RLock()
        self._transaction_depth = 0

    @staticmethod
    def _available_counts(copies: dict[CopyId, BookCopy]) -> Counter[BookId]:
        return Counter(
            copy.book_id for copy in copies.values()
            if copy.status is CopyStatus.AVAILABLE
        )

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Техническая граница изменения фонда с откатом при исключении."""
        with self._lock:
            copies_before = self._copies.copy()
            holds_before = self._used_holds.copy()
            events_before = self._events.copy()
            outermost = self._transaction_depth == 0
            self._transaction_depth += 1
            try:
                yield
                # События определяются по переходу между снимками всей операции.
                if outermost:
                    before = self._available_counts(copies_before)
                    after = self._available_counts(self._copies)
                    for book_id in sorted(after, key=lambda value: value.hex):
                        if before[book_id] == 0 and after[book_id] > 0:
                            self._events.append(
                                BookAvailable(uuid4(), book_id, self._clock(), after[book_id])
                            )
            except BaseException:
                self._copies = copies_before
                self._used_holds = holds_before
                self._events = events_before
                raise
            finally:
                self._transaction_depth -= 1

    def drain_available_events(self) -> list[BookAvailable]:
        """Передаёт прикладному уровню события после завершения операции."""
        with self._lock:
            if self._transaction_depth:
                raise RuntimeError("Cannot publish events before commit")
            events = self._events.copy()
            self._events.clear()
            return events

    def get_copy(self, copy_id: CopyId) -> BookCopy | None:
        if not isinstance(copy_id, UUID):
            raise ValueError("Invalid copy ID")
        with self._lock:
            return self._copies.get(copy_id)

    def list_copies(self, book_id: BookId) -> list[BookCopy]:
        if not isinstance(book_id, UUID):
            raise ValueError("Invalid book ID")
        with self._lock:
            return sorted(
                (copy for copy in self._copies.values() if copy.book_id == book_id),
                key=lambda copy: (copy.inventory_number.casefold(), copy.copy_id.hex),
            )

    def list_available_copies(self, book_id: BookId) -> list[BookCopy]:
        return [
            copy for copy in self.list_copies(book_id)
            if copy.status is CopyStatus.AVAILABLE
        ]

    def get_available_count(self, book_id: BookId) -> int:
        return len(self.list_available_copies(book_id))

    def add_copy(
        self, actor: ActorContext, book_id: BookId,
        inventory_number: str, location: str,
    ) -> Result[BookCopy]:
        error = _check_manager(actor)
        if error is not None:
            return Result[BookCopy].failure(error, "Inventory modification denied")
        if not isinstance(book_id, UUID):
            return Result[BookCopy].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book ID")
        if not _non_blank(inventory_number) or not _non_blank(location):
            return Result[BookCopy].failure(ErrorCode.INVALID_COPY_DATA, "Invalid copy data")

        with self.transaction():
            try:
                book = self._catalog.get_book(book_id)
            except Exception:
                return Result[BookCopy].failure(ErrorCode.STORAGE_ERROR, "Unable to read catalog")
            if book is None:
                return Result[BookCopy].failure(ErrorCode.BOOK_NOT_FOUND, "Book not found")
            number = inventory_number.strip()
            if any(
                copy.inventory_number.casefold() == number.casefold()
                for copy in self._copies.values()
            ):
                return Result[BookCopy].failure(
                    ErrorCode.DUPLICATE_INVENTORY_NUMBER, "Inventory number already exists"
                )
            copy_id = CopyId(uuid4())
            while copy_id in self._copies:
                copy_id = CopyId(uuid4())
            copy = BookCopy(copy_id, book_id, number, location.strip())
            self._copies[copy_id] = copy
            return Result[BookCopy].success(copy)

    def update_location(
        self, actor: ActorContext, copy_id: CopyId, location: str
    ) -> Result[None]:
        error = _check_manager(actor)
        if error is not None:
            return Result[None].failure(error, "Inventory modification denied")
        if not isinstance(copy_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_COPY_ID, "Invalid copy ID")
        if not _non_blank(location):
            return Result[None].failure(ErrorCode.INVALID_COPY_DATA, "Invalid location")
        with self.transaction():
            copy = self._copies.get(copy_id)
            if copy is None:
                return Result[None].failure(ErrorCode.COPY_NOT_FOUND, "Copy not found")
            self._copies[copy_id] = replace(copy, location=location.strip())
            return Result[None].success(None)

    def withdraw_copy(
        self, actor: ActorContext, copy_id: CopyId
    ) -> Result[None]:
        error = _check_manager(actor)
        if error is not None:
            return Result[None].failure(error, "Inventory modification denied")
        if not isinstance(copy_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_COPY_ID, "Invalid copy ID")
        with self.transaction():
            copy = self._copies.get(copy_id)
            if copy is None:
                return Result[None].failure(ErrorCode.COPY_NOT_FOUND, "Copy not found")
            if copy.status is not CopyStatus.AVAILABLE:
                return Result[None].failure(
                    ErrorCode.INVALID_STATE_TRANSITION, "Only available copies can be withdrawn"
                )
            self._copies[copy_id] = replace(copy, status=CopyStatus.WITHDRAWN)
            return Result[None].success(None)

    def reserve_copy(self, book_id: BookId, reader_id: UserId) -> Result[HoldInfo]:
        if not isinstance(book_id, UUID):
            return Result[HoldInfo].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book ID")
        if not isinstance(reader_id, UUID):
            return Result[HoldInfo].failure(ErrorCode.INVALID_USER_ID, "Invalid reader ID")
        with self.transaction():
            # Reservation проверяет право читателя и существование книги.
            # Inventory определяет свободный экземпляр под блокировкой.
            copies = self.list_available_copies(book_id)
            if not copies:
                return Result[HoldInfo].failure(
                    ErrorCode.NO_AVAILABLE_COPIES, "No available copies"
                )
            copy = copies[0]
            hold_id = HoldId(uuid4())
            while hold_id in self._used_holds:
                hold_id = HoldId(uuid4())
            self._used_holds.add(hold_id)
            self._copies[copy.copy_id] = replace(
                copy, status=CopyStatus.HELD, hold_id=hold_id
            )
            return Result[HoldInfo].success(HoldInfo(hold_id, copy.copy_id))

    def release_copy(self, hold_id: HoldId) -> Result[None]:
        if not isinstance(hold_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_HOLD_ID, "Invalid hold ID")
        with self.transaction():
            for copy in self._copies.values():
                if copy.status is CopyStatus.HELD and copy.hold_id == hold_id:
                    self._copies[copy.copy_id] = replace(
                        copy, status=CopyStatus.AVAILABLE, hold_id=None
                    )
                    return Result[None].success(None)
            return Result[None].failure(ErrorCode.HOLD_NOT_FOUND, "Active hold not found")

    def issue_copy(
        self, copy_id: CopyId, hold_id: HoldId | None = None
    ) -> Result[None]:
        if not isinstance(copy_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_COPY_ID, "Invalid copy ID")
        if hold_id is not None and not isinstance(hold_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_HOLD_ID, "Invalid hold ID")
        with self.transaction():
            copy = self._copies.get(copy_id)
            if copy is None:
                return Result[None].failure(ErrorCode.COPY_NOT_FOUND, "Copy not found")
            if copy.status not in (CopyStatus.AVAILABLE, CopyStatus.HELD):
                return Result[None].failure(
                    ErrorCode.INVALID_STATE_TRANSITION, "Copy cannot be issued"
                )
            if copy.hold_id != hold_id:
                return Result[None].failure(ErrorCode.HOLD_MISMATCH, "Hold does not match")
            self._copies[copy_id] = replace(copy, status=CopyStatus.ON_LOAN, hold_id=None)
            return Result[None].success(None)

    def return_copy(self, copy_id: CopyId) -> Result[None]:
        if not isinstance(copy_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_COPY_ID, "Invalid copy ID")
        with self.transaction():
            copy = self._copies.get(copy_id)
            if copy is None:
                return Result[None].failure(ErrorCode.COPY_NOT_FOUND, "Copy not found")
            if copy.status is not CopyStatus.ON_LOAN:
                return Result[None].failure(
                    ErrorCode.INVALID_STATE_TRANSITION, "Copy is not on loan"
                )
            self._copies[copy_id] = replace(copy, status=CopyStatus.AVAILABLE)
            return Result[None].success(None)
