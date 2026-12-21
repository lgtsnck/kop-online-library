"""Проверки учёта фонда, переходов состояний и локальных транзакций."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import BookId, CopyId, HoldId, UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.models import BookData
from kop_online_library.components.inventory.in_memory import InMemoryInventory
from kop_online_library.components.inventory.models import CopyStatus


@pytest.fixture
def librarian():
    return ActorContext(UserId(uuid4()), Role.LIBRARIAN)


@pytest.fixture
def catalog(librarian):
    catalog = InMemoryCatalog()
    assert catalog.add_book(librarian, BookData("Книга", "Автор")).is_success
    return catalog


@pytest.fixture
def book_id(catalog):
    from kop_online_library.components.catalog.models import BookFilters
    return catalog.search_books("", BookFilters())[0].book_id


@pytest.fixture
def inventory(catalog):
    return InMemoryInventory(catalog)


def add_copy(inventory, librarian, book_id, number="INV-001"):
    result = inventory.add_copy(librarian, book_id, number, "Полка 1")
    assert result.is_success and result.data is not None
    return result.data


def test_add_copy_and_read(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    assert copy.status is CopyStatus.AVAILABLE
    assert copy.hold_id is None
    assert inventory.get_copy(copy.copy_id) == copy
    assert inventory.list_copies(book_id) == [copy]
    assert inventory.list_available_copies(book_id) == [copy]
    assert inventory.get_available_count(book_id) == 1


def test_unknown_book_and_duplicate_inventory_number(inventory, librarian, book_id):
    assert inventory.add_copy(
        librarian, BookId(uuid4()), "INV-001", "Полка"
    ).error_code is ErrorCode.BOOK_NOT_FOUND
    first = add_copy(inventory, librarian, book_id)
    assert inventory.add_copy(
        librarian, book_id, " inv-001 ", "Полка 2"
    ).error_code is ErrorCode.DUPLICATE_INVENTORY_NUMBER
    assert inventory.list_copies(book_id) == [first]


def test_reader_cannot_change_inventory(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    reader = ActorContext(UserId(uuid4()), Role.READER)
    assert inventory.add_copy(
        reader, book_id, "INV-002", "Полка"
    ).error_code is ErrorCode.ACCESS_DENIED
    assert inventory.update_location(
        reader, copy.copy_id, "Полка 2"
    ).error_code is ErrorCode.ACCESS_DENIED
    assert inventory.withdraw_copy(reader, copy.copy_id).error_code is ErrorCode.ACCESS_DENIED
    assert inventory.get_copy(copy.copy_id) == copy


def test_location_change_preserves_state(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    assert inventory.update_location(librarian, copy.copy_id, "Полка 8").is_success
    updated = inventory.get_copy(copy.copy_id)
    assert updated.location == "Полка 8"
    assert updated.status is CopyStatus.AVAILABLE
    assert updated.copy_id == copy.copy_id
    assert copy.location == "Полка 1"


def test_reserve_and_release(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    hold = inventory.reserve_copy(book_id, UserId(uuid4())).data
    assert hold is not None and hold.copy_id == copy.copy_id
    held = inventory.get_copy(copy.copy_id)
    assert held.status is CopyStatus.HELD and held.hold_id == hold.hold_id
    assert inventory.get_available_count(book_id) == 0
    assert inventory.release_copy(hold.hold_id).is_success
    released = inventory.get_copy(copy.copy_id)
    assert released.status is CopyStatus.AVAILABLE and released.hold_id is None
    assert inventory.release_copy(hold.hold_id).error_code is ErrorCode.HOLD_NOT_FOUND


def test_reserved_copy_requires_matching_hold(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    hold = inventory.reserve_copy(book_id, UserId(uuid4())).data
    assert hold is not None
    before = inventory.get_copy(copy.copy_id)
    assert inventory.issue_copy(copy.copy_id).error_code is ErrorCode.HOLD_MISMATCH
    assert inventory.issue_copy(
        copy.copy_id, HoldId(uuid4())
    ).error_code is ErrorCode.HOLD_MISMATCH
    assert inventory.get_copy(copy.copy_id) == before
    assert inventory.issue_copy(copy.copy_id, hold.hold_id).is_success
    issued = inventory.get_copy(copy.copy_id)
    assert issued.status is CopyStatus.ON_LOAN and issued.hold_id is None
    assert inventory.release_copy(hold.hold_id).error_code is ErrorCode.HOLD_NOT_FOUND
    assert inventory.return_copy(copy.copy_id).is_success
    assert inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE


def test_direct_issue_and_invalid_repeated_transitions(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    assert inventory.return_copy(copy.copy_id).error_code is ErrorCode.INVALID_STATE_TRANSITION
    assert inventory.issue_copy(copy.copy_id, HoldId(uuid4())).error_code is ErrorCode.HOLD_MISMATCH
    assert inventory.issue_copy(copy.copy_id).is_success
    assert inventory.issue_copy(copy.copy_id).error_code is ErrorCode.INVALID_STATE_TRANSITION
    assert inventory.withdraw_copy(
        librarian, copy.copy_id
    ).error_code is ErrorCode.INVALID_STATE_TRANSITION
    assert inventory.return_copy(copy.copy_id).is_success
    assert inventory.return_copy(copy.copy_id).error_code is ErrorCode.INVALID_STATE_TRANSITION


def test_withdraw_preserves_history(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    hold = inventory.reserve_copy(book_id, UserId(uuid4())).data
    assert hold is not None
    assert inventory.withdraw_copy(
        librarian, copy.copy_id
    ).error_code is ErrorCode.INVALID_STATE_TRANSITION
    assert inventory.release_copy(hold.hold_id).is_success
    assert inventory.withdraw_copy(librarian, copy.copy_id).is_success
    assert inventory.list_copies(book_id)[0].status is CopyStatus.WITHDRAWN
    assert inventory.get_available_count(book_id) == 0
    assert inventory.issue_copy(copy.copy_id).error_code is ErrorCode.INVALID_STATE_TRANSITION
    assert inventory.reserve_copy(
        book_id, UserId(uuid4())
    ).error_code is ErrorCode.NO_AVAILABLE_COPIES


def test_unknown_and_malformed_identifiers(inventory, librarian, book_id):
    assert inventory.get_copy(CopyId(uuid4())) is None
    assert inventory.issue_copy(CopyId(uuid4())).error_code is ErrorCode.COPY_NOT_FOUND
    assert inventory.reserve_copy(book_id, "invalid").error_code is ErrorCode.INVALID_USER_ID
    assert inventory.add_copy(
        librarian, book_id, "", "Полка"
    ).error_code is ErrorCode.INVALID_COPY_DATA


def test_only_one_reader_reserves_last_copy(inventory, librarian, book_id):
    add_copy(inventory, librarian, book_id)
    barrier = Barrier(2)

    def reserve(reader_id):
        barrier.wait()
        return inventory.reserve_copy(book_id, reader_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, [UserId(uuid4()), UserId(uuid4())]))
    assert sum(result.is_success for result in results) == 1
    assert sum(
        result.error_code is ErrorCode.NO_AVAILABLE_COPIES for result in results
    ) == 1
    assert inventory.get_available_count(book_id) == 0


def test_availability_event_only_on_zero_to_positive(inventory, librarian, book_id):
    first = add_copy(inventory, librarian, book_id)
    second = add_copy(inventory, librarian, book_id, "INV-002")
    events = inventory.drain_available_events()
    assert len(events) == 1 and events[0].book_id == book_id
    assert events[0].available_count == 1
    assert inventory.issue_copy(first.copy_id).is_success
    assert inventory.issue_copy(second.copy_id).is_success
    assert inventory.drain_available_events() == []
    assert inventory.return_copy(first.copy_id).is_success
    events = inventory.drain_available_events()
    assert len(events) == 1 and events[0].available_count == 1


def test_rollback_restores_copy_and_suppresses_events(inventory, librarian, book_id):
    copy = add_copy(inventory, librarian, book_id)
    inventory.drain_available_events()
    try:
        with inventory.transaction():
            hold = inventory.reserve_copy(book_id, UserId(uuid4()))
            assert hold.is_success
            raise RuntimeError("Simulated rollback")
    except RuntimeError as error:
        assert str(error) == "Simulated rollback"
    else:
        raise AssertionError("Expected rollback")
    assert inventory.get_copy(copy.copy_id) == copy
    assert inventory.get_available_count(book_id) == 1
    assert inventory.drain_available_events() == []


def test_net_availability_and_uncommitted_events(inventory, librarian, book_id):
    with inventory.transaction():
        add_copy(inventory, librarian, book_id)
        assert inventory.reserve_copy(book_id, UserId(uuid4())).is_success
        try:
            inventory.drain_available_events()
        except RuntimeError:
            pass
        else:
            raise AssertionError("Publishing before commit must fail")
    assert inventory.get_available_count(book_id) == 0
    assert inventory.drain_available_events() == []


def test_catalog_failure_does_not_create_copy(librarian, book_id):
    class BrokenCatalog:
        def get_book(self, book_id):
            raise RuntimeError("Storage unavailable")

    inventory = InMemoryInventory(BrokenCatalog())
    result = inventory.add_copy(librarian, book_id, "INV-001", "Полка")
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert inventory.list_copies(book_id) == []
    assert inventory.drain_available_events() == []
