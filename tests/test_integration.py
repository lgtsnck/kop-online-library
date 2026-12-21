"""Интеграционные проверки приложения с реальными компонентами."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
from typing import Iterator

from kop_online_library.application.composition import LibraryApplication, build_application
from kop_online_library.application.config import AppConfig
from kop_online_library.application.demo import DemoSummary, run_demo
from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.result import Result
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.models import Book, BookData, BookFilters
from kop_online_library.components.catalog.sqlite import SQLiteCatalog
from kop_online_library.components.inventory.models import BookCopy, CopyStatus
from kop_online_library.components.loan.models import LoanFilters, LoanStatus
from kop_online_library.components.notification.models import (
    NotificationEventType as Event, NotificationStatus,
)
from kop_online_library.components.reservation.models import ReservationStatus
from kop_online_library.components.user.models import AccountStatus, Credentials, ProfileData


@dataclass
class FakeClock:
    now: datetime = datetime(2026, 12, 21, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


def require_data[T](result: Result[T]) -> T:
    assert result.is_success, result.error_message
    assert result.data is not None
    return result.data


def login(app: LibraryApplication, credentials: Credentials) -> ActorContext:
    token = require_data(app.authentication.login(credentials))
    return require_data(app.authentication.validate_session(token))


def register(app: LibraryApplication, username: str) -> ActorContext:
    credentials = Credentials(username, "test-password")
    profile = ProfileData(username, f"{username}@example.org")
    require_data(app.users.register_reader(profile, credentials))
    return login(app, credentials)


@dataclass
class LibraryScenario:
    app: LibraryApplication
    clock: FakeClock
    stream: StringIO
    admin: ActorContext
    librarian: ActorContext
    reader: ActorContext
    observer: ActorContext
    book: Book

    def add_copy(self, number: str = "INV-001") -> BookCopy:
        return require_data(self.app.inventory.add_copy(
            self.librarian, self.book.book_id, number, "Полка 1"
        ))


@contextmanager
def library_scenario() -> Iterator[LibraryScenario]:
    """Сборка приложения и получение контекстов через Authentication."""
    clock = FakeClock()
    stream = StringIO()
    owner_credentials = Credentials("owner", "test-password")
    config = AppConfig(session_ttl=timedelta(days=7))

    with build_application(
        config,
        owner=(ProfileData("Владелец", "owner@example.org"), owner_credentials),
        clock=clock,
        console_stream=stream,
    ) as app:
        app.users.activate_emergency_access(timedelta(minutes=1))
        admin_credentials = Credentials("admin", "test-password")
        try:
            owner = login(app, owner_credentials)
            require_data(app.users.create_employee(
                owner, ProfileData("Администратор", "admin@example.org"),
                admin_credentials, Role.ADMIN,
            ))
        finally:
            app.users.deactivate_emergency_access()

        admin = login(app, admin_credentials)
        librarian_credentials = Credentials("librarian", "test-password")
        require_data(app.users.create_employee(
            admin, ProfileData("Библиотекарь", "librarian@example.org"),
            librarian_credentials, Role.LIBRARIAN,
        ))
        librarian = login(app, librarian_credentials)
        reader = register(app, "reader")
        observer = register(app, "observer")
        book = require_data(app.catalog.add_book(librarian, BookData("Книга", "Автор")))

        try:
            yield LibraryScenario(app, clock, stream, admin, librarian, reader, observer, book)
        finally:
            stream.close()


def payloads(content: str) -> list[dict]:
    return [json.loads(line) for line in content.splitlines()]


def check_demo(summary: DemoSummary, records: list[dict], channel: str) -> None:
    """Независимая проверка итоговых сущностей и фактически переданных сообщений."""
    assert summary.copy.status is CopyStatus.AVAILABLE
    assert summary.copy.hold_id is None
    assert summary.reservation.status is ReservationStatus.COMPLETED
    assert summary.loan.status is LoanStatus.RETURNED
    assert summary.copy.book_id == summary.book.book_id == summary.reservation.book_id
    assert summary.copy.copy_id == summary.reservation.copy_id == summary.loan.copy_id
    assert summary.loan.reservation_id == summary.reservation.reservation_id
    assert summary.loan.reader_id == summary.reservation.reader_id
    assert summary.loan.returned_by == summary.loan.issued_by
    assert summary.loan.returned_at >= summary.loan.issued_at
    assert summary.available_count == 1

    first, last = summary.availability_reports
    assert first.event.event_id != last.event.event_id
    assert first.event.book_id == last.event.book_id == summary.book.book_id
    assert first.event.available_count == last.event.available_count == 1
    assert first.is_success and last.is_success
    assert len(first.notified) == len(last.notified) == 2
    assert set(first.notified) == set(last.notified)
    assert summary.loan.reader_id in first.notified
    assert len(first.skipped) == 1 and first.skipped == last.skipped
    assert not set(first.skipped) & set(first.notified)

    assert len(records) == len(summary.notifications) == 7
    assert len({record["notification_id"] for record in records}) == 7
    assert [n.event_type for n in summary.notifications] == [
        Event.BOOK_AVAILABLE, Event.BOOK_AVAILABLE,
        Event.RESERVATION_CREATED, Event.BOOK_ISSUED, Event.BOOK_RETURNED,
        Event.BOOK_AVAILABLE, Event.BOOK_AVAILABLE,
    ]
    assert {n.recipient_id for n in summary.notifications[:2]} == set(first.notified)
    assert {n.recipient_id for n in summary.notifications[-2:]} == set(last.notified)
    assert all(n.recipient_id == summary.loan.reader_id for n in summary.notifications[2:5])
    for record, notification in zip(records, summary.notifications, strict=True):
        assert notification.status is NotificationStatus.SENT
        assert record == {
            "notification_id": str(notification.notification_id),
            "recipient_id": str(notification.recipient_id),
            "event_type": notification.event_type.value,
            "message": notification.message,
            "channel": channel,
            "created_at": notification.created_at.isoformat(),
        }


def run_and_check(tmp_path: Path, catalog: str, channel: str) -> DemoSummary:
    database = tmp_path / "catalog.sqlite3"
    journal = tmp_path / "notifications.jsonl"
    config = AppConfig(
        catalog_provider=catalog, notification_provider=channel,
        catalog_database=database, notification_file=journal,
    )
    with StringIO() as output, StringIO() as stream:
        summary = run_demo(config, output=output, notification_stream=stream)
        assert "Демонстрация завершена успешно." in output.getvalue()
        if channel == "console":
            records = payloads(stream.getvalue())
            assert not journal.exists()
        else:
            assert stream.getvalue() == ""
            records = payloads(journal.read_text(encoding="utf-8"))
        check_demo(summary, records, channel.upper())

    if catalog == "sqlite":
        assert database.is_file()
        reopened = SQLiteCatalog(database)
        try:
            assert reopened.get_book(summary.book.book_id) == summary.book
        finally:
            reopened.close()
    else:
        assert not database.exists()
    return summary


# Четыре независимые проверки одной программы с разными реализациями.
def test_demo_memory_console(tmp_path):
    run_and_check(tmp_path, "memory", "console")


def test_demo_memory_file(tmp_path):
    run_and_check(tmp_path, "memory", "file")


def test_demo_sqlite_console(tmp_path):
    run_and_check(tmp_path, "sqlite", "console")


def test_demo_sqlite_file(tmp_path):
    run_and_check(tmp_path, "sqlite", "file")


def test_sqlite_and_file_preserve_data_between_runs(tmp_path):
    config = AppConfig(
        catalog_provider="sqlite", notification_provider="file",
        catalog_database=tmp_path / "catalog.sqlite3",
        notification_file=tmp_path / "notifications.jsonl",
    )
    with StringIO() as output:
        first = run_demo(config, output=output)
        second = run_demo(config, output=output)

    records = payloads(config.notification_file.read_text(encoding="utf-8"))
    assert first.book.book_id != second.book.book_id
    check_demo(first, records[:7], "FILE")
    check_demo(second, records[7:], "FILE")
    assert len({r["notification_id"] for r in records}) == 14

    # Каталог сохраняется, а предметные данные нового приложения не восстанавливаются.
    with build_application(config) as app:
        assert set(app.catalog.search_books("", BookFilters())) == {first.book, second.book}
        assert app.inventory.list_copies(first.book.book_id) == []
        assert app.notification.list_history() == []
        assert app.users.get_reader_info(first.loan.reader_id) is None


def test_cancellation_restores_availability_only_for_current_subscribers():
    with library_scenario() as env:
        app = env.app
        book_id = env.book.book_id
        for actor in (env.reader, env.observer):
            assert app.favorites.add_favorite(actor, book_id).is_success

        copy = env.add_copy()
        initial, = app.availability_handler.process_pending()
        assert set(initial.notified) == {env.reader.user_id, env.observer.user_id}
        reservation = require_data(app.reservations.create_reservation(env.reader, book_id))
        assert app.inventory.get_available_count(book_id) == 0

        # Пользователь, удаливший книгу из избранного, больше не подписан.
        assert app.favorites.remove_favorite(env.reader, book_id).is_success
        assert app.reservations.cancel_reservation(env.reader, reservation.reservation_id).is_success

        restored, = app.availability_handler.process_pending()
        assert restored.is_success
        assert restored.notified == (env.observer.user_id,)
        assert restored.skipped == ()
        assert require_data(app.reservations.get_reservation(
            env.reader, reservation.reservation_id
        )).status is ReservationStatus.CANCELLED
        assert app.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
        assert app.inventory.get_available_count(book_id) == 1

        # Повторный вызов обработчика и увеличение доступности с единицы до двух
        # не должны создавать дополнительные уведомления о восстановлении наличия.
        assert app.availability_handler.process_pending() == []
        env.add_copy("INV-002")
        assert app.inventory.get_available_count(book_id) == 2
        assert app.availability_handler.process_pending() == []
        assert [n.event_type for n in app.notification.list_history()] == [
            Event.BOOK_AVAILABLE, Event.BOOK_AVAILABLE, Event.RESERVATION_CREATED,
            Event.RESERVATION_CANCELLED, Event.BOOK_AVAILABLE,
        ]
        assert len(payloads(env.stream.getvalue())) == 5


def test_expiration_allows_direct_issue_and_notifies_active_reader():
    with library_scenario() as env:
        app = env.app
        book_id = env.book.book_id
        for actor in (env.reader, env.observer):
            assert app.favorites.add_favorite(actor, book_id).is_success
        copy = env.add_copy()
        app.availability_handler.process_pending()
        reservation = require_data(app.reservations.create_reservation(env.reader, book_id))
        assert app.users.set_account_status(
            env.admin, env.reader.user_id, AccountStatus.DISABLED
        ).is_success

        # Время изменяется без ожидания истечения реальных суток.
        env.clock.now = reservation.expires_at
        loan = require_data(app.loans.issue_book(
            env.librarian, env.observer.user_id, copy.copy_id
        ))
        expired = require_data(app.reservations.get_reservation(
            env.librarian, reservation.reservation_id
        ))
        assert expired.status is ReservationStatus.EXPIRED
        assert loan.reservation_id is None
        assert app.inventory.get_copy(copy.copy_id).status is CopyStatus.ON_LOAN

        # Истечение брони фиксируется отдельно от выдачи. Событие отражает
        # переход 0 -> 1 в момент истечения, а не текущее наличие после выдачи.
        report, = app.availability_handler.process_pending()
        assert report.is_success and report.event.available_count == 1
        assert report.event.occurred_at == env.clock.now
        assert report.notified == (env.observer.user_id,)
        assert report.skipped == (env.reader.user_id,)
        assert app.inventory.get_available_count(book_id) == 0
        assert app.availability_handler.process_pending() == []


def test_denied_operations_preserve_reservation_and_inventory():
    with library_scenario() as env:
        app = env.app
        copy = env.add_copy()
        app.availability_handler.process_pending()
        reservation = require_data(app.reservations.create_reservation(env.reader, env.book.book_id))
        notifications = app.notification.list_history()
        held = app.inventory.get_copy(copy.copy_id)

        assert app.reservations.create_reservation(
            env.observer, env.book.book_id
        ).error_code is ErrorCode.NO_AVAILABLE_COPIES
        assert app.loans.issue_book(
            env.librarian, env.observer.user_id, copy.copy_id
        ).error_code is ErrorCode.RESERVED_BY_ANOTHER_READER
        assert app.reservations.cancel_reservation(
            env.observer, reservation.reservation_id
        ).error_code is ErrorCode.ACCESS_DENIED

        assert app.inventory.get_copy(copy.copy_id) == held
        assert held.status is CopyStatus.HELD
        assert held.hold_id == reservation.hold_id
        assert require_data(app.reservations.get_reservation(
            env.reader, reservation.reservation_id
        )) == reservation
        assert require_data(app.loans.list_loans(env.librarian, LoanFilters())) == []
        assert app.notification.list_history() == notifications
        assert app.availability_handler.process_pending() == []


def test_rolled_back_inventory_transaction_does_not_publish_event():
    with library_scenario() as env:
        app = env.app
        assert app.favorites.add_favorite(env.reader, env.book.book_id).is_success

        class AbortTransaction(Exception):
            pass

        try:
            with app.inventory.transaction():
                env.add_copy()
                assert app.inventory.get_available_count(env.book.book_id) == 1
                try:
                    app.availability_handler.process_pending()
                except RuntimeError as error:
                    assert "before commit" in str(error)
                else:
                    raise AssertionError("События извлечены до завершения транзакции")
                raise AbortTransaction
        except AbortTransaction:
            pass

        assert app.inventory.list_copies(env.book.book_id) == []
        assert app.availability_handler.process_pending() == []
        assert app.notification.list_history() == []
        assert env.stream.getvalue() == ""

        # После отката обычная операция снова может зафиксировать событие.
        env.add_copy()
        report, = app.availability_handler.process_pending()
        assert report.is_success
        assert report.notified == (env.reader.user_id,)
        assert len(payloads(env.stream.getvalue())) == 1


def test_notification_failure_does_not_undo_return():
    with library_scenario() as env:
        app = env.app
        assert app.favorites.add_favorite(env.observer, env.book.book_id).is_success
        copy = env.add_copy()
        app.availability_handler.process_pending()
        loan = require_data(app.loans.issue_book(
            env.librarian, env.reader.user_id, copy.copy_id
        ))
        # Реальный консольный канал недоступен после закрытия потока.
        env.stream.close()
        returned = require_data(app.loans.return_book(env.librarian, loan.loan_id))
        report, = app.availability_handler.process_pending()
        assert not report.is_success
        assert report.notified == ()
        failure, = report.failures
        assert failure.reader_id == env.observer.user_id
        assert failure.error_code is ErrorCode.CHANNEL_UNAVAILABLE

        assert returned.status is LoanStatus.RETURNED
        assert require_data(app.loans.get_loan(env.reader, loan.loan_id)) == returned
        assert app.inventory.get_copy(copy.copy_id).status is CopyStatus.AVAILABLE
        assert app.inventory.get_available_count(env.book.book_id) == 1
        failed = [n for n in app.notification.list_history() if n.status is NotificationStatus.FAILED]
        assert [n.event_type for n in failed] == [Event.BOOK_RETURNED, Event.BOOK_AVAILABLE]
        assert app.availability_handler.process_pending() == []


def run_cli(tmp_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "kop_online_library", *args],
        cwd=tmp_path, capture_output=True, encoding="utf-8",
        timeout=30, check=False,
    )


def test_cli_runs_sqlite_and_file(tmp_path):
    result = run_cli(tmp_path, "--catalog", "sqlite", "--notification", "file")
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert "Демонстрация завершена успешно." in result.stdout
    assert "Передано уведомлений: 7" in result.stdout
    assert (tmp_path / "runtime" / "catalog.sqlite3").is_file()
    assert len(payloads((tmp_path / "runtime" / "notifications.jsonl").read_text(
        encoding="utf-8"
    ))) == 7


def test_cli_rejects_invalid_provider(tmp_path):
    result = run_cli(tmp_path, "--catalog", "invalid")
    assert result.returncode == 2
    assert "invalid choice" in result.stderr
    assert not (tmp_path / "runtime").exists()


def test_cli_reports_unavailable_channel(tmp_path):
    path = tmp_path / "notifications"
    path.mkdir()
    result = run_cli(tmp_path, "--notification", "file", "--notification-file", str(path))
    assert result.returncode == 1
    assert "Ошибка демонстрации:" in result.stderr
    assert "Демонстрация завершена успешно." not in result.stdout
