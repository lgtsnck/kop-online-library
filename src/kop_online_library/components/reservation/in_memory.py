"""Учебная реализация Reservation с хранением бронирований в памяти."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import RLock
from uuid import UUID, uuid4

from ...common.errors import ErrorCode
from ...common.identifiers import BookId, CopyId, ReservationId, UserId
from ...common.result import Result
from ...common.security import ActorContext, Role
from ..catalog.interfaces import CatalogReader
from ..inventory.interfaces import InventoryAllocation, InventoryReader
from ..inventory.models import CopyStatus
from kop_library_notification.interfaces import NotificationSender
from kop_library_notification.models import NotificationEventType
from ..user.interfaces import UserDirectory
from ..user.models import AccountStatus, ReaderStatus
from .models import Reservation, ReservationFilters, ReservationStatus


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _TransactionAbort(RuntimeError):
    """Инициирует откат составной операции и сохраняет причину отказа."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def _check_actor(actor: ActorContext, roles: tuple[Role, ...]) -> ErrorCode | None:
    if (
        not isinstance(actor, ActorContext)
        or not isinstance(actor.user_id, UUID)
        or not isinstance(actor.role, Role)
    ):
        return ErrorCode.UNAUTHORIZED
    if actor.role not in roles:
        return ErrorCode.ACCESS_DENIED
    return None


