"""Проверки выдачи, возврата, истории и транзакционной согласованности."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import CopyId, LoanId, NotificationId, UserId
from kop_online_library.common.result import Result
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.models import BookData
from kop_online_library.components.inventory.in_memory import InMemoryInventory
from kop_online_library.components.inventory.models import CopyStatus
from kop_online_library.components.loan.in_memory import InMemoryLoan
from kop_online_library.components.loan.models import LoanFilters, LoanStatus
from kop_online_library.components.notification.models import (
    Notification, NotificationChannel, NotificationEventType, NotificationStatus,
)
from kop_online_library.components.reservation.in_memory import InMemoryReservation
from kop_online_library.components.reservation.models import ReservationStatus
from kop_online_library.components.user.in_memory import InMemoryUser
from kop_online_library.components.user.models import (
    AccountStatus, Credentials, ProfileData, ReaderStatus,
)


@dataclass
class FakeClock:
    now: datetime = datetime(2026, 12, 21, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class RecordingNotification:
    def __init__(self):
        self.events = []
        self.fail = False

    def send_notification(self, recipient_id, event_type, message):
        self.events.append((recipient_id, event_type, message))
        if self.fail:
            return Result[Notification].failure(ErrorCode.STORAGE_ERROR, "Delivery failed")
        now = datetime.now(UTC)
        return Result[Notification].success(
            Notification(
                NotificationId(uuid4()), recipient_id, event_type, message,
                NotificationChannel.CONSOLE, now, NotificationStatus.SENT, now,
            )
        )


def register(users, name):
    result = users.register_reader(
        ProfileData(name, f"{name}@example.org"), Credentials(name, "demo-password")
    )
    assert result.is_success and result.data is not None
    return ActorContext(result.data, Role.READER)


@pytest.fixture
def env():
    clock = FakeClock()
    librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
    users = InMemoryUser(
        owner=(ProfileData("Владелец", "owner@example.org"), Credentials("owner", "demo-password"))
    )
    reader = register(users, "reader")
    other_reader = register(users, "other")
    catalog = InMemoryCatalog()
    book = catalog.add_book(librarian, BookData("Книга", "Автор")).data
    assert book is not None
    inventory = InMemoryInventory(catalog, clock=clock)
    notification = RecordingNotification()
    reservations = InMemoryReservation(
        catalog=catalog, users=users, inventory_reader=inventory,
        inventory_allocation=inventory, notification=notification,
        inventory_transaction=inventory.transaction, clock=clock,
    )
    loans = InMemoryLoan(
        users=users, inventory_reader=inventory, inventory_allocation=inventory,
        reservation_lookup=reservations, reservation_lifecycle=reservations,
        notification=notification, reservation_transaction=reservations.transaction,
        clock=clock,
    )
    return SimpleNamespace(
        clock=clock, librarian=librarian, users=users, reader=reader,
        other_reader=other_reader, book=book, inventory=inventory,
        reservations=reservations, loans=loans, notification=notification,
    )


def add_copy(env, number="INV-001"):
    result = env.inventory.add_copy(env.librarian, env.book.book_id, number, "Полка 1")
    assert result.is_success and result.data is not None
    return result.data


def reserve(env, reader=None):
    reader = reader or env.reader
    result = env.reservations.create_reservation(reader, env.book.book_id)
    assert result.is_success and result.data is not None
    return result.data


def issue(env, copy):
    result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.is_success and result.data is not None
    return result.data


def get_reservation(env, reservation):
    result = env.reservations.get_reservation(env.librarian, reservation.reservation_id)
    assert result.is_success and result.data is not None
    return result.data


def test_direct_issue_and_audit(env):
    copy = add_copy(env)
    loan = issue(env, copy)
    assert loan.reservation_id is None and loan.status is LoanStatus.ACTIVE
    assert loan.reader_id == env.reader.user_id and loan.copy_id == copy.copy_id
    assert loan.issued_by == env.librarian.user_id and loan.issued_at == env.clock.now
    assert loan.returned_by is None and loan.returned_at is None
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN
    assert env.loans.get_loan(env.reader, loan.loan_id).data == loan
    assert env.notification.events[-1][:2] == (env.reader.user_id, NotificationEventType.BOOK_ISSUED)


def test_issue_by_own_reservation(env):
    copy = add_copy(env)
    reservation = reserve(env)
    loan = issue(env, copy)
    assert loan.reservation_id == reservation.reservation_id
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN
    assert env.inventory.get_copy(copy.copy_id).hold_id is None
    assert get_reservation(env, reservation).status is ReservationStatus.COMPLETED
    assert env.reservations.find_active_by_copy(copy.copy_id) is None


def test_cannot_issue_copy_reserved_by_another_reader(env):
    copy = add_copy(env)
    reservation = reserve(env, env.other_reader)
    result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.error_code is ErrorCode.RESERVED_BY_ANOTHER_READER
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert get_reservation(env, reservation) == reservation
    assert env.loans.list_loans(env.librarian, LoanFilters()).data == []


def test_direct_issue_denied_when_reader_has_own_reservation(env):
    first = add_copy(env)
    available = add_copy(env, "INV-002")
    reservation = reserve(env)
    assert reservation.copy_id == first.copy_id
    result = env.loans.issue_book(env.librarian, env.reader.user_id, available.copy_id)
    assert result.error_code is ErrorCode.EXISTING_RESERVATION
    assert env.inventory.get_copy(available.copy_id).status is CopyStatus.AVAILABLE
    assert get_reservation(env, reservation) == reservation


def test_expired_copy_can_be_issued_directly(env):
    copy = add_copy(env)
    reservation = reserve(env, env.other_reader)
    env.clock.now += timedelta(hours=72)
    loan = issue(env, copy)
    assert loan.reservation_id is None
    assert get_reservation(env, reservation).status is ReservationStatus.EXPIRED
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN
    assert [event[1] for event in env.notification.events] == [
        NotificationEventType.RESERVATION_CREATED, NotificationEventType.RESERVATION_EXPIRED,
        NotificationEventType.BOOK_ISSUED,
    ]


def test_unavailable_missing_and_invalid_copy(env):
    copy = add_copy(env)
    assert env.inventory.withdraw_copy(env.librarian, copy.copy_id).is_success
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, copy.copy_id
    ).error_code is ErrorCode.COPY_UNAVAILABLE
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, CopyId(uuid4())
    ).error_code is ErrorCode.COPY_NOT_FOUND
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, "bad"
    ).error_code is ErrorCode.INVALID_COPY_ID


def test_reader_must_be_enabled_and_active_to_issue(env):
    copy = add_copy(env)
    owner = ActorContext(env.users.activate_emergency_access(timedelta(minutes=1)), Role.SUPER_ADMIN)
    assert env.loans.issue_book(
        env.librarian, UserId(uuid4()), copy.copy_id
    ).error_code is ErrorCode.READER_NOT_FOUND
    assert env.users.set_reader_status(owner, env.reader.user_id, ReaderStatus.BLOCKED).is_success
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, copy.copy_id
    ).error_code is ErrorCode.READER_INACTIVE
    assert env.users.set_account_status(owner, env.reader.user_id, AccountStatus.DISABLED).is_success
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, copy.copy_id
    ).error_code is ErrorCode.ACCOUNT_DISABLED
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE


def test_expiration_preserved_if_new_issue_is_denied(env):
    copy = add_copy(env)
    reservation = reserve(env)
    owner = ActorContext(env.users.activate_emergency_access(timedelta(minutes=1)), Role.SUPER_ADMIN)
    assert env.users.set_reader_status(owner, env.reader.user_id, ReaderStatus.BLOCKED).is_success
    env.clock.now += timedelta(hours=72)
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, copy.copy_id
    ).error_code is ErrorCode.READER_INACTIVE
    assert get_reservation(env, reservation).status is ReservationStatus.EXPIRED
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE


def test_return_preserves_audit_and_emits_availability_event(env):
    copy = add_copy(env)
    loan = issue(env, copy)
    env.inventory.drain_available_events()
    env.clock.now += timedelta(days=1)
    other_librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
    result = env.loans.return_book(other_librarian, loan.loan_id)
    assert result.is_success and result.data is not None
    returned = result.data
    assert returned.status is LoanStatus.RETURNED
    assert returned.issued_by == env.librarian.user_id and returned.issued_at == loan.issued_at
    assert returned.returned_by == other_librarian.user_id and returned.returned_at == env.clock.now
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
    assert env.notification.events[-1][:2] == (env.reader.user_id, NotificationEventType.BOOK_RETURNED)
    events = env.inventory.drain_available_events()
    assert len(events) == 1 and events[0].book_id == env.book.book_id


def test_blocked_and_disabled_reader_can_return(env):
    copy = add_copy(env)
    loan = issue(env, copy)
    owner = ActorContext(env.users.activate_emergency_access(timedelta(minutes=1)), Role.SUPER_ADMIN)
    assert env.users.set_reader_status(owner, env.reader.user_id, ReaderStatus.BLOCKED).is_success
    assert env.users.set_account_status(owner, env.reader.user_id, AccountStatus.DISABLED).is_success
    assert env.loans.return_book(env.librarian, loan.loan_id).is_success
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE


def test_repeat_issue_and_return_do_not_overwrite_history(env):
    copy = add_copy(env)
    first = issue(env, copy)
    assert env.loans.issue_book(
        env.librarian, env.reader.user_id, copy.copy_id
    ).error_code is ErrorCode.COPY_UNAVAILABLE
    returned = env.loans.return_book(env.librarian, first.loan_id).data
    assert returned is not None
    assert env.loans.return_book(
        env.librarian, first.loan_id
    ).error_code is ErrorCode.LOAN_NOT_ACTIVE
    assert env.loans.get_loan(env.reader, first.loan_id).data == returned
    second = issue(env, copy)
    assert second.loan_id != first.loan_id
    assert len(env.loans.list_loans(env.reader, LoanFilters()).data) == 2


def test_roles_ownership_filters_and_invalid_loan_id(env):
    copy = add_copy(env)
    assert env.loans.issue_book(
        env.reader, env.reader.user_id, copy.copy_id
    ).error_code is ErrorCode.ACCESS_DENIED
    loan = issue(env, copy)
    assert env.loans.return_book(env.reader, loan.loan_id).error_code is ErrorCode.ACCESS_DENIED
    assert env.loans.get_loan(env.other_reader, loan.loan_id).error_code is ErrorCode.ACCESS_DENIED
    assert env.loans.list_loans(env.other_reader, LoanFilters()).data == []
    assert env.loans.list_loans(
        env.librarian, LoanFilters(reader_id=env.reader.user_id, copy_id=copy.copy_id, status=LoanStatus.ACTIVE)
    ).data == [loan]
    assert env.loans.list_loans(env.librarian, LoanFilters(status=LoanStatus.RETURNED)).data == []
    assert env.loans.list_loans(env.librarian, LoanFilters(status="bad")).error_code is ErrorCode.INVALID_FILTERS
    assert env.loans.get_loan(env.reader, LoanId(uuid4())).error_code is ErrorCode.LOAN_NOT_FOUND
    assert env.loans.return_book(env.librarian, "bad").error_code is ErrorCode.INVALID_LOAN_ID


def test_completion_failure_rolls_back_all_components(env):
    copy = add_copy(env)
    reservation = reserve(env)
    original = env.reservations.complete_reservation

    def fail_after_completion(reservation_id):
        assert original(reservation_id).is_success
        return Result[None].failure(ErrorCode.STORAGE_ERROR, "Simulated storage error")

    with patch.object(env.reservations, "complete_reservation", side_effect=fail_after_completion):
        result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert env.inventory.get_copy(copy.copy_id).hold_id == reservation.hold_id
    assert get_reservation(env, reservation) == reservation
    assert env.loans.list_loans(env.librarian, LoanFilters()).data == []
    assert len(env.notification.events) == 1


def test_issue_failure_rolls_back_inventory(env):
    copy = add_copy(env)
    original = env.inventory.issue_copy

    def fail_after_issue(copy_id, hold_id=None):
        assert original(copy_id, hold_id).is_success
        return Result[None].failure(ErrorCode.STORAGE_ERROR, "Simulated storage error")

    with patch.object(env.inventory, "issue_copy", side_effect=fail_after_issue):
        result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
    assert env.loans.list_loans(env.librarian, LoanFilters()).data == []
    assert env.notification.events == []


def test_return_failure_rolls_back_inventory_and_loan(env):
    copy = add_copy(env)
    loan = issue(env, copy)
    env.inventory.drain_available_events()
    original = env.inventory.return_copy

    def fail_after_return(copy_id):
        assert original(copy_id).is_success
        return Result[None].failure(ErrorCode.STORAGE_ERROR, "Simulated storage error")

    with patch.object(env.inventory, "return_copy", side_effect=fail_after_return):
        result = env.loans.return_book(env.librarian, loan.loan_id)
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN
    assert env.loans.get_loan(env.reader, loan.loan_id).data == loan
    assert env.inventory.drain_available_events() == []
    assert len(env.notification.events) == 1


def test_expiration_during_issue_rolls_back(env):
    copy = add_copy(env)
    reservation = reserve(env)
    original = env.inventory.issue_copy

    def issue_at_expiration(copy_id, hold_id=None):
        result = original(copy_id, hold_id)
        env.clock.now = reservation.expires_at
        return result

    with patch.object(env.inventory, "issue_copy", side_effect=issue_at_expiration):
        result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.error_code is ErrorCode.RESERVATION_EXPIRED
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert get_reservation(env, reservation) == reservation
    assert env.loans.list_loans(env.librarian, LoanFilters()).data == []
    assert issue(env, copy).reservation_id is None


def test_notification_failure_does_not_cancel_issue_or_return(env):
    copy = add_copy(env)
    env.notification.fail = True
    loan = issue(env, copy)
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN
    returned = env.loans.return_book(env.librarian, loan.loan_id)
    assert returned.is_success
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE


def test_concurrent_issue_of_same_copy(env):
    copy = add_copy(env)
    barrier = Barrier(2)

    def concurrent_issue(reader):
        barrier.wait()
        return env.loans.issue_book(env.librarian, reader.user_id, copy.copy_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(concurrent_issue, [env.reader, env.other_reader]))
    assert sum(result.is_success for result in results) == 1
    assert sum(result.error_code is ErrorCode.COPY_UNAVAILABLE for result in results) == 1
    assert len(env.loans.list_loans(env.librarian, LoanFilters()).data) == 1
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN


def test_held_copy_without_reservation_is_not_issued(env):
    copy = add_copy(env)
    # Имитируем нарушение согласованности при вызове Inventory в обход Reservation.
    hold = env.inventory.reserve_copy(env.book.book_id, env.reader.user_id)
    assert hold.is_success
    result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.error_code is ErrorCode.STATE_CONFLICT
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert env.loans.list_loans(env.librarian, LoanFilters()).data == []


def test_commit_failure_rolls_back_loan_record(env):
    copy = add_copy(env)
    reservation = reserve(env)

    @contextmanager
    def failing_transaction():
        with env.reservations.transaction():
            yield
            raise RuntimeError("Simulated commit failure")

    with patch.object(env.loans, "_reservation_transaction", failing_transaction):
        result = env.loans.issue_book(env.librarian, env.reader.user_id, copy.copy_id)
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert env.inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert get_reservation(env, reservation) == reservation
    assert env.loans.list_loans(env.librarian, LoanFilters()).data == []
    assert len(env.notification.events) == 1
