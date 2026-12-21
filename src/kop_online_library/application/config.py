"""Конфигурация выбора реализаций компонентов."""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal


type CatalogProvider = Literal["memory", "sqlite"]
type NotificationProvider = Literal["console", "file"]


@dataclass(frozen=True, slots=True)
class AppConfig:
    catalog_provider: CatalogProvider = "memory"
    notification_provider: NotificationProvider = "console"
    catalog_database: str | Path = Path("runtime/catalog.sqlite3")
    notification_file: str | Path = Path("runtime/notifications.jsonl")
    session_ttl: timedelta = timedelta(hours=1)
    reservation_ttl: timedelta = timedelta(hours=72)

    def __post_init__(self) -> None:
        if self.catalog_provider not in ("memory", "sqlite"):
            raise ValueError(f"Unknown catalog provider: {self.catalog_provider}")
        if self.notification_provider not in ("console", "file"):
            raise ValueError(f"Unknown notification provider: {self.notification_provider}")

        if not isinstance(self.session_ttl, timedelta) or self.session_ttl <= timedelta(0):
            raise ValueError("Session lifetime must be positive")
        if (
            not isinstance(self.reservation_ttl, timedelta)
            or self.reservation_ttl <= timedelta(0)
        ):
            raise ValueError("Reservation lifetime must be positive")

        # Проверяем пути только для выбранных файловых реализаций.
        if self.catalog_provider == "sqlite":
            self._validate_path(self.catalog_database, "Catalog database")
        if self.notification_provider == "file":
            self._validate_path(self.notification_file, "Notification file")

        if (
            self.catalog_provider == "sqlite"
            and self.notification_provider == "file"
            and str(self.catalog_database) != ":memory:"
            and Path(self.catalog_database).resolve() == Path(self.notification_file).resolve()
        ):
            raise ValueError("Catalog database and notification file must be different")

    @staticmethod
    def _validate_path(value: str | Path, name: str) -> None:
        if not isinstance(value, (str, Path)) or not str(value).strip():
            raise ValueError(f"{name} path is required")
