"""Конфигурация выбора реализаций компонентов."""

from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
import tomllib
from typing import Literal, Self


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

    @classmethod
    def from_toml(cls, path: str | Path) -> Self:
        """Загружает внешние настройки и проверяет их до создания компонентов."""
        with Path(path).open("rb") as stream:
            data = tomllib.load(stream)

        text_keys = (
            "catalog_provider", "catalog_database",
            "notification_provider", "notification_file",
        )
        duration_keys = {
            "session_ttl_seconds": "session_ttl",
            "reservation_ttl_seconds": "reservation_ttl",
        }
        unknown = set(data) - set(text_keys) - set(duration_keys)
        if unknown:
            raise ValueError(f"Unknown configuration keys: {', '.join(sorted(unknown))}")

        values = {}
        for key in text_keys:
            if key not in data:
                continue
            value = data[key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{key} must be a non-empty string")
            values[key] = value

        for key, field in duration_keys.items():
            if key not in data:
                continue
            value = data[key]
            # Логические значения TOML не считаются целыми числами.
            if type(value) is not int or value <= 0:
                raise ValueError(f"{key} must be a positive integer")
            try:
                values[field] = timedelta(seconds=value)
            except OverflowError as error:
                raise ValueError(f"{key} is too large") from error

        # Отсутствующие параметры получают значения по умолчанию.
        # Конструктор применяет прежние правила проверки конфигурации.
        return cls(**values)

    @staticmethod
    def _validate_path(value: str | Path, name: str) -> None:
        if not isinstance(value, (str, Path)) or not str(value).strip():
            raise ValueError(f"{name} path is required")
