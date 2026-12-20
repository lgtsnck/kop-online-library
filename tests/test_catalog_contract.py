"""Единые тесты контрактов для обеих реализаций каталога."""

from contextlib import closing
from dataclasses import FrozenInstanceError, replace
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import BookId, UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.interfaces import CatalogReader
from kop_online_library.components.catalog.models import BookData, BookFilters
from kop_online_library.components.catalog.service import CatalogStorageError
from kop_online_library.components.catalog.sqlite import SQLiteCatalog


@pytest.fixture
def librarian():
    return ActorContext(UserId(uuid4()), Role.LIBRARIAN)


@pytest.fixture
def book_data():
    return BookData(
        title="Мастер и Маргарита",
        author="Михаил Булгаков",
        isbn="978-1-234-56789-0",
        publisher="Издательство",
        publication_year=1967,
        genre="Роман",
        description="Библиографическая запись",
    )


@pytest.fixture(params=["memory", "sqlite"])
def catalog(request, tmp_path):
    if request.param == "memory":
        yield InMemoryCatalog()
    else:
        with closing(SQLiteCatalog(tmp_path / "catalog.sqlite3")) as instance:
            yield instance


def read_title(reader: CatalogReader, book_id: BookId) -> str | None:
    """Пример потребителя, не зависящего от конкретной реализации."""
    book = reader.get_book(book_id)
    return book.data.title if book is not None else None


def test_add_and_read_through_contract(catalog, librarian, book_data):
    result = catalog.add_book(librarian, book_data)

    assert result.is_success
    assert result.data is not None
    assert result.data.data == book_data
    assert catalog.get_book(result.data.book_id) == result.data
    assert read_title(catalog, result.data.book_id) == book_data.title


def test_missing_book_and_empty_search(catalog):
    assert catalog.get_book(BookId(uuid4())) is None
    assert catalog.search_books("", BookFilters()) == []


def test_identifiers_unique_even_with_same_isbn(catalog, librarian, book_data):
    first = catalog.add_book(librarian, book_data)
    second = catalog.add_book(librarian, book_data)

    assert first.is_success and second.is_success
    assert first.data is not None and second.data is not None
    assert first.data.book_id != second.data.book_id
    assert len(catalog.search_books(book_data.isbn, BookFilters())) == 2


def test_update_preserves_id_and_previous_snapshot(catalog, librarian, book_data):
    original = catalog.add_book(librarian, book_data).data
    assert original is not None
    new_data = replace(book_data, title="Новое название")

    result = catalog.update_book(librarian, original.book_id, new_data)

    assert result.is_success and result.data is not None
    assert result.data.book_id == original.book_id
    assert result.data.data == new_data
    assert original.data == book_data
    assert catalog.get_book(original.book_id) == result.data
    assert len(catalog.search_books("", BookFilters())) == 1

    with pytest.raises(FrozenInstanceError):
        original.data.title = "Изменение в обход каталога"


@pytest.mark.parametrize("role", [Role.READER, Role.ADMIN, Role.SUPER_ADMIN])
def test_non_librarian_cannot_modify(catalog, librarian, book_data, role):
    actor = ActorContext(UserId(uuid4()), role)
    original = catalog.add_book(librarian, book_data).data
    assert original is not None

    created = catalog.add_book(actor, book_data)
    updated = catalog.update_book(
        actor, original.book_id, replace(book_data, title="Другой заголовок")
    )

    assert created.error_code == ErrorCode.ACCESS_DENIED
    assert updated.error_code == ErrorCode.ACCESS_DENIED
    assert catalog.search_books("", BookFilters()) == [original]


