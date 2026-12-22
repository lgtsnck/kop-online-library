"""Композиционный корень и управление временем жизни приложения."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from datetime import datetime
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
from .container import create_container, utc_now
from .facade import LibraryFacade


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


def build_application(
    config: AppConfig | None = None,
    *,
    owner: tuple[ProfileData, Credentials] | None = None,
    clock: Callable[[], datetime] = utc_now,
    console_stream: TextIO | None = None,
) -> LibraryApplication:
    """Разрешает зависимости в контейнере и собирает приложение."""
    container = create_container(
        config, owner=owner, clock=clock, console_stream=console_stream,
    )

    with ExitStack() as resources:
        # Регистрируем освобождение ресурсов до создания компонентов.
        # При исключении во время сборки открытый каталог также закрывается.
        resources.callback(container.shutdown_resources)

        # Разрешаем только нужные провайдеры, не инициализируя все ресурсы.
        return LibraryApplication(
            catalog=container.catalog(),
            users=container.users(),
            authentication=container.authentication(),
            inventory=container.inventory(),
            reservations=container.reservations(),
            loans=container.loans(),
            favorites=container.favorites(),
            notification=container.notification(),
            availability_handler=container.availability_handler(),
            facade=container.facade(),
            # Передаём владение ресурсами собранному приложению.
            _resources=resources.pop_all(),
        )
