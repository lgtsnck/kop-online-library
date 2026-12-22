"""Проверки оркестрации операций фасадом независимо от реализации компонентов."""

from datetime import UTC, datetime
from unittest.mock import Mock, call
from uuid import uuid4

from kop_online_library.application.book_available import BookAvailableReport
from kop_online_library.application.facade import LibraryFacade
from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import BookId, CopyId, LoanId, ReservationId, UserId
from kop_online_library.common.result import Result
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.inventory.interfaces import InventoryManager, InventoryReader
from kop_online_library.components.inventory.models import BookAvailable, BookCopy
from kop_online_library.components.loan.interfaces import LoanReader, LoanService
from kop_online_library.components.reservation.interfaces import ReservationLifecycle, ReservationService


def dependencies():
    calls = Mock()
    calls.inventory_reader = Mock(spec=InventoryReader)
    calls.inventory_manager = Mock(spec=InventoryManager)
    calls.reservations = Mock(spec=ReservationService)
    calls.reservation_lifecycle = Mock(spec=ReservationLifecycle)
    calls.loans = Mock(spec=LoanService)
    calls.loan_reader = Mock(spec=LoanReader)
    calls.process_available = Mock(return_value=[])
    facade = LibraryFacade(
        inventory_reader=calls.inventory_reader,
        inventory_manager=calls.inventory_manager,
        reservations=calls.reservations,
        reservation_lifecycle=calls.reservation_lifecycle,
        loans=calls.loans,
        loan_reader=calls.loan_reader,
        process_available=calls.process_available,
    )
    return facade, calls


def test_add_copy_processes_events_after_operation():
    facade, calls = dependencies()
    actor = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
    book_id = BookId(uuid4())
    copy = BookCopy(CopyId(uuid4()), book_id, "INV-001", "Полка 1")
    result = Result.success(copy)
    report = BookAvailableReport(BookAvailable(uuid4(), book_id, datetime.now(UTC), 1))
    calls.inventory_manager.add_copy.return_value = result
    calls.process_available.return_value = [report]

    outcome = facade.add_copy(actor, book_id, "INV-001", "Полка 1")

    assert outcome.result is result
    assert outcome.availability_reports == (report,)
    assert calls.mock_calls == [
        call.inventory_manager.add_copy(actor, book_id, "INV-001", "Полка 1"),
        call.process_available(),
    ]


def test_reservation_failure_still_processes_committed_events():
    facade, calls = dependencies()
    actor = ActorContext(UserId(uuid4()), Role.READER)
    book_id = BookId(uuid4())
    result = Result.failure(ErrorCode.NO_AVAILABLE_COPIES, "Экземпляров нет")
    report = BookAvailableReport(BookAvailable(uuid4(), book_id, datetime.now(UTC), 1))
    calls.reservations.create_reservation.return_value = result
    calls.process_available.return_value = [report]

    outcome = facade.create_reservation(actor, book_id)

    assert outcome.result is result
    assert outcome.availability_reports == (report,)
    assert calls.mock_calls == [
        call.reservations.create_reservation(actor, book_id),
        call.process_available(),
    ]


def test_notification_failure_does_not_change_operation_result():
    facade, calls = dependencies()
    actor = ActorContext(UserId(uuid4()), Role.READER)
    reservation_id = ReservationId(uuid4())
    book_id = BookId(uuid4())
    result = Result.success(None)
    report = BookAvailableReport(
        BookAvailable(uuid4(), book_id, datetime.now(UTC), 1),
        error_code=ErrorCode.DELIVERY_ERROR,
        error_message="Ошибка канала",
    )
    calls.reservations.cancel_reservation.return_value = result
    calls.process_available.return_value = [report]

    outcome = facade.cancel_reservation(actor, reservation_id)

    assert outcome.result is result
    assert outcome.result.is_success
    assert not outcome.availability_reports[0].is_success


def test_expiration_and_return_process_pending_events():
    facade, calls = dependencies()
    actor = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
    book_ids = [BookId(uuid4())]
    loan_id = LoanId(uuid4())
    calls.reservation_lifecycle.expire_reservations.return_value = Result.success(1)
    returned = Result.failure(ErrorCode.STORAGE_ERROR, "Ошибка хранения")
    calls.loans.return_book.return_value = returned

    outcome = facade.expire_reservations(book_ids)
    assert outcome.result.data == 1
    assert facade.return_book(actor, loan_id).result is returned
    assert calls.mock_calls == [
        call.reservation_lifecycle.expire_reservations(book_ids),
        call.process_available(),
        call.loans.return_book(actor, loan_id),
        call.process_available(),
    ]


def test_read_operations_do_not_trigger_event_processing():
    facade, calls = dependencies()
    copy_id = CopyId(uuid4())
    book_id = BookId(uuid4())
    calls.inventory_reader.get_copy.return_value = None
    calls.inventory_reader.get_available_count.return_value = 0

    assert facade.get_copy(copy_id) is None
    assert facade.get_available_count(book_id) == 0
    calls.process_available.assert_not_called()
