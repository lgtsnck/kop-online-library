"""Проверки персональных списков, идемпотентности и поиска получателей."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import BookId, UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.models import BookData
from kop_online_library.components.catalog.service import CatalogStorageError
from kop_online_library.components.favorites.in_memory import InMemoryFavorites
from kop_online_library.components.inventory.in_memory import InMemoryInventory
from kop_online_library.components.user.in_memory import InMemoryUser
from kop_online_library.components.user.models import Credentials, ProfileData, ReaderStatus


@dataclass
class FakeClock:
    now: datetime = datetime(2026, 12, 21, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def librarian():
    return ActorContext(UserId(uuid4()), Role.LIBRARIAN)


@pytest.fixture
def reader():
    return ActorContext(UserId(uuid4()), Role.READER)


@pytest.fixture
def other_reader():
    return ActorContext(UserId(uuid4()), Role.READER)


@pytest.fixture
def catalog():
    return InMemoryCatalog()


@pytest.fixture
def book_id(catalog, librarian):
    result = catalog.add_book(librarian, BookData("Книга", "Автор"))
    assert result.is_success and result.data is not None
    return result.data.book_id


@pytest.fixture
def favorites(catalog, clock):
    return InMemoryFavorites(catalog, clock=clock)


def test_empty_favorites(favorites, reader, book_id):
    assert favorites.list_favorites(reader).data == []
    result = favorites.is_favorite(reader, book_id)
    assert result.is_success and result.data is False
    assert favorites.find_readers_by_book(book_id) == []


def test_add_book_without_copies(favorites, catalog, reader, book_id):
    inventory = InMemoryInventory(catalog)
    assert inventory.get_available_count(book_id) == 0
    assert inventory.list_copies(book_id) == []
    assert favorites.add_favorite(reader, book_id).is_success
    assert favorites.is_favorite(reader, book_id).data is True
    assert favorites.list_favorites(reader).data == [book_id]
    assert inventory.list_copies(book_id) == []


def test_repeat_add_preserves_single_record_and_order(
    favorites, catalog, librarian, reader, book_id, clock
):
    another = catalog.add_book(librarian, BookData("Другая книга", "Автор")).data
    assert another is not None
    assert favorites.add_favorite(reader, book_id).is_success
    clock.now += timedelta(hours=1)
    assert favorites.add_favorite(reader, another.book_id).is_success
    clock.now += timedelta(hours=1)
    assert favorites.add_favorite(reader, book_id).is_success
    assert favorites.list_favorites(reader).data == [book_id, another.book_id]
    assert favorites.find_readers_by_book(book_id) == [reader.user_id]


def test_remove_is_idempotent(favorites, reader, book_id):
    assert favorites.remove_favorite(reader, book_id).is_success
    assert favorites.add_favorite(reader, book_id).is_success
    assert favorites.remove_favorite(reader, book_id).is_success
    assert favorites.remove_favorite(reader, book_id).is_success
    assert favorites.is_favorite(reader, book_id).data is False
    assert favorites.list_favorites(reader).data == []
    assert favorites.find_readers_by_book(book_id) == []


def test_isolation_of_personal_lists(favorites, reader, other_reader, book_id):
    assert favorites.add_favorite(reader, book_id).is_success
    assert favorites.is_favorite(other_reader, book_id).data is False
    assert favorites.list_favorites(other_reader).data == []
    assert favorites.remove_favorite(other_reader, book_id).is_success
    assert favorites.is_favorite(reader, book_id).data is True
    assert favorites.add_favorite(other_reader, book_id).is_success
    assert favorites.remove_favorite(reader, book_id).is_success
    assert favorites.is_favorite(other_reader, book_id).data is True
    assert favorites.find_readers_by_book(book_id) == [other_reader.user_id]


def test_lookup_returns_only_interested_readers(
    favorites, catalog, librarian, reader, other_reader, book_id
):
    another = catalog.add_book(librarian, BookData("Другая книга", "Автор")).data
    assert another is not None
    third = ActorContext(UserId(uuid4()), Role.READER)
    assert favorites.add_favorite(reader, book_id).is_success
    assert favorites.add_favorite(other_reader, book_id).is_success
    assert favorites.add_favorite(third, another.book_id).is_success
    assert set(favorites.find_readers_by_book(book_id)) == {reader.user_id, other_reader.user_id}
    assert favorites.find_readers_by_book(another.book_id) == [third.user_id]


def test_inventory_state_changes_do_not_remove_favorite(
    favorites, catalog, librarian, reader, book_id
):
    inventory = InMemoryInventory(catalog)
    assert favorites.add_favorite(reader, book_id).is_success
    result = inventory.add_copy(librarian, book_id, "INV-001", "Полка 1")
    assert result.is_success and result.data is not None
    copy = result.data
    hold = inventory.reserve_copy(book_id, reader.user_id).data
    assert hold is not None
    assert favorites.is_favorite(reader, book_id).data is True
    assert inventory.issue_copy(copy.copy_id, hold.hold_id).is_success
    assert favorites.is_favorite(reader, book_id).data is True
    assert inventory.return_copy(copy.copy_id).is_success
    assert inventory.withdraw_copy(librarian, copy.copy_id).is_success
    assert inventory.get_available_count(book_id) == 0
    assert favorites.list_favorites(reader).data == [book_id]


def test_missing_catalog_record(favorites, reader):
    missing = BookId(uuid4())
    result = favorites.add_favorite(reader, missing)
    assert result.error_code is ErrorCode.BOOK_NOT_FOUND
    assert favorites.list_favorites(reader).data == []
    assert favorites.is_favorite(reader, missing).data is False
    assert favorites.remove_favorite(reader, missing).is_success


def test_catalog_failure_does_not_change_favorites(favorites, catalog, reader, book_id):
    with patch.object(catalog, "get_book", side_effect=CatalogStorageError("Storage unavailable")):
        result = favorites.add_favorite(reader, book_id)
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert favorites.list_favorites(reader).data == []
    assert favorites.find_readers_by_book(book_id) == []


def test_existing_entry_does_not_depend_on_catalog(favorites, catalog, reader, book_id):
    assert favorites.add_favorite(reader, book_id).is_success
    with patch.object(catalog, "get_book", side_effect=CatalogStorageError("Storage unavailable")):
        assert favorites.add_favorite(reader, book_id).is_success
        assert favorites.list_favorites(reader).data == [book_id]
        assert favorites.is_favorite(reader, book_id).data is True
        assert favorites.remove_favorite(reader, book_id).is_success
    assert favorites.list_favorites(reader).data == []


def test_roles_and_invalid_context(favorites, reader, book_id):
    for role in (Role.LIBRARIAN, Role.ADMIN, Role.SUPER_ADMIN):
        actor = ActorContext(reader.user_id, role)
        assert favorites.add_favorite(actor, book_id).error_code is ErrorCode.ACCESS_DENIED
        assert favorites.remove_favorite(actor, book_id).error_code is ErrorCode.ACCESS_DENIED
        assert favorites.list_favorites(actor).error_code is ErrorCode.ACCESS_DENIED
        assert favorites.is_favorite(actor, book_id).error_code is ErrorCode.ACCESS_DENIED
    assert favorites.add_favorite(None, book_id).error_code is ErrorCode.UNAUTHORIZED
    assert favorites.list_favorites(None).error_code is ErrorCode.UNAUTHORIZED
    assert favorites.list_favorites(reader).data == []


def test_invalid_book_id(favorites, reader):
    assert favorites.add_favorite(reader, "bad").error_code is ErrorCode.INVALID_BOOK_ID
    assert favorites.remove_favorite(reader, "bad").error_code is ErrorCode.INVALID_BOOK_ID
    assert favorites.is_favorite(reader, "bad").error_code is ErrorCode.INVALID_BOOK_ID
    try:
        favorites.find_readers_by_book("bad")
    except ValueError:
        pass
    else:
        raise AssertionError("Invalid book ID must raise ValueError")


def test_blocked_reader_can_use_favorites(favorites, book_id):
    users = InMemoryUser(
        owner=(ProfileData("Владелец", "owner@example.org"), Credentials("owner", "demo-password"))
    )
    result = users.register_reader(
        ProfileData("Читатель", "reader@example.org"), Credentials("reader", "demo-password")
    )
    assert result.is_success and result.data is not None
    actor = ActorContext(result.data, Role.READER)
    owner = ActorContext(users.activate_emergency_access(timedelta(minutes=1)), Role.SUPER_ADMIN)
    assert users.set_reader_status(owner, actor.user_id, ReaderStatus.BLOCKED).is_success
    assert favorites.add_favorite(actor, book_id).is_success
    assert favorites.list_favorites(actor).data == [book_id]
    assert favorites.remove_favorite(actor, book_id).is_success


def test_returned_lists_do_not_expose_internal_storage(favorites, reader, book_id):
    assert favorites.add_favorite(reader, book_id).is_success
    books = favorites.list_favorites(reader).data
    assert books is not None
    books.clear()
    readers = favorites.find_readers_by_book(book_id)
    readers.clear()
    assert favorites.list_favorites(reader).data == [book_id]
    assert favorites.find_readers_by_book(book_id) == [reader.user_id]


def test_concurrent_add_is_idempotent(favorites, reader, book_id):
    barrier = Barrier(2)

    def add(_):
        barrier.wait()
        return favorites.add_favorite(reader, book_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(add, range(2)))
    assert all(result.is_success for result in results)
    assert favorites.list_favorites(reader).data == [book_id]
    assert favorites.find_readers_by_book(book_id) == [reader.user_id]
