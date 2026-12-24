"""Проверки подключения вынесенных компонентов из установленных пакетов."""

from importlib.metadata import distribution
from pathlib import Path

import kop_library_common
import kop_library_notification
from kop_library_common.errors import ErrorCode as PackageErrorCode
from kop_library_common.identifiers import UserId as PackageUserId
from kop_library_common.result import Result as PackageResult
from kop_library_notification.interfaces import CONTRACT_VERSION

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import UserId
from kop_online_library.common.result import Result


def test_common_types_are_shared() -> None:
    # Старые пути импорта возвращают именно те же объекты, а не копии классов.
    assert ErrorCode is PackageErrorCode
    assert UserId is PackageUserId
    assert Result is PackageResult


def test_installed_wheel_distributions() -> None:
    for name, module in (
        ("kop-library-common", kop_library_common),
        ("kop-library-notification", kop_library_notification),
    ):
        installed = distribution(name)
        assert installed.version == "1.0.0"
        package_file = installed.locate_file(f"{module.__name__}/__init__.py")
        assert Path(module.__file__).resolve() == Path(package_file).resolve()
    assert CONTRACT_VERSION == "1.0.0"
