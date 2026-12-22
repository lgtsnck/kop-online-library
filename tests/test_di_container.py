"""Проверки графа зависимостей, жизненных циклов и освобождения ресурсов."""

from io import StringIO
from unittest.mock import Mock
from uuid import uuid4

import pytest
from dependency_injector import providers

from kop_online_library.application import composition
from kop_online_library.application.composition import build_application
from kop_online_library.application.config import AppConfig
from kop_online_library.application.container import create_container
from kop_online_library.common.identifiers import BookId, UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.interfaces import CatalogReader
from kop_online_library.components.catalog.models import Book, BookData, BookFilters
from kop_online_library.components.catalog.service import CatalogStorageError
from kop_online_library.components.catalog.sqlite import SQLiteCatalog
from kop_online_library.components.notification.console import ConsoleNotification


SINGLETON_COMPONENTS = (
    "catalog", "users", "authentication", "inventory", "reservations",
    "loans", "favorites", "notification", "availability_handler",
)


def test_singletons_reuse_instances_in_one_container():
    container = create_container()
    try:
        for name in SINGLETON_COMPONENTS:
            provider = getattr(container, name)
            assert provider() is provider(), name
    finally:
        container.shutdown_resources()


def test_separate_containers_do_not_share_instances():
    first = create_container()
    second = create_container()
    try:
        for name in SINGLETON_COMPONENTS:
            assert getattr(first, name)() is not getattr(second, name)(), name
    finally:
        first.shutdown_resources()
        second.shutdown_resources()


def test_factory_returns_distinct_facades_with_shared_inventory():
    with StringIO() as stream:
        container = create_container(console_stream=stream)
        try:
            first = container.facade()
            second = container.facade()
            assert first is not second

            librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
            book = container.catalog().add_book(
                librarian, BookData("Тестовая книга", "Автор")
            ).data
            assert book is not None
            outcome = first.add_copy(librarian, book.book_id, "INV-001", "Полка 1")
            assert outcome.result.is_success and outcome.result.data is not None

            # Второй экземпляр фасада видит изменения первого в общем фонде.
            assert second.get_copy(outcome.result.data.copy_id) == outcome.result.data
            assert second.get_available_count(book.book_id) == 1
            assert container.inventory().get_available_count(book.book_id) == 1
        finally:
            container.shutdown_resources()


def test_container_can_override_catalog_with_mock():
    container = create_container()
    book = Book(BookId(uuid4()), BookData("Тестовая книга", "Автор"))
    catalog = Mock(spec=CatalogReader)
    catalog.get_book.return_value = book
    try:
        # Подменяем зависимость до первого создания потребителя Singleton.
        with container.catalog.override(providers.Object(catalog)):
            librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
            result = container.inventory().add_copy(
                librarian, book.book_id, "INV-001", "Полка 1"
            )
            assert result.is_success
            catalog.get_book.assert_called_once_with(book.book_id)
    finally:
        container.shutdown_resources()


def test_selector_does_not_initialize_unused_providers(tmp_path):
    config = AppConfig(
        catalog_database=tmp_path / "database" / "catalog.sqlite3",
        notification_file=tmp_path / "journal" / "notifications.jsonl",
    )
    container = create_container(config)
    try:
        assert isinstance(container.catalog(), InMemoryCatalog)
        assert isinstance(container.notification(), ConsoleNotification)
        assert not container.sqlite_catalog.initialized
        assert not config.catalog_database.parent.exists()
        assert not config.notification_file.parent.exists()
    finally:
        container.shutdown_resources()


def test_sqlite_resource_reuses_instance_and_closes_on_shutdown(tmp_path):
    container = create_container(AppConfig(
        catalog_provider="sqlite", catalog_database=tmp_path / "catalog.sqlite3",
    ))
    try:
        catalog = container.catalog()
        assert isinstance(catalog, SQLiteCatalog)
        assert catalog is container.catalog()
        assert container.sqlite_catalog.initialized
        assert catalog.search_books("", BookFilters()) == []
    finally:
        container.shutdown_resources()

    assert not container.sqlite_catalog.initialized
    with pytest.raises(CatalogStorageError):
        catalog.search_books("", BookFilters())


def test_application_close_releases_sqlite_and_is_idempotent(tmp_path):
    config = AppConfig(
        catalog_provider="sqlite", catalog_database=tmp_path / "catalog.sqlite3",
    )
    with build_application(config) as app:
        catalog = app.catalog
        assert catalog.search_books("", BookFilters()) == []

    app.close()
    with pytest.raises(CatalogStorageError):
        catalog.search_books("", BookFilters())


def test_failed_application_build_releases_opened_resource(tmp_path, monkeypatch):
    container = create_container(AppConfig(
        catalog_provider="sqlite", catalog_database=tmp_path / "catalog.sqlite3",
    ))
    opened = []

    def fail_users():
        # Каталог уже создан при разрешении первого провайдера композиционного корня.
        assert container.sqlite_catalog.initialized
        opened.append(container.catalog())
        raise RuntimeError("Ошибка сборки")

    container.users.override(providers.Callable(fail_users))
    monkeypatch.setattr(composition, "create_container", lambda *args, **kwargs: container)
    try:
        with pytest.raises(RuntimeError, match="Ошибка сборки"):
            composition.build_application()
        assert len(opened) == 1
        assert not container.sqlite_catalog.initialized
        with pytest.raises(CatalogStorageError):
            opened[0].search_books("", BookFilters())
    finally:
        container.shutdown_resources()
