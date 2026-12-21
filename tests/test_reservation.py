"""Проверки бронирования, истечения и согласованности с фондом."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import BookId, NotificationId, UserId
from kop_online_library.common.result import Result
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.models import BookData
from kop_online_library.components.inventory.in_memory import InMemoryInventory
from kop_online_library.components.inventory.models import CopyStatus
from kop_online_library.components.notification.models import (
    Notification, NotificationChannel, NotificationEventType, NotificationStatus,
)
from kop_online_library.components.reservation.in_memory import InMemoryReservation
from kop_online_library.components.reservation.models import ReservationFilters, ReservationStatus
from kop_online_library.components.user.in_memory import InMemoryUser
from kop_online_library.components.user.models import Credentials, ProfileData, ReaderStatus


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


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def librarian():
    return ActorContext(UserId(uuid4()), Role.LIBRARIAN)


@pytest.fixture
def catalog(librarian):
    return InMemoryCatalog()


@pytest.fixture
def book(catalog, librarian):
    result = catalog.add_book(librarian, BookData("Книга", "Автор"))
    assert result.is_success and result.data is not None
    return result.data


@pytest.fixture
def inventory(catalog, clock):
    return InMemoryInventory(catalog, clock=clock)


@pytest.fixture
def users():
    return InMemoryUser(
        owner=(ProfileData("Владелец", "owner@example.org"), Credentials("owner", "demo-password"))
    )


def register(users, username):
    result = users.register_reader(
        ProfileData(username, f"{username}@example.org"), Credentials(username, "demo-password")
    )
    assert result.is_success and result.data is not None
    return ActorContext(result.data, Role.READER)


@pytest.fixture
def reader(users):
    return register(users, "reader")


@pytest.fixture
def other_reader(users):
    return register(users, "other")


@pytest.fixture
def notification():
    return RecordingNotification()


@pytest.fixture
def reservations(catalog, users, inventory, notification, clock):
    return InMemoryReservation(
        catalog=catalog,
        users=users,
        inventory_reader=inventory,
        inventory_allocation=inventory,
        notification=notification,
        inventory_transaction=inventory.transaction,
        clock=clock,
    )


def add_copy(inventory, librarian, book, number="INV-001"):
    result = inventory.add_copy(librarian, book.book_id, number, "Полка 1")
    assert result.is_success and result.data is not None
    return result.data


def create(reservations, reader, book):
    result = reservations.create_reservation(reader, book.book_id)
    assert result.is_success and result.data is not None
    return result.data


def test_creation_and_hold_are_consistent(
    reservations, inventory, librarian, reader, book, notification, clock
):
    copy = add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    held = inventory.get_copy(copy.copy_id)
    assert reservation.copy_id == copy.copy_id
    assert held.status is CopyStatus.HELD and held.hold_id == reservation.hold_id
    assert reservation.status is ReservationStatus.ACTIVE
    assert reservation.expires_at == clock.now + timedelta(hours=72)
    assert reservations.find_active_by_copy(copy.copy_id) == reservation
    assert reservations.find_active_by_reader_book(reader.user_id, book.book_id) == reservation
    assert notification.events[0][:2] == (reader.user_id, NotificationEventType.RESERVATION_CREATED)


def test_duplicate_and_no_available_copies(
    reservations, inventory, librarian, reader, other_reader, book
):
    add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    assert reservations.create_reservation(reader, book.book_id).error_code is ErrorCode.ALREADY_RESERVED
    assert reservations.create_reservation(
        other_reader, book.book_id
    ).error_code is ErrorCode.NO_AVAILABLE_COPIES
    assert reservations.list_reservations(reader, ReservationFilters()).data == [reservation]


def test_access_and_ownership(reservations, inventory, librarian, reader, other_reader, book):
    add_copy(inventory, librarian, book)
    assert reservations.create_reservation(librarian, book.book_id).error_code is ErrorCode.ACCESS_DENIED
    reservation = create(reservations, reader, book)
    assert reservations.get_reservation(
        other_reader, reservation.reservation_id
    ).error_code is ErrorCode.ACCESS_DENIED
    assert reservations.cancel_reservation(
        other_reader, reservation.reservation_id
    ).error_code is ErrorCode.ACCESS_DENIED
    assert reservations.list_reservations(other_reader, ReservationFilters()).data == []
    assert reservations.list_reservations(librarian, ReservationFilters()).data == [reservation]


def test_cancel_releases_hold_and_preserves_history(
    reservations, inventory, librarian, reader, book, notification
):
    copy = add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    assert reservations.cancel_reservation(reader, reservation.reservation_id).is_success
    saved = reservations.get_reservation(reader, reservation.reservation_id).data
    assert saved.status is ReservationStatus.CANCELLED and saved.closed_at is not None
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
    assert reservations.cancel_reservation(
        reader, reservation.reservation_id
    ).error_code is ErrorCode.RESERVATION_NOT_ACTIVE
    assert notification.events[-1][1] is NotificationEventType.RESERVATION_CANCELLED


def test_expiration_at_boundary(
    reservations, inventory, librarian, reader, book, clock, notification
):
    copy = add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    clock.now += timedelta(hours=72)
    assert reservations.find_active_by_copy(copy.copy_id) is None
    assert reservations.get_reservation(reader, reservation.reservation_id).data.status is ReservationStatus.ACTIVE
    assert reservations.cancel_reservation(
        reader, reservation.reservation_id
    ).error_code is ErrorCode.RESERVATION_EXPIRED
    assert reservations.expire_reservations([book.book_id]).data == 1
    assert reservations.expire_reservations([book.book_id]).data == 0
    assert reservations.get_reservation(reader, reservation.reservation_id).data.status is ReservationStatus.EXPIRED
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
    assert notification.events[-1][1] is NotificationEventType.RESERVATION_EXPIRED


def test_lazy_expiration_is_not_rolled_back_when_new_reservation_fails(
    reservations, inventory, librarian, reader, book, clock, users
):
    copy = add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    owner = ActorContext(users.activate_emergency_access(timedelta(minutes=1)), Role.SUPER_ADMIN)
    assert users.set_reader_status(owner, reader.user_id, ReaderStatus.BLOCKED).is_success
    clock.now += timedelta(hours=72)
    result = reservations.create_reservation(reader, book.book_id)
    assert result.error_code is ErrorCode.READER_INACTIVE
    assert reservations.get_reservation(reader, reservation.reservation_id).data.status is ReservationStatus.EXPIRED
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE


def test_notification_failure_does_not_cancel_reservation(
    reservations, inventory, librarian, reader, book, notification
):
    copy = add_copy(inventory, librarian, book)
    notification.fail = True
    reservation = create(reservations, reader, book)
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert reservations.get_reservation(reader, reservation.reservation_id).is_success


def test_failed_hold_verification_rolls_back_both_components(
    reservations, inventory, librarian, reader, book, notification
):
    copy = add_copy(inventory, librarian, book)
    with patch.object(inventory, "get_copy", return_value=None):
        result = reservations.create_reservation(reader, book.book_id)
    assert result.error_code is ErrorCode.STATE_CONFLICT
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
    assert reservations.list_reservations(reader, ReservationFilters()).data == []
    assert notification.events == []


def test_concurrent_reservations_of_last_copy(
    reservations, inventory, librarian, reader, other_reader, book
):
    add_copy(inventory, librarian, book)
    barrier = Barrier(2)

    def reserve(actor):
        barrier.wait()
        return reservations.create_reservation(actor, book.book_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, [reader, other_reader]))
    assert sum(result.is_success for result in results) == 1
    assert sum(result.error_code is ErrorCode.NO_AVAILABLE_COPIES for result in results) == 1
    assert len(reservations.list_reservations(librarian, ReservationFilters()).data) == 1


def test_complete_requires_shared_transaction(
    reservations, inventory, librarian, reader, book
):
    copy = add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    assert reservations.complete_reservation(
        reservation.reservation_id
    ).error_code is ErrorCode.STATE_CONFLICT
    with reservations.transaction():
        assert inventory.issue_copy(copy.copy_id, reservation.hold_id).is_success
        assert reservations.complete_reservation(reservation.reservation_id).is_success
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN
    assert reservations.get_reservation(
        reader, reservation.reservation_id
    ).data.status is ReservationStatus.COMPLETED
    assert reservations.find_active_by_copy(copy.copy_id) is None


def test_rollback_of_issue_and_completion(
    reservations, inventory, librarian, reader, book
):
    copy = add_copy(inventory, librarian, book)
    reservation = create(reservations, reader, book)
    try:
        with reservations.transaction():
            assert inventory.issue_copy(copy.copy_id, reservation.hold_id).is_success
            assert reservations.complete_reservation(reservation.reservation_id).is_success
            raise RuntimeError("Simulated rollback")
    except RuntimeError as error:
        assert str(error) == "Simulated rollback"
    else:
        raise AssertionError("Expected rollback")
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.HELD
    assert inventory.get_copy(copy.copy_id).hold_id == reservation.hold_id
    assert reservations.get_reservation(reader, reservation.reservation_id).data == reservation


def test_expiration_can_be_scoped(
    reservations, inventory, catalog, librarian, reader, book, clock
):
    other = catalog.add_book(librarian, BookData("Другая книга", "Автор")).data
    assert other is not None
    add_copy(inventory, librarian, book)
    add_copy(inventory, librarian, other, "INV-002")
    first = create(reservations, reader, book)
    second = create(reservations, reader, other)
    clock.now += timedelta(hours=72)
    assert reservations.expire_reservations([book.book_id]).data == 1
    assert reservations.get_reservation(reader, first.reservation_id).data.status is ReservationStatus.EXPIRED
    assert reservations.get_reservation(reader, second.reservation_id).data.status is ReservationStatus.ACTIVE
    assert inventory.get_available_count(other.book_id) == 0
    assert reservations.expire_reservations().data == 1


def test_missing_book_and_reader(reservations, inventory, librarian, reader, book):
    add_copy(inventory, librarian, book)
    assert reservations.create_reservation(
        reader, BookId(uuid4())
    ).error_code is ErrorCode.BOOK_NOT_FOUND
    missing = ActorContext(UserId(uuid4()), Role.READER)
    assert reservations.create_reservation(missing, book.book_id).error_code is ErrorCode.READER_NOT_FOUND
    assert inventory.get_available_count(book.book_id) == 1
