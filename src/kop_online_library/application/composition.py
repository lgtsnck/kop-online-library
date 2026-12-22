"""Единая точка создания компонентов и внедрения зависимостей."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self, TextIO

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


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class LibraryApplication:
    """Собранные экземпляры компонентов и принадлежащие им ресурсы."""

    catalog: InMemoryCatalog | SQLiteCatalog
    users: InMemoryUser
    authentication: InMemoryAuthentication
    inventory: InMemoryInventory
    reservations: InMemoryReservation
    loans: InMemoryLoan
    favorites: InMemoryFavorites
    notification: ConsoleNotification | FileNotification
    availability_handler: BookAvailableHandler
    facade: LibraryFacade
    _resources: ExitStack = field(repr=False, compare=False)

    def close(self) -> None:
        """Освобождает ресурсы приложения. Повторный вызов безопасен."""
        self._resources.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()


def _build_catalog(
    config: AppConfig, resources: ExitStack
) -> InMemoryCatalog | SQLiteCatalog:
    if config.catalog_provider == "memory":
        return InMemoryCatalog()

    database = config.catalog_database
    if str(database) == ":memory:":
        catalog = SQLiteCatalog(":memory:")
    else:
        path = Path(database)
        path.parent.mkdir(parents=True, exist_ok=True)
        catalog = SQLiteCatalog(path)

    # Ресурс закрывается и при неудачной сборке последующих компонентов.
    resources.callback(catalog.close)
    return catalog


def _build_notification(
    config: AppConfig,
    clock: Callable[[], datetime],
    console_stream: TextIO | None,
) -> ConsoleNotification | FileNotification:
    if config.notification_provider == "console":
        return ConsoleNotification(stream=console_stream, clock=clock)

    path = Path(config.notification_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    return FileNotification(path, clock=clock)


def build_application(
    config: AppConfig | None = None,
    *,
    owner: tuple[ProfileData, Credentials] | None = None,
    clock: Callable[[], datetime] = _utc_now,
    console_stream: TextIO | None = None,
) -> LibraryApplication:
    """Создаёт по одному экземпляру каждого из восьми компонентов."""
    config = config if config is not None else AppConfig()
    if not isinstance(config, AppConfig):
        raise TypeError("Expected AppConfig")

    with ExitStack() as resources:
        catalog = _build_catalog(config, resources)
        notification = _build_notification(config, clock, console_stream)
        users = InMemoryUser(owner=owner)

        authentication = InMemoryAuthentication(
            credential_reader=users,
            user_directory=users,
            session_ttl=config.session_ttl,
            clock=clock,
        )
        inventory = InMemoryInventory(catalog=catalog, clock=clock)
        reservations = InMemoryReservation(
            catalog=catalog,
            users=users,
            inventory_reader=inventory,
            inventory_allocation=inventory,
            notification=notification,
            inventory_transaction=inventory.transaction,
            reservation_ttl=config.reservation_ttl,
            clock=clock,
        )
        loans = InMemoryLoan(
            users=users,
            inventory_reader=inventory,
            inventory_allocation=inventory,
            reservation_lookup=reservations,
            reservation_lifecycle=reservations,
            notification=notification,
            reservation_transaction=reservations.transaction,
            clock=clock,
        )
        favorites = InMemoryFavorites(catalog=catalog, clock=clock)
        availability_handler = BookAvailableHandler(
            catalog=catalog,
            favorites=favorites,
            users=users,
            notification=notification,
            drain_events=inventory.drain_available_events,
        )

        facade = LibraryFacade(
            inventory_reader=inventory,
            inventory_manager=inventory,
            reservations=reservations,
            reservation_lifecycle=reservations,
            loans=loans,
            loan_reader=loans,
            process_available=availability_handler.process_pending,
        )

        # Передаём владение ресурсами собранному приложению.
        return LibraryApplication(
            catalog=catalog,
            users=users,
            authentication=authentication,
            inventory=inventory,
            reservations=reservations,
            loans=loans,
            favorites=favorites,
            notification=notification,
            availability_handler=availability_handler,
            facade=facade,
            _resources=resources.pop_all(),
        )
