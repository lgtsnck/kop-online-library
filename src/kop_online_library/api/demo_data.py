"""Начальное наполнение онлайн-библиотеки для локальной демонстрации."""

from datetime import timedelta
from secrets import token_urlsafe

from ..application.composition import LibraryApplication
from ..common.result import Result
from ..common.security import ActorContext, Role
from ..components.catalog.models import BookData
from ..components.user.models import Credentials, ProfileData


# Описания книг и количество экземпляров используются только при
# начальном наполнении. Все изменения выполняют предметные компоненты.
DEMO_BOOKS: tuple[tuple[BookData, int], ...] = (
    (BookData(
        "Совершенный код", "Стив Макконнелл", genre="Разработка ПО",
        description="Практические принципы создания и улучшения программного кода.",
    ), 3),
    (BookData(
        "Чистая архитектура", "Роберт Мартин", genre="Архитектура ПО",
        description="Организация границ системы и зависимостей между её частями.",
    ), 0),
    (BookData(
        "Рефакторинг", "Мартин Фаулер", genre="Разработка ПО",
        description="Изменение структуры программы с сохранением её поведения.",
    ), 2),
    (BookData(
        "Паттерны объектно-ориентированного проектирования",
        "Эрих Гамма и соавторы", genre="Архитектура ПО",
        description="Повторно используемые подходы к проектированию программ.",
    ), 1),
    (BookData(
        "Прагматичный программист", "Эндрю Хант, Дэвид Томас",
        genre="Разработка ПО",
        description="Подходы к повседневной работе разработчика и качеству ПО.",
    ), 0),
    (BookData(
        "Грокаем алгоритмы", "Адитья Бхаргава", genre="Алгоритмы",
        description="Знакомство с алгоритмами и структурами данных.",
    ), 2),
)


def demo_identity(username: str, name: str) -> tuple[ProfileData, Credentials]:
    """Создаёт временные реквизиты, которые не передаются клиенту."""
    return (
        ProfileData(name, f"{username}@example.org"),
        Credentials(username, token_urlsafe(24)),
    )


def _require_success(result: Result, operation: str) -> None:
    if not result.is_success:
        raise RuntimeError(f"{operation}: {result.error_code}")


def _require_data[T](result: Result[T], operation: str) -> T:
    _require_success(result, operation)
    if result.data is None:
        raise RuntimeError(f"{operation}: отсутствуют данные результата")
    return result.data


def _login(
    library: LibraryApplication, credentials: Credentials,
) -> ActorContext:
    token = _require_data(library.authentication.login(credentials), "Вход")
    return _require_data(
        library.authentication.validate_session(token), "Проверка сессии",
    )


def seed_demo(
    library: LibraryApplication, owner_credentials: Credentials,
) -> ActorContext:
    """Регистрирует демонстрационных пользователей, книги и экземпляры."""
    admin_profile, admin_credentials = demo_identity("web-admin", "Администратор")
    staff_profile, staff_credentials = demo_identity("web-staff", "Библиотекарь")
    reader_profile, reader_credentials = demo_identity("web-reader", "Читатель")

    # Аварийный доступ владельца требуется только для создания администратора.
    library.users.activate_emergency_access(timedelta(minutes=5))
    try:
        owner = _login(library, owner_credentials)
        _require_success(library.users.create_employee(
            owner, admin_profile, admin_credentials, Role.ADMIN,
        ), "Создание администратора")
    finally:
        library.users.deactivate_emergency_access()

    admin = _login(library, admin_credentials)
    _require_success(library.users.create_employee(
        admin, staff_profile, staff_credentials, Role.LIBRARIAN,
    ), "Создание библиотекаря")
    librarian = _login(library, staff_credentials)

    _require_success(library.users.register_reader(
        reader_profile, reader_credentials,
    ), "Регистрация читателя")
    reader = _login(library, reader_credentials)

    for index, (data, count) in enumerate(DEMO_BOOKS, start=1):
        book = _require_data(
            library.catalog.add_book(librarian, data), "Добавление книги",
        )
        for copy_index in range(1, count + 1):
            # Фасад также обрабатывает подтверждённые события доступности.
            outcome = library.facade.add_copy(
                librarian, book.book_id,
                f"WEB-{index:02d}-{copy_index:02d}", f"Стеллаж {index}",
            )
            _require_success(outcome.result, "Регистрация экземпляра")
    return reader