class InMemoryReservation:
    """Согласует изменение бронирования с состоянием экземпляра."""

    def __init__(
        self,
        catalog: CatalogReader,
        users: UserDirectory,
        inventory_reader: InventoryReader,
        inventory_allocation: InventoryAllocation,
        notification: NotificationSender,
        inventory_transaction: Callable[[], AbstractContextManager[None]],
        reservation_ttl: timedelta = timedelta(hours=72),
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if reservation_ttl <= timedelta(0):
            raise ValueError("Reservation lifetime must be positive")

        self._catalog = catalog
        self._users = users
        self._inventory_reader = inventory_reader
        self._inventory_allocation = inventory_allocation
        self._notification = notification
        self._inventory_transaction = inventory_transaction
        self._reservation_ttl = reservation_ttl
        self._clock = clock
        self._reservations: dict[ReservationId, Reservation] = {}
        self._pending: list[tuple[UserId, NotificationEventType, str]] = []
        self._lock = RLock()
        self._transaction_depth = 0

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Общая транзакция Reservation и Inventory с откатом обоих снимков."""
        notices: list[tuple[UserId, NotificationEventType, str]] = []
        with self._lock:
            before = self._reservations.copy()
            pending_before = self._pending.copy()
            outermost = self._transaction_depth == 0
            self._transaction_depth += 1
            try:
                # Порядок блокировок всегда Reservation, затем Inventory.
                with self._inventory_transaction():
                    yield
                if outermost:
                    notices = self._pending
                    self._pending = []
            except BaseException:
                self._reservations = before
                self._pending = pending_before
                raise
            finally:
                self._transaction_depth -= 1

        # Передача уведомлений отделена от основной транзакции.
        # Ошибка доставки не меняет подтверждённое бронирование.
        for recipient_id, event_type, message in notices:
            try:
                self._notification.send_notification(recipient_id, event_type, message)
            except Exception:
                pass

    def _queue(
        self, reservation: Reservation, event: NotificationEventType, message: str
    ) -> None:
        self._pending.append((reservation.reader_id, event, message))

    def _verify_hold(self, reservation: Reservation) -> None:
        copy = self._inventory_reader.get_copy(reservation.copy_id)
        if (
            copy is None
            or copy.book_id != reservation.book_id
            or copy.status is not CopyStatus.HELD
            or copy.hold_id != reservation.hold_id
        ):
            raise _TransactionAbort(ErrorCode.STATE_CONFLICT, "Reservation hold does not match")

    def _release(self, reservation: Reservation) -> None:
        self._verify_hold(reservation)
        result = self._inventory_allocation.release_copy(reservation.hold_id)
        if not result.is_success:
            code = (
                ErrorCode.STORAGE_ERROR
                if result.error_code is ErrorCode.STORAGE_ERROR
                else ErrorCode.STATE_CONFLICT
            )
            raise _TransactionAbort(code, "Unable to release reserved copy")

    @staticmethod
    def _active_error(reservation: Reservation, now: datetime) -> ErrorCode | None:
        if reservation.status is ReservationStatus.EXPIRED:
            return ErrorCode.RESERVATION_EXPIRED
        if reservation.status is not ReservationStatus.ACTIVE:
            return ErrorCode.RESERVATION_NOT_ACTIVE
        if now >= reservation.expires_at:
            return ErrorCode.RESERVATION_EXPIRED
        return None

    def create_reservation(
        self, actor: ActorContext, book_id: BookId
    ) -> Result[Reservation]:
        error = _check_actor(actor, (Role.READER,))
        if error is not None:
            return Result[Reservation].failure(error, "Reservation creation denied")
        if not isinstance(book_id, UUID):
            return Result[Reservation].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book ID")

        # Истечение обрабатывается отдельно от создания новой брони.
        try:
            expired = self.expire_reservations([book_id])
            if not expired.is_success:
                return Result[Reservation].failure(
                    expired.error_code or ErrorCode.STORAGE_ERROR,
                    expired.error_message or "Unable to process expired reservations",
                )

            with self.transaction():
                reader = self._users.get_reader_info(actor.user_id)
                if reader is None:
                    return Result[Reservation].failure(ErrorCode.READER_NOT_FOUND, "Reader not found")
                if reader.account_status is not AccountStatus.ENABLED:
                    return Result[Reservation].failure(ErrorCode.ACCOUNT_DISABLED, "Account is disabled")
                if reader.reader_status is not ReaderStatus.ACTIVE:
                    return Result[Reservation].failure(ErrorCode.READER_INACTIVE, "Reader is blocked")
                book = self._catalog.get_book(book_id)
                if book is None:
                    return Result[Reservation].failure(ErrorCode.BOOK_NOT_FOUND, "Book not found")
                now = self._clock()
                for current in self._reservations.values():
                    if (
                        current.reader_id == actor.user_id
                        and current.book_id == book_id
                        and current.status is ReservationStatus.ACTIVE
                    ):
                        code = (
                            ErrorCode.ALREADY_RESERVED
                            if current.is_active_at(now)
                            else ErrorCode.STATE_CONFLICT
                        )
                        return Result[Reservation].failure(code, "An active or unprocessed reservation exists")

                hold = self._inventory_allocation.reserve_copy(book_id, actor.user_id)
                if not hold.is_success:
                    return Result[Reservation].failure(
                        hold.error_code or ErrorCode.STORAGE_ERROR,
                        hold.error_message or "Unable to reserve a copy",
                    )
                if hold.data is None:
                    raise _TransactionAbort(ErrorCode.STATE_CONFLICT, "Hold data is missing")
                reservation_id = ReservationId(uuid4())
                while reservation_id in self._reservations:
                    reservation_id = ReservationId(uuid4())
                reservation = Reservation(
                    reservation_id, actor.user_id, book_id,
                    hold.data.copy_id, hold.data.hold_id,
                    now, now + self._reservation_ttl,
                )
                self._verify_hold(reservation)
                self._reservations[reservation_id] = reservation
                self._queue(
                    reservation, NotificationEventType.RESERVATION_CREATED,
                    f"Создано бронирование книги «{book.data.title}».",
                )
            return Result[Reservation].success(reservation)
        except _TransactionAbort as error:
            return Result[Reservation].failure(error.code, str(error))
        except Exception:
            return Result[Reservation].failure(ErrorCode.STORAGE_ERROR, "Unable to create reservation")

    def get_reservation(
        self, actor: ActorContext, reservation_id: ReservationId
    ) -> Result[Reservation]:
        error = _check_actor(actor, (Role.READER, Role.LIBRARIAN))
        if error is not None:
            return Result[Reservation].failure(error, "Reservation read denied")
        if not isinstance(reservation_id, UUID):
            return Result[Reservation].failure(ErrorCode.INVALID_RESERVATION_ID, "Invalid reservation ID")
        with self._lock:
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                return Result[Reservation].failure(ErrorCode.RESERVATION_NOT_FOUND, "Reservation not found")
            if actor.role is Role.READER and reservation.reader_id != actor.user_id:
                return Result[Reservation].failure(ErrorCode.ACCESS_DENIED, "Reservation belongs to another reader")
            return Result[Reservation].success(reservation)

    def list_reservations(
        self, actor: ActorContext, filters: ReservationFilters
    ) -> Result[list[Reservation]]:
        error = _check_actor(actor, (Role.READER, Role.LIBRARIAN))
        if error is not None:
            return Result[list[Reservation]].failure(error, "Reservation read denied")
        if (
            not isinstance(filters, ReservationFilters)
            or (filters.reader_id is not None and not isinstance(filters.reader_id, UUID))
            or (filters.book_id is not None and not isinstance(filters.book_id, UUID))
            or (filters.status is not None and not isinstance(filters.status, ReservationStatus))
        ):
            return Result[list[Reservation]].failure(ErrorCode.INVALID_FILTERS, "Invalid filters")
        with self._lock:
            records = [
                record for record in self._reservations.values()
                if (actor.role is Role.LIBRARIAN or record.reader_id == actor.user_id)
                and (filters.reader_id is None or record.reader_id == filters.reader_id)
                and (filters.book_id is None or record.book_id == filters.book_id)
                and (filters.status is None or record.status is filters.status)
            ]
            return Result[list[Reservation]].success(
                sorted(records, key=lambda record: (record.created_at, record.reservation_id.hex))
            )

    def cancel_reservation(
        self, actor: ActorContext, reservation_id: ReservationId
    ) -> Result[None]:
        error = _check_actor(actor, (Role.READER, Role.LIBRARIAN))
        if error is not None:
            return Result[None].failure(error, "Reservation cancellation denied")
        if not isinstance(reservation_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_RESERVATION_ID, "Invalid reservation ID")
        try:
            with self.transaction():
                reservation = self._reservations.get(reservation_id)
                if reservation is None:
                    return Result[None].failure(ErrorCode.RESERVATION_NOT_FOUND, "Reservation not found")
                if actor.role is Role.READER and reservation.reader_id != actor.user_id:
                    return Result[None].failure(ErrorCode.ACCESS_DENIED, "Reservation belongs to another reader")
                now = self._clock()
                error = self._active_error(reservation, now)
                if error is not None:
                    return Result[None].failure(error, "Reservation is not active")
                self._release(reservation)
                self._reservations[reservation_id] = replace(
                    reservation, status=ReservationStatus.CANCELLED, closed_at=now
                )
                self._queue(
                    reservation, NotificationEventType.RESERVATION_CANCELLED,
                    "Бронирование отменено.",
                )
            return Result[None].success(None)
        except _TransactionAbort as error:
            return Result[None].failure(error.code, str(error))
        except Exception:
            return Result[None].failure(ErrorCode.STORAGE_ERROR, "Unable to cancel reservation")

    def find_active_by_copy(self, copy_id: CopyId) -> Reservation | None:
        if not isinstance(copy_id, UUID):
            raise ValueError("Invalid copy ID")
        with self._lock:
            now = self._clock()
            return next(
                (r for r in self._reservations.values() if r.copy_id == copy_id and r.is_active_at(now)),
                None,
            )

    def find_active_by_reader_book(
        self, reader_id: UserId, book_id: BookId
    ) -> Reservation | None:
        if not isinstance(reader_id, UUID) or not isinstance(book_id, UUID):
            raise ValueError("Invalid reader or book ID")
        with self._lock:
            now = self._clock()
            return next(
                (r for r in self._reservations.values()
                 if r.reader_id == reader_id and r.book_id == book_id and r.is_active_at(now)),
                None,
            )

    def complete_reservation(self, reservation_id: ReservationId) -> Result[None]:
        if not isinstance(reservation_id, UUID):
            return Result[None].failure(ErrorCode.INVALID_RESERVATION_ID, "Invalid reservation ID")
        with self._lock:
            # Завершение брони возможно только внутри составной операции Loan.
            if self._transaction_depth == 0:
                return Result[None].failure(ErrorCode.STATE_CONFLICT, "Shared transaction is required")
            reservation = self._reservations.get(reservation_id)
            if reservation is None:
                return Result[None].failure(ErrorCode.RESERVATION_NOT_FOUND, "Reservation not found")
            now = self._clock()
            error = self._active_error(reservation, now)
            if error is not None:
                return Result[None].failure(error, "Reservation is not active")
            try:
                copy = self._inventory_reader.get_copy(reservation.copy_id)
                if (
                    copy is None
                    or copy.book_id != reservation.book_id
                    or copy.status is not CopyStatus.ON_LOAN
                    or copy.hold_id is not None
                ):
                    return Result[None].failure(ErrorCode.STATE_CONFLICT, "Copy was not issued")
                self._reservations[reservation_id] = replace(
                    reservation, status=ReservationStatus.COMPLETED, closed_at=now
                )
                return Result[None].success(None)
            except Exception:
                return Result[None].failure(ErrorCode.STORAGE_ERROR, "Unable to complete reservation")

    def expire_reservations(
        self, book_ids: list[BookId] | None = None
    ) -> Result[int]:
        if book_ids is not None and (
            not isinstance(book_ids, list) or not all(isinstance(value, UUID) for value in book_ids)
        ):
            return Result[int].failure(ErrorCode.INVALID_BOOK_ID, "Invalid book IDs")
        try:
            with self.transaction():
                now = self._clock()
                expired = [
                    r for r in self._reservations.values()
                    if r.status is ReservationStatus.ACTIVE
                    and now >= r.expires_at
                    and (book_ids is None or r.book_id in book_ids)
                ]
                for reservation in expired:
                    self._release(reservation)
                    self._reservations[reservation.reservation_id] = replace(
                        reservation, status=ReservationStatus.EXPIRED, closed_at=now
                    )
                    self._queue(
                        reservation, NotificationEventType.RESERVATION_EXPIRED,
                        "Срок бронирования истёк.",
                    )
            return Result[int].success(len(expired))
        except _TransactionAbort as error:
            return Result[int].failure(error.code, str(error))
        except Exception:
            return Result[int].failure(ErrorCode.STORAGE_ERROR, "Unable to expire reservations")
