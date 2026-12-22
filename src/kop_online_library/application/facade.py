"""Фасад прикладных операций с физическими экземплярами книг."""

from collections.abc import Callable
from dataclasses import dataclass

from ..common.identifiers import BookId, CopyId, LoanId, ReservationId, UserId
from ..common.result import Result
from ..common.security import ActorContext
from ..components.inventory.interfaces import InventoryManager, InventoryReader
from ..components.inventory.models import BookCopy
from ..components.loan.interfaces import LoanReader, LoanService
from ..components.loan.models import Loan, LoanFilters
from ..components.reservation.interfaces import ReservationLifecycle, ReservationService
from ..components.reservation.models import Reservation
from .book_available import BookAvailableReport


@dataclass(frozen=True, slots=True)
class OperationOutcome[T]:
    """Результат предметной операции и отдельные результаты уведомлений."""

    result: Result[T]
    availability_reports: tuple[BookAvailableReport, ...]


class LibraryFacade:
    """Скрывает последовательность изменения фонда и обработки событий."""

    def __init__(
        self,
        *,
        inventory_reader: InventoryReader,
        inventory_manager: InventoryManager,
        reservations: ReservationService,
        reservation_lifecycle: ReservationLifecycle,
        loans: LoanService,
        loan_reader: LoanReader,
        process_available: Callable[[], list[BookAvailableReport]],
    ) -> None:
        self._inventory_reader = inventory_reader
        self._inventory_manager = inventory_manager
        self._reservations = reservations
        self._reservation_lifecycle = reservation_lifecycle
        self._loans = loans
        self._loan_reader = loan_reader
        self._process_available = process_available

    def _after_operation[T](self, result: Result[T]) -> OperationOutcome[T]:
        # Обрабатываем подтверждённые события даже при отказе основной
        # операции. Истечение брони может быть зафиксировано отдельно.
        # Ошибки уведомлений не изменяют результат предметной операции.
        return OperationOutcome(result, tuple(self._process_available()))

    def add_copy(
        self, actor: ActorContext, book_id: BookId,
        inventory_number: str, location: str,
    ) -> OperationOutcome[BookCopy]:
        return self._after_operation(self._inventory_manager.add_copy(
            actor, book_id, inventory_number, location
        ))

    def create_reservation(
        self, actor: ActorContext, book_id: BookId,
    ) -> OperationOutcome[Reservation]:
        return self._after_operation(
            self._reservations.create_reservation(actor, book_id)
        )

    def cancel_reservation(
        self, actor: ActorContext, reservation_id: ReservationId,
    ) -> OperationOutcome[None]:
        return self._after_operation(
            self._reservations.cancel_reservation(actor, reservation_id)
        )

    def expire_reservations(
        self, book_ids: list[BookId] | None = None,
    ) -> OperationOutcome[int]:
        return self._after_operation(
            self._reservation_lifecycle.expire_reservations(book_ids)
        )

    def issue_book(
        self, actor: ActorContext, reader_id: UserId, copy_id: CopyId,
    ) -> OperationOutcome[Loan]:
        return self._after_operation(self._loans.issue_book(actor, reader_id, copy_id))

    def return_book(
        self, actor: ActorContext, loan_id: LoanId,
    ) -> OperationOutcome[Loan]:
        return self._after_operation(self._loans.return_book(actor, loan_id))

    def get_copy(self, copy_id: CopyId) -> BookCopy | None:
        return self._inventory_reader.get_copy(copy_id)

    def get_available_count(self, book_id: BookId) -> int:
        return self._inventory_reader.get_available_count(book_id)

    def get_reservation(
        self, actor: ActorContext, reservation_id: ReservationId,
    ) -> Result[Reservation]:
        return self._reservations.get_reservation(actor, reservation_id)

    def list_loans(
        self, actor: ActorContext, filters: LoanFilters,
    ) -> Result[list[Loan]]:
        return self._loan_reader.list_loans(actor, filters)
