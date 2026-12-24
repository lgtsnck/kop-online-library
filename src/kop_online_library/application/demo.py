"""Демонстрационный сценарий совместной работы компонентов библиотеки."""

from collections import Counter
from dataclasses import dataclass
from datetime import timedelta
from secrets import token_urlsafe
import sys
from typing import TextIO

from ..common.errors import ErrorCode
from ..common.result import Result
from ..common.security import ActorContext, Role
from ..components.catalog.models import Book, BookData, BookFilters
from ..components.inventory.models import BookCopy, CopyStatus
from ..components.loan.models import Loan, LoanFilters, LoanStatus
from kop_library_notification.models import (
    Notification, NotificationEventType, NotificationStatus,
)
from ..components.reservation.models import Reservation, ReservationStatus
from ..components.user.models import Credentials, ProfileData, ReaderStatus
from .book_available import BookAvailableReport
from .composition import LibraryApplication, build_application
from .config import AppConfig


class DemoError(RuntimeError):
    """Нарушение ожидаемого результата демонстрации."""


@dataclass(frozen=True, slots=True)
class DemoSummary:
    """Итоговые данные сценария для последующей автоматизированной проверки."""

    book: Book
    copy: BookCopy
    reservation: Reservation
    loan: Loan
    available_count: int
    notifications: tuple[Notification, ...]
    availability_reports: tuple[BookAvailableReport, ...]


def _require_success(result: Result, operation: str) -> None:
    if not result.is_success:
        raise DemoError(f"{operation}: {result.error_code} ({result.error_message})")


def _require_data[T](result: Result[T], operation: str) -> T:
    _require_success(result, operation)
    if result.data is None:
        raise DemoError(f"{operation}: отсутствуют данные результата")
    return result.data


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise DemoError(message)


def _identity(username: str, name: str) -> tuple[ProfileData, Credentials]:
    # Пароли создаются на время запуска и не выводятся в консоль.
    return (
        ProfileData(name, f"{username}@example.org"),
        Credentials(username, token_urlsafe(16)),
    )


def _login(app: LibraryApplication, credentials: Credentials) -> ActorContext:
    token = _require_data(app.authentication.login(credentials), "Вход в систему")
    return _require_data(
        app.authentication.validate_session(token), "Проверка сессии"
    )


def _prepare_users(
    app: LibraryApplication, owner_credentials: Credentials
) -> tuple[ActorContext, ActorContext, ActorContext, ActorContext]:
    admin_profile, admin_credentials = _identity("admin", "Администратор")
    librarian_profile, librarian_credentials = _identity("librarian", "Библиотекарь")

    # Владелец активируется только для первоначальной настройки.
    app.users.activate_emergency_access(timedelta(minutes=5))
    try:
        owner = _login(app, owner_credentials)
        _require_data(app.users.create_employee(
            owner, admin_profile, admin_credentials, Role.ADMIN
        ), "Создание администратора")
    finally:
        app.users.deactivate_emergency_access()

    admin = _login(app, admin_credentials)
    _require_data(app.users.create_employee(
        admin, librarian_profile, librarian_credentials, Role.LIBRARIAN
    ), "Создание библиотекаря")
    librarian = _login(app, librarian_credentials)

    def register(username: str, name: str) -> ActorContext:
        profile, credentials = _identity(username, name)
        _require_data(app.users.register_reader(profile, credentials), "Регистрация читателя")
        return _login(app, credentials)

    return (
        librarian,
        register("reader", "Первый читатель"),
        register("observer", "Второй читатель"),
        register("blocked", "Третий читатель"),
    )


