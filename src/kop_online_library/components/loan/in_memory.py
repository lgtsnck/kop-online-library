"""Учебная реализация Loan с хранением истории выдач в памяти."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from threading import RLock
from uuid import UUID, uuid4

from ...common.errors import ErrorCode
from ...common.identifiers import CopyId, LoanId, UserId
from ...common.result import Result
from ...common.security import ActorContext, Role
from ..inventory.interfaces import InventoryAllocation, InventoryReader
from ..inventory.models import BookCopy, CopyStatus
from kop_library_notification.interfaces import NotificationSender
from kop_library_notification.models import NotificationEventType
from ..reservation.interfaces import ReservationLifecycle, ReservationLookup
from ..reservation.models import Reservation
from ..user.interfaces import UserDirectory
from ..user.models import AccountStatus, ReaderStatus
from .models import Loan, LoanFilters, LoanStatus


def _utc_now() -> datetime:
    return datetime.now(UTC)


class _TransactionAbort(RuntimeError):
    """Инициирует откат составной операции и сохраняет код отказа."""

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


class InMemoryLoan:
    """Согласует историю выдач с состояниями экземпляров и бронирований."""

    def __init__(
        self,
        users: UserDirectory,
        inventory_reader: InventoryReader,
        inventory_allocation: InventoryAllocation,
        reservation_lookup: ReservationLookup,
        reservation_lifecycle: ReservationLifecycle,
        notification: NotificationSender,
        reservation_transaction: Callable[[], AbstractContextManager[None]],
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._users = users
        self._inventory_reader = inventory_reader
        self._inventory_allocation = inventory_allocation
        self._reservation_lookup = reservation_lookup
        self._reservation_lifecycle = reservation_lifecycle
        self._notification = notification
        self._reservation_transaction = reservation_transaction
        self._clock = clock
        self._loans: dict[LoanId, Loan] = {}
        self._lock = RLock()

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        """Откатывает изменения Loan, Reservation и Inventory при исключении."""
        with self._lock:
            before = self._loans.copy()
            try:
                # Порядок блокировок: Loan, Reservation, Inventory.
                with self._reservation_transaction():
                    yield
            except BaseException:
                self._loans = before
                raise

    def _notify(self, loan: Loan, event: NotificationEventType, message: str) -> None:
        # Уведомление передаётся только после фиксации основной операции.
        # Отказ канала не изменяет историю выдач.
        try:
            self._notification.send_notification(loan.reader_id, event, message)
        except Exception:
            pass

    def _check_reader(self, reader_id: UserId) -> None:
        reader = self._users.get_reader_info(reader_id)
        if reader is None:
            raise _TransactionAbort(ErrorCode.READER_NOT_FOUND, "Reader not found")
        if reader.account_status is not AccountStatus.ENABLED:
            raise _TransactionAbort(ErrorCode.ACCOUNT_DISABLED, "Account is disabled")
        if reader.reader_status is not ReaderStatus.ACTIVE:
            raise _TransactionAbort(ErrorCode.READER_INACTIVE, "Reader is blocked")

    def _select_reservation(
        self, copy: BookCopy, reader_id: UserId
    ) -> Reservation | None:
        if copy.status is CopyStatus.AVAILABLE:
            if self._reservation_lookup.find_active_by_copy(copy.copy_id) is not None:
                raise _TransactionAbort(ErrorCode.STATE_CONFLICT, "Available copy has an active reservation")
            existing = self._reservation_lookup.find_active_by_reader_book(reader_id, copy.book_id)
            if existing is not None:
                raise _TransactionAbort(
                    ErrorCode.EXISTING_RESERVATION, "Reader has a reservation for this book"
                )
            return None

        if copy.status is CopyStatus.HELD:
            reservation = self._reservation_lookup.find_active_by_copy(copy.copy_id)
            if reservation is None:
                # После обработки истечения HELD должен иметь действующую бронь.
                # Отсутствие записи может означать истечение срока или конфликт состояний.
                raise _TransactionAbort(
                    ErrorCode.STATE_CONFLICT, "Held copy has no effective reservation"
                )
            if reservation.book_id != copy.book_id or reservation.hold_id != copy.hold_id:
                raise _TransactionAbort(ErrorCode.STATE_CONFLICT, "Reservation hold does not match")
            if reservation.reader_id != reader_id:
                raise _TransactionAbort(
                    ErrorCode.RESERVED_BY_ANOTHER_READER, "Copy is reserved by another reader"
                )
            return reservation

        raise _TransactionAbort(ErrorCode.COPY_UNAVAILABLE, "Copy is not available for issue")

    def _verify_copy(self, copy_id: CopyId, status: CopyStatus) -> None:
        copy = self._inventory_reader.get_copy(copy_id)
        if copy is None or copy.status is not status or copy.hold_id is not None:
            raise _TransactionAbort(ErrorCode.STATE_CONFLICT, "Copy status does not match loan")

    @staticmethod
    def _require_success(result: Result[None], message: str) -> None:
        # Обычный FAILURE необходимо преобразовать в исключение для отката.
        if not result.is_success:
            code = result.error_code
            if code not in (ErrorCode.STORAGE_ERROR, ErrorCode.RESERVATION_EXPIRED):
                code = ErrorCode.STATE_CONFLICT
            raise _TransactionAbort(code, result.error_message or message)

    def issue_book(
        self, actor: ActorContext, reader_id: UserId, copy_id: CopyId
    ) -> Result[Loan]:
        error = _check_actor(actor, (Role.LIBRARIAN,))
        if error is not None:
            return Result[Loan].failure(error, "Book issue denied")
        if not isinstance(reader_id, UUID):
            return Result[Loan].failure(ErrorCode.INVALID_USER_ID, "Invalid reader ID")
        if not isinstance(copy_id, UUID):
            return Result[Loan].failure(ErrorCode.INVALID_COPY_ID, "Invalid copy ID")

        try:
            # Истечение бронирований фиксируется отдельно от новой выдачи.
            copy = self._inventory_reader.get_copy(copy_id)
            if copy is None:
                return Result[Loan].failure(ErrorCode.COPY_NOT_FOUND, "Copy not found")
            expired = self._reservation_lifecycle.expire_reservations([copy.book_id])
            if not expired.is_success:
                return Result[Loan].failure(
                    expired.error_code or ErrorCode.STORAGE_ERROR,
                    expired.error_message or "Unable to process expired reservations",
                )

            with self._transaction():
                self._check_reader(reader_id)
                # Повторно читаем экземпляр под общей блокировкой.
                copy = self._inventory_reader.get_copy(copy_id)
                if copy is None:
                    raise _TransactionAbort(ErrorCode.COPY_NOT_FOUND, "Copy not found")
                if any(
                    loan.copy_id == copy_id and loan.status is LoanStatus.ACTIVE
                    for loan in self._loans.values()
                ):
                    raise _TransactionAbort(ErrorCode.COPY_UNAVAILABLE, "Copy is already on loan")

                reservation = self._select_reservation(copy, reader_id)
                issued_at = self._clock()
                if reservation is not None and not reservation.is_active_at(issued_at):
                    raise _TransactionAbort(ErrorCode.RESERVATION_EXPIRED, "Reservation has expired")
                hold_id = reservation.hold_id if reservation is not None else None
                self._require_success(
                    self._inventory_allocation.issue_copy(copy_id, hold_id),
                    "Unable to issue copy",
                )
                self._verify_copy(copy_id, CopyStatus.ON_LOAN)

                if reservation is not None:
                    self._require_success(
                        self._reservation_lifecycle.complete_reservation(reservation.reservation_id),
                        "Unable to complete reservation",
                    )
                    if self._reservation_lookup.find_active_by_copy(copy_id) is not None:
                        raise _TransactionAbort(ErrorCode.STATE_CONFLICT, "Reservation is still active")

                loan_id = LoanId(uuid4())
                while loan_id in self._loans:
                    loan_id = LoanId(uuid4())
                loan = Loan(
                    loan_id, reader_id, copy_id,
                    reservation.reservation_id if reservation is not None else None,
                    actor.user_id, issued_at,
                )
                self._loans[loan_id] = loan

            self._notify(loan, NotificationEventType.BOOK_ISSUED, "Книга выдана.")
            return Result[Loan].success(loan)
        except _TransactionAbort as error:
            return Result[Loan].failure(error.code, str(error))
        except Exception:
            return Result[Loan].failure(ErrorCode.STORAGE_ERROR, "Unable to issue book")

    def return_book(self, actor: ActorContext, loan_id: LoanId) -> Result[Loan]:
        error = _check_actor(actor, (Role.LIBRARIAN,))
        if error is not None:
            return Result[Loan].failure(error, "Book return denied")
        if not isinstance(loan_id, UUID):
            return Result[Loan].failure(ErrorCode.INVALID_LOAN_ID, "Invalid loan ID")

        try:
            with self._transaction():
                loan = self._loans.get(loan_id)
                if loan is None:
                    raise _TransactionAbort(ErrorCode.LOAN_NOT_FOUND, "Loan not found")
                if loan.status is not LoanStatus.ACTIVE:
                    raise _TransactionAbort(ErrorCode.LOAN_NOT_ACTIVE, "Loan is not active")

                # Блокировка читателя не должна препятствовать возврату книги.
                self._verify_copy(loan.copy_id, CopyStatus.ON_LOAN)
                self._require_success(
                    self._inventory_allocation.return_copy(loan.copy_id),
                    "Unable to return copy",
                )
                self._verify_copy(loan.copy_id, CopyStatus.AVAILABLE)
                returned = replace(
                    loan, status=LoanStatus.RETURNED,
                    returned_by=actor.user_id, returned_at=self._clock(),
                )
                self._loans[loan_id] = returned

            self._notify(returned, NotificationEventType.BOOK_RETURNED, "Книга возвращена.")
            return Result[Loan].success(returned)
        except _TransactionAbort as error:
            return Result[Loan].failure(error.code, str(error))
        except Exception:
            return Result[Loan].failure(ErrorCode.STORAGE_ERROR, "Unable to return book")

    def get_loan(self, actor: ActorContext, loan_id: LoanId) -> Result[Loan]:
        error = _check_actor(actor, (Role.READER, Role.LIBRARIAN))
        if error is not None:
            return Result[Loan].failure(error, "Loan read denied")
        if not isinstance(loan_id, UUID):
            return Result[Loan].failure(ErrorCode.INVALID_LOAN_ID, "Invalid loan ID")
        with self._lock:
            loan = self._loans.get(loan_id)
            if loan is None:
                return Result[Loan].failure(ErrorCode.LOAN_NOT_FOUND, "Loan not found")
            if actor.role is Role.READER and loan.reader_id != actor.user_id:
                return Result[Loan].failure(ErrorCode.ACCESS_DENIED, "Loan belongs to another reader")
            return Result[Loan].success(loan)

    def list_loans(self, actor: ActorContext, filters: LoanFilters) -> Result[list[Loan]]:
        error = _check_actor(actor, (Role.READER, Role.LIBRARIAN))
        if error is not None:
            return Result[list[Loan]].failure(error, "Loan read denied")
        if (
            not isinstance(filters, LoanFilters)
            or (filters.reader_id is not None and not isinstance(filters.reader_id, UUID))
            or (filters.copy_id is not None and not isinstance(filters.copy_id, UUID))
            or (filters.status is not None and not isinstance(filters.status, LoanStatus))
        ):
            return Result[list[Loan]].failure(ErrorCode.INVALID_FILTERS, "Invalid filters")
        with self._lock:
            records = [
                loan for loan in self._loans.values()
                if (actor.role is Role.LIBRARIAN or loan.reader_id == actor.user_id)
                and (filters.reader_id is None or loan.reader_id == filters.reader_id)
                and (filters.copy_id is None or loan.copy_id == filters.copy_id)
                and (filters.status is None or loan.status is filters.status)
            ]
            return Result[list[Loan]].success(
                sorted(records, key=lambda loan: (loan.issued_at, loan.loan_id.hex))
            )
