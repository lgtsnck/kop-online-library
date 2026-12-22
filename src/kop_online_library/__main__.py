"""Точка входа консольного приложения."""

import argparse
from dataclasses import replace
from pathlib import Path
import sys

from .application.config import AppConfig
from .application.demo import DemoError, run_demo
from .components.catalog.service import CatalogStorageError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="kop-online-library",
        description="Демонстрация компонентной архитектуры онлайн-библиотеки",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Путь к внешнему файлу настроек TOML",
    )
    parser.add_argument(
        "--catalog",
        choices=("memory", "sqlite"),
        help="Реализация каталога",
    )
    parser.add_argument(
        "--notification",
        choices=("console", "file"),
        help="Реализация канала уведомлений",
    )
    parser.add_argument(
        "--catalog-db",
        help="Путь к базе SQLite",
    )
    parser.add_argument(
        "--notification-file",
        help="Путь к файлу уведомлений",
    )
    args = parser.parse_args(argv)

    try:
        # Сначала загружаем внешний файл или используем стандартные настройки.
        config = AppConfig.from_toml(args.config) if args.config is not None else AppConfig()

        # Явно переданные параметры командной строки имеют наивысший приоритет.
        overrides = {
            "catalog_provider": args.catalog,
            "notification_provider": args.notification,
            "catalog_database": args.catalog_db,
            "notification_file": args.notification_file,
        }
        config = replace(config, **{
            key: value for key, value in overrides.items() if value is not None
        })
        run_demo(config)
    except (DemoError, CatalogStorageError, ValueError, OSError) as error:
        print(f"Ошибка демонстрации: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