def run_demo(
    config: AppConfig,
    *,
    output: TextIO | None = None,
    notification_stream: TextIO | None = None,
) -> DemoSummary:
    """Выполняет сценарий независимо от выбранных реализаций компонентов."""
    output = output if output is not None else sys.stdout

    def show(message: str) -> None:
        print(message, file=output)

    owner = _identity("owner", "Владелец системы")
    reports: list[BookAvailableReport] = []

    show("Демонстрация онлайн-библиотеки")
    show(f"Catalog = {config.catalog_provider}, Notification = {config.notification_provider}")

    with build_application(
        config,
        owner=owner,
        console_stream=notification_stream if notification_stream is not None else output,
    ) as app:
        librarian, reader, observer, blocked = _prepare_users(app, owner[1])
        show("1. Созданы сотрудники и три читателя. Аутентификация выполнена.")

        book = _require_data(app.catalog.add_book(
            librarian,
            BookData(
                title="Компонентно-ориентированное программирование",
                author="Демонстрационный автор",
                genre="Информатика",
            ),
        ), "Добавление книги")
        found = app.catalog.search_books("компонентно", BookFilters())
        _check(any(item.book_id == book.book_id for item in found), "Книга не найдена в каталоге")
        show(f"2. Добавлена и найдена книга «{book.data.title}».")

        # Библиографическая запись уже существует, физических экземпляров ещё нет.
        for actor in (reader, observer, blocked):
            _require_success(app.favorites.add_favorite(actor, book.book_id), "Добавление в избранное")
            favorites = _require_data(app.favorites.list_favorites(actor), "Просмотр избранного")
            _check(book.book_id in favorites, "Книга отсутствует в избранном")
        _require_success(app.users.set_reader_status(
            librarian, blocked.user_id, ReaderStatus.BLOCKED
        ), "Блокировка читателя")
        _check(app.facade.get_available_count(book.book_id) == 0, "Ожидалось отсутствие экземпляров")
        show("3. Книга добавлена в избранное при пустом фонде. Один читатель заблокирован.")

        def check_events(
            current: tuple[BookAvailableReport, ...], *, expected: int,
        ) -> None:
            reports.extend(current)
            _check(len(current) == expected, "Неожиданное число событий BookAvailable")
            for report in current:
                _check(report.is_success, "Не удалось обработать событие BookAvailable")
                _check(report.event.book_id == book.book_id, "Событие относится к другой книге")
                _check(report.event.available_count == 1, "Неожиданная доступность в событии")
                _check(set(report.notified) == {reader.user_id, observer.user_id},
                       "Неверные получатели уведомлений о доступности")
                _check(report.skipped == (blocked.user_id,), "Блокировка читателя не учтена")
                show(f"   BookAvailable: отправлено {len(report.notified)}, пропущено {len(report.skipped)}.")

        def check_copy(expected: CopyStatus, count: int) -> BookCopy:
            current = app.facade.get_copy(copy.copy_id)
            if current is None or current.status is not expected:
                raise DemoError(f"Ожидалось состояние экземпляра {expected}")
            _check(app.facade.get_available_count(book.book_id) == count,
                   "Неожиданное количество свободных экземпляров")
            return current

        copy_outcome = app.facade.add_copy(
            librarian, book.book_id, "DEMO-001", "Стеллаж 1, полка 1"
        )
        copy = _require_data(copy_outcome.result, "Регистрация экземпляра")
        show("4. Зарегистрирован первый экземпляр.")
        check_events(copy_outcome.availability_reports, expected=1)
        check_copy(CopyStatus.AVAILABLE, 1)

        reservation_outcome = app.facade.create_reservation(reader, book.book_id)
        check_events(reservation_outcome.availability_reports, expected=0)
        reservation = _require_data(reservation_outcome.result, "Бронирование книги")
        _check(reservation.status is ReservationStatus.ACTIVE, "Бронь не активна")
        _check(reservation.copy_id == copy.copy_id, "Закреплён другой экземпляр")
        check_copy(CopyStatus.HELD, 0)
        show("5. Создана бронь ACTIVE. Экземпляр HELD, свободных экземпляров нет.")

        # Фасад обрабатывает подтверждённые события даже при отказе операции.
        rejected_reservation = app.facade.create_reservation(observer, book.book_id)
        rejected = rejected_reservation.result
        check_events(rejected_reservation.availability_reports, expected=0)
        _check(rejected.error_code is ErrorCode.NO_AVAILABLE_COPIES,
               "Ожидался отказ в повторном бронировании последнего экземпляра")
        rejected_loan = app.facade.issue_book(librarian, observer.user_id, copy.copy_id)
        rejected_issue = rejected_loan.result
        check_events(rejected_loan.availability_reports, expected=0)
        _check(rejected_issue.error_code is ErrorCode.RESERVED_BY_ANOTHER_READER,
               "Ожидался отказ в выдаче чужой брони")
        check_copy(CopyStatus.HELD, 0)
        show(f"6. Второму читателю отказано: {rejected.error_code}, {rejected_issue.error_code}.")

        loan_outcome = app.facade.issue_book(librarian, reader.user_id, copy.copy_id)
        check_events(loan_outcome.availability_reports, expected=0)
        loan = _require_data(loan_outcome.result, "Выдача книги")
        reservation = _require_data(
            app.facade.get_reservation(reader, reservation.reservation_id),
            "Проверка бронирования",
        )
        _check(loan.status is LoanStatus.ACTIVE, "Выдача не активна")
        _check(loan.reservation_id == reservation.reservation_id, "Выдача не связана с бронью")
        _check(reservation.status is ReservationStatus.COMPLETED, "Бронь не завершена")
        check_copy(CopyStatus.ON_LOAN, 0)
        show("7. Книга выдана владельцу брони. Экземпляр ON_LOAN, бронь COMPLETED.")

        loan_outcome = app.facade.return_book(librarian, loan.loan_id)
        show("8. Возврат книги.")
        check_events(loan_outcome.availability_reports, expected=1)
        loan = _require_data(loan_outcome.result, "Возврат книги")
        final_copy = check_copy(CopyStatus.AVAILABLE, 1)
        _check(loan.status is LoanStatus.RETURNED, "Выдача не завершена")
        history = _require_data(app.facade.list_loans(reader, LoanFilters()), "История выдач")
        _check(history == [loan], "История выдач не соответствует результату")

        notifications = tuple(app.notification.list_history())
        expected_events = Counter({
            NotificationEventType.BOOK_AVAILABLE: 4,
            NotificationEventType.RESERVATION_CREATED: 1,
            NotificationEventType.BOOK_ISSUED: 1,
            NotificationEventType.BOOK_RETURNED: 1,
        })
        _check(Counter(item.event_type for item in notifications) == expected_events,
               "Неожиданный состав уведомлений")
        _check(all(item.status is NotificationStatus.SENT for item in notifications),
               "Не все уведомления переданы выбранному каналу")

        # Статистика предоставляется дополнительным контрактом Notification 1.1.0.
        total_count = app.notification.count_history()
        sent_count = app.notification.count_history(NotificationStatus.SENT)
        failed_count = app.notification.count_history(NotificationStatus.FAILED)
        pending_count = app.notification.count_history(NotificationStatus.PENDING)
        _check(total_count == len(notifications) == sent_count,
               "Статистика уведомлений не согласована с историей")
        _check(failed_count == 0 and pending_count == 0,
               "В истории присутствуют неудачные или незавершённые попытки")

        show("")
        show("Демонстрация завершена успешно.")
        show(f"Экземпляр: {final_copy.status}")
        show(f"Бронирование: {reservation.status}")
        show(f"Выдача: {loan.status}")
        show("Свободных экземпляров: 1")
        show(f"Событий BookAvailable: {len(reports)}")
        show(f"Передано уведомлений: {sent_count}")
        show(f"История уведомлений: всего {total_count}, FAILED {failed_count}, PENDING {pending_count}.")
        if config.notification_provider == "file":
            show(f"Файл уведомлений: {config.notification_file}")
        if config.catalog_provider == "sqlite":
            show(f"База данных каталога: {config.catalog_database}")

        return DemoSummary(
            book=book,
            copy=final_copy,
            reservation=reservation,
            loan=loan,
            available_count=app.facade.get_available_count(book.book_id),
            notifications=notifications,
            availability_reports=tuple(reports),
        )