@pytest.mark.parametrize(
    "changes",
    [
        {"title": ""},
        {"title": "   "},
        {"author": ""},
        {"isbn": " "},
        {"publisher": ""},
        {"publication_year": 0},
        {"publication_year": True},
        {"genre": ""},
    ],
)
def test_invalid_metadata_does_not_change_storage(
    catalog, librarian, book_data, changes
):
    original = catalog.add_book(librarian, book_data).data
    assert original is not None
    invalid_data = replace(book_data, **changes)

    created = catalog.add_book(librarian, invalid_data)
    updated = catalog.update_book(librarian, original.book_id, invalid_data)

    assert created.error_code == ErrorCode.INVALID_BOOK_DATA
    assert updated.error_code == ErrorCode.INVALID_BOOK_DATA
    assert catalog.search_books("", BookFilters()) == [original]


def test_missing_actor_cannot_modify(catalog, librarian, book_data):
    original = catalog.add_book(librarian, book_data).data
    assert original is not None

    assert catalog.add_book(None, book_data).error_code == ErrorCode.UNAUTHORIZED
    assert catalog.update_book(
        None, original.book_id, book_data
    ).error_code == ErrorCode.UNAUTHORIZED
    assert catalog.search_books("", BookFilters()) == [original]


def test_book_without_optional_metadata(catalog, librarian):
    data = BookData(title="Название", author="Автор")
    result = catalog.add_book(librarian, data)

    assert result.is_success
    assert result.data is not None
    assert catalog.get_book(result.data.book_id) == result.data


def test_update_missing_book(catalog, librarian, book_data):
    result = catalog.update_book(librarian, BookId(uuid4()), book_data)

    assert result.error_code == ErrorCode.BOOK_NOT_FOUND
    assert catalog.search_books("", BookFilters()) == []


def test_invalid_id(catalog, librarian, book_data):
    invalid_id = "not-a-uuid"  # Намеренно нарушает структурный контракт.

    with pytest.raises(ValueError, match="InvalidBookId"):
        catalog.get_book(invalid_id)

    result = catalog.update_book(librarian, invalid_id, book_data)
    assert result.error_code == ErrorCode.INVALID_BOOK_ID
    assert catalog.search_books("", BookFilters()) == []


def test_search_case_insensitive_and_combined_filters(catalog, librarian, book_data):
    first = catalog.add_book(librarian, book_data).data
    second = catalog.add_book(
        librarian,
        BookData(title="Белая гвардия", author="Михаил Булгаков", genre="Роман"),
    ).data
    assert first is not None and second is not None

    assert catalog.search_books("  МАСТЕР ", BookFilters()) == [first]
    assert catalog.search_books("БУЛГАКОВ", BookFilters()) == [second, first]
    assert catalog.search_books(
        "", BookFilters(genre="РОМАН", publication_year=1967)
    ) == [first]
    assert catalog.search_books(book_data.isbn, BookFilters()) == [first]
    assert catalog.search_books("нет совпадений", BookFilters()) == []


def test_invalid_filters(catalog):
    with pytest.raises(ValueError, match="InvalidFilters"):
        catalog.search_books("", BookFilters(publication_year=0))
    with pytest.raises(ValueError, match="InvalidFilters"):
        catalog.search_books("", BookFilters(author=" "))


def test_sqlite_persists_books_after_reopening(tmp_path, librarian, book_data):
    database = tmp_path / "catalog.sqlite3"

    with closing(SQLiteCatalog(database)) as catalog:
        result = catalog.add_book(librarian, book_data)
        assert result.is_success and result.data is not None
        book = result.data

    with closing(SQLiteCatalog(database)) as catalog:
        assert catalog.get_book(book.book_id) == book


def test_sqlite_storage_failure_is_not_missing_data(tmp_path, librarian, book_data):
    catalog = SQLiteCatalog(tmp_path / "catalog.sqlite3")
    result = catalog.add_book(librarian, book_data)
    assert result.is_success and result.data is not None
    catalog.close()

    with pytest.raises(CatalogStorageError):
        catalog.get_book(result.data.book_id)
    with pytest.raises(CatalogStorageError):
        catalog.search_books("", BookFilters())

    assert catalog.add_book(librarian, book_data).error_code == ErrorCode.STORAGE_ERROR
    assert catalog.update_book(
        librarian, result.data.book_id, book_data
    ).error_code == ErrorCode.STORAGE_ERROR
