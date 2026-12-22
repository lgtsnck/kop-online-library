"""Декларативная регистрация компонентов и управление их жизненными циклами."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from dependency_injector import containers, providers

from ..components.authentication.in_memory import InMemoryAuthentication
from ..components.catalog.in_memory import InMemoryCatalog
from ..components.catalog.sqlite import SQLiteCatalog
from ..components.favorites.in_memory import InMemoryFavorites
from ..components.inventory.in_memory import InMemoryInventory
from ..components.loan.in_memory import InMemoryLoan
from ..components.notification.console import ConsoleNotification
from ..components.notification.file import FileNotification
from ..components.reservation.in_memory import InMemoryReservation
from ..components.user.in_memory import InMemoryUser
from ..components.user.models import Credentials, ProfileData
from .book_available import BookAvailableHandler
from .config import AppConfig
from .facade import LibraryFacade


def utc_now() -> datetime:
    return datetime.now(UTC)


@contextmanager
def _open_sqlite_catalog(database: str | Path) -> Iterator[SQLiteCatalog]:
    """Открывает каталог SQLite и гарантирует закрытие соединения."""
    if str(database) == ":memory:":
        catalog = SQLiteCatalog(":memory:")
    else:
        path = Path(database)
        path.parent.mkdir(parents=True, exist_ok=True)
        catalog = SQLiteCatalog(path)

    try:
        yield catalog
    finally:
        catalog.close()


def _build_file_notification(
    path: str | Path, clock: Callable[[], datetime],
) -> FileNotification:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    return FileNotification(target, clock=clock)


class ApplicationContainer(containers.DeclarativeContainer):
    """Описывает граф объектов одного приложения онлайн-библиотеки."""

    # Объектные провайдеры передают значения без их вызова или копирования.
    config = providers.Dependency(instance_of=AppConfig)
    owner = providers.Object(None)
    clock = providers.Object(utc_now)
    console_stream = providers.Object(None)

    # Selector разрешает только выбранную реализацию. Resource управляет
    # временем жизни открытого соединения с базой данных.
    memory_catalog = providers.Singleton(InMemoryCatalog)
    sqlite_catalog = providers.Resource(
        _open_sqlite_catalog, database=config.provided.catalog_database,
    )
    catalog = providers.Selector(
        config.provided.catalog_provider,
        memory=memory_catalog,
        sqlite=sqlite_catalog,
    )

    console_notification = providers.Singleton(
        ConsoleNotification, stream=console_stream, clock=clock,
    )
    file_notification = providers.Singleton(
        _build_file_notification, path=config.provided.notification_file, clock=clock,
    )
    notification = providers.Selector(
        config.provided.notification_provider,
        console=console_notification,
        file=file_notification,
    )

    # Предметное состояние общее для всех потребителей в одном контейнере.
    users = providers.Singleton(InMemoryUser, owner=owner)
    authentication = providers.Singleton(
        InMemoryAuthentication,
        credential_reader=users,
        user_directory=users,
        session_ttl=config.provided.session_ttl,
        clock=clock,
    )
    inventory = providers.Singleton(InMemoryInventory, catalog=catalog, clock=clock)
    reservations = providers.Singleton(
        InMemoryReservation,
        catalog=catalog,
        users=users,
        inventory_reader=inventory,
        inventory_allocation=inventory,
        notification=notification,
        # Передаём связанные методы без их предварительного вызова.
        inventory_transaction=inventory.provided.transaction,
        reservation_ttl=config.provided.reservation_ttl,
        clock=clock,
    )
    loans = providers.Singleton(
        InMemoryLoan,
        users=users,
        inventory_reader=inventory,
        inventory_allocation=inventory,
        reservation_lookup=reservations,
        reservation_lifecycle=reservations,
        notification=notification,
        reservation_transaction=reservations.provided.transaction,
        clock=clock,
    )
    favorites = providers.Singleton(InMemoryFavorites, catalog=catalog, clock=clock)
    availability_handler = providers.Singleton(
        BookAvailableHandler,
        catalog=catalog,
        favorites=favorites,
        users=users,
        notification=notification,
        drain_events=inventory.provided.drain_available_events,
    )

    # Фасад не владеет предметным состоянием. Каждый запрос провайдера
    # создаёт новый фасад над теми же экземплярами компонентов.
    facade = providers.Factory(
        LibraryFacade,
        inventory_reader=inventory,
        inventory_manager=inventory,
        reservations=reservations,
        reservation_lifecycle=reservations,
        loans=loans,
        loan_reader=loans,
        process_available=availability_handler.provided.process_pending,
    )


def create_container(
    config: AppConfig | None = None,
    *,
    owner: tuple[ProfileData, Credentials] | None = None,
    clock: Callable[[], datetime] = utc_now,
    console_stream: TextIO | None = None,
) -> ApplicationContainer:
    """Создаёт изолированный контейнер для одного запуска приложения."""
    config = config if config is not None else AppConfig()
    if not isinstance(config, AppConfig):
        raise TypeError("Expected AppConfig")

    return ApplicationContainer(
        config=providers.Object(config),
        owner=providers.Object(owner),
        clock=providers.Object(clock),
        console_stream=providers.Object(console_stream),
    )
