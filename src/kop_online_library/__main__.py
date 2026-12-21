"""Точка входа консольного приложения."""

import argparse
import sys

from .application.config import AppConfig
from .application.demo import DemoError, run_demo
from .components.catalog.service import CatalogStorageError


def main(argv: list[str] | None = None) -> int:
    defaults = AppConfig()
    parser = argparse.ArgumentParser(
        prog="kop-online-library",
        description="Демонстрация компонентной архитектуры онлайн-библиотеки",
    )
    parser.add_argument(
        "--catalog",
        choices=("memory", "sqlite"),
        default=defaults.catalog_provider,
        help="Реализация каталога",
    )
    parser.add_argument(
        "--notification",
        choices=("console", "file"),
        default=defaults.notification_provider,
        help="Реализация канала уведомлений",
    )
    parser.add_argument(
        "--catalog-db",
        default=str(defaults.catalog_database),
        help="Путь к базе SQLite",
    )
    parser.add_argument(
        "--notification-file",
        default=str(defaults.notification_file),
        help="Путь к файлу уведомлений",
    )
    args = parser.parse_args(argv)

    try:
        config = AppConfig(
            catalog_provider=args.catalog,
            notification_provider=args.notification,
            catalog_database=args.catalog_db,
            notification_file=args.notification_file,
        )
        run_demo(config)
    except (DemoError, CatalogStorageError, ValueError, OSError) as error:
        print(f"Ошибка демонстрации: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
