"""Единые контрактные тесты для консольного и файлового каналов."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from io import StringIO
import json
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import UserId
from kop_online_library.common.result import Result
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.in_memory import InMemoryCatalog
from kop_online_library.components.catalog.models import BookData
from kop_online_library.components.inventory.in_memory import InMemoryInventory
from kop_online_library.components.loan.in_memory import InMemoryLoan
from kop_library_notification.adapter import TextStreamDeliveryAdapter
from kop_library_notification.console import ConsoleNotification
from kop_library_notification.file import FileNotification
from kop_library_notification.interfaces import NotificationSender, NotificationStatistics
from kop_library_notification.models import (
    DeliveryDetail, DeliveryState, NotificationChannel,
    NotificationEventType, NotificationStatus,
)
from kop_library_notification.service import InMemoryNotificationHistory
from kop_online_library.components.reservation.in_memory import InMemoryReservation
from kop_online_library.components.user.in_memory import InMemoryUser
from kop_online_library.components.user.models import Credentials, ProfileData


EVENT = NotificationEventType.BOOK_AVAILABLE
NOW = datetime(2026, 12, 21, tzinfo=UTC)


@pytest.fixture(params=["console", "file"])
def channel(request):
    return request.param


@pytest.fixture
def recipient_id():
    return UserId(uuid4())


@pytest.fixture
def env(channel, tmp_path):
    history = InMemoryNotificationHistory()
    stream = StringIO()
    path = tmp_path / "notifications.jsonl"
    if channel == "console":
        provider = ConsoleNotification(stream, history=history, clock=lambda: NOW)
        channel_type = NotificationChannel.CONSOLE

        def read_payloads():
            return [json.loads(line) for line in stream.getvalue().splitlines()]

        def make_unavailable():
            stream.close()
    else:
        provider = FileNotification(path, history=history, clock=lambda: NOW)
        channel_type = NotificationChannel.FILE

        def read_payloads():
            if not path.exists():
                return []
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

        def make_unavailable():
            path.mkdir()

    return SimpleNamespace(
        provider=provider, history=history, read_payloads=read_payloads,
        make_unavailable=make_unavailable, channel=channel_type,
        stream=stream, path=path,
    )


def test_success_persists_result_and_delivers_message(env, recipient_id):
    message = 'Книга «Компоненты» доступна.\nПроверь каталог.'
    result = env.provider.send(recipient_id, EVENT, message)
    assert result.is_success and result.data is not None
    notification = result.data
    assert notification.status is NotificationStatus.SENT
    assert notification.recipient_id == recipient_id
    assert notification.event_type is EVENT and notification.message == message
    assert notification.channel is env.channel
    assert notification.created_at == NOW and notification.sent_at == NOW
    assert notification.error_code is None and result.detail is None
    assert env.provider.list_history() == [notification]
    payloads = env.read_payloads()
    assert len(payloads) == 1
    assert payloads[0] == {
        "notification_id": str(notification.notification_id),
        "recipient_id": str(recipient_id),
        "event_type": EVENT.value,
        "message": message,
        "channel": env.channel.value,
        "created_at": NOW.isoformat(),
    }


def test_all_event_types_and_unique_identifiers(env, recipient_id):
    ids = set()
    for event in NotificationEventType:
        result = env.provider.send(recipient_id, event, "Сообщение")
        assert result.is_success and result.data is not None
        ids.add(result.data.notification_id)
    assert len(ids) == len(NotificationEventType)
    assert len(env.provider.list_history()) == len(ids)
    assert len(env.read_payloads()) == len(ids)


def test_invalid_recipient_does_not_create_history(env):
    result = env.provider.send("invalid", EVENT, "Сообщение")
    assert result.error_code is ErrorCode.INVALID_RECIPIENT_ID
    assert result.data is None
    assert result.detail == DeliveryDetail(DeliveryState.NOT_SENT)
    assert env.provider.list_history() == []
    assert env.read_payloads() == []


def test_invalid_event_does_not_create_history(env, recipient_id):
    result = env.provider.send(recipient_id, "BOOK_AVAILABLE", "Сообщение")
    assert result.error_code is ErrorCode.INVALID_EVENT_TYPE
    assert result.detail == DeliveryDetail(DeliveryState.NOT_SENT)
    assert env.provider.list_history() == []
    assert env.read_payloads() == []


def test_empty_message_does_not_create_history(env, recipient_id):
    for message in ("", " \t\n", None):
        result = env.provider.send(recipient_id, EVENT, message)
        assert result.error_code is ErrorCode.EMPTY_MESSAGE
        assert result.detail == DeliveryDetail(DeliveryState.NOT_SENT)
    assert env.provider.list_history() == []
    assert env.read_payloads() == []


def test_channel_unavailable_records_failed(env, recipient_id):
    env.make_unavailable()
    result = env.provider.send(recipient_id, EVENT, "Сообщение")
    assert result.error_code is ErrorCode.CHANNEL_UNAVAILABLE
    assert result.data is None
    records = env.provider.list_history()
    assert len(records) == 1 and records[0].status is NotificationStatus.FAILED
    assert records[0].error_code is ErrorCode.CHANNEL_UNAVAILABLE
    assert records[0].sent_at is None
    assert result.detail == DeliveryDetail(DeliveryState.NOT_SENT, records[0].notification_id)


def test_initial_history_failure_prevents_delivery(env, recipient_id):
    with patch.object(env.history, "insert", side_effect=RuntimeError("Storage unavailable")):
        result = env.provider.send(recipient_id, EVENT, "Сообщение")
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert result.data is None
    assert result.detail.delivery_state is DeliveryState.NOT_SENT
    assert env.provider.list_history() == []
    assert env.read_payloads() == []


def test_history_update_failure_after_delivery(env, recipient_id):
    with patch.object(env.history, "replace", side_effect=RuntimeError("Storage unavailable")):
        result = env.provider.send(recipient_id, EVENT, "Сообщение")
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert result.data is None
    records = env.provider.list_history()
    assert len(records) == 1 and records[0].status is NotificationStatus.PENDING
    assert result.detail == DeliveryDetail(DeliveryState.CONFIRMED, records[0].notification_id)
    assert len(env.read_payloads()) == 1


def test_history_update_failure_after_channel_failure(env, recipient_id):
    env.make_unavailable()
    with patch.object(env.history, "replace", side_effect=RuntimeError("Storage unavailable")):
        result = env.provider.send(recipient_id, EVENT, "Сообщение")
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert result.data is None
    records = env.provider.list_history()
    assert len(records) == 1 and records[0].status is NotificationStatus.PENDING
    assert result.detail == DeliveryDetail(DeliveryState.NOT_SENT, records[0].notification_id)


def test_flush_failure_leaves_delivery_uncertain(channel, tmp_path, recipient_id):
    class BrokenStream(StringIO):
        def flush(self):
            raise OSError("Flush failed")

    stream = BrokenStream()
    if channel == "console":
        provider = ConsoleNotification(stream)
        result = provider.send(recipient_id, EVENT, "Сообщение")
        assert stream.getvalue()
    else:
        provider = FileNotification(tmp_path / "notifications.jsonl")
        with patch.object(Path, "open", return_value=stream):
            result = provider.send(recipient_id, EVENT, "Сообщение")

    assert result.error_code is ErrorCode.DELIVERY_ERROR
    assert result.data is None
    records = provider.list_history()
    assert len(records) == 1 and records[0].status is NotificationStatus.FAILED
    assert records[0].error_code is ErrorCode.DELIVERY_ERROR
    assert result.detail == DeliveryDetail(DeliveryState.UNKNOWN, records[0].notification_id)


def test_pending_is_recorded_before_channel_write(env, recipient_id):
    # Наблюдаем состояние на границе передачи, не обращаясь к полям провайдера.
    original = TextStreamDeliveryAdapter.deliver
    observed = []

    def inspect_pending(adapter, notification):
        observed.extend(env.provider.list_history())
        original(adapter, notification)

    with patch.object(TextStreamDeliveryAdapter, "deliver", new=inspect_pending):
        result = env.provider.send(recipient_id, EVENT, "Сообщение")
    assert result.is_success
    assert len(observed) == 1 and observed[0].status is NotificationStatus.PENDING
    assert observed[0].notification_id == result.data.notification_id


def test_history_snapshot_is_independent(env, recipient_id):
    result = env.provider.send(recipient_id, EVENT, "Сообщение")
    assert result.is_success
    records = env.provider.list_history()
    records.clear()
    assert env.provider.list_history() == [result.data]


def test_concurrent_sends_keep_distinct_history(env, recipient_id):
    barrier = Barrier(2)

    def send(number):
        barrier.wait()
        return env.provider.send(recipient_id, EVENT, f"Сообщение {number}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, range(2)))
    assert all(result.is_success for result in results)
    assert len({result.data.notification_id for result in results}) == 2
    assert len(env.provider.list_history()) == 2
    assert len(env.read_payloads()) == 2


def test_reservation_and_loan_work_with_each_channel(env):
    # Один и тот же потребитель использует обе реализации NotificationSender.
    librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
    users = InMemoryUser(
        owner=(ProfileData("Владелец", "owner@example.org"), Credentials("owner", "demo-password"))
    )
    registered = users.register_reader(
        ProfileData("Читатель", "reader@example.org"), Credentials("reader", "demo-password")
    )
    assert registered.is_success and registered.data is not None
    reader = ActorContext(registered.data, Role.READER)
    catalog = InMemoryCatalog()
    book = catalog.add_book(librarian, BookData("Книга", "Автор")).data
    assert book is not None
    inventory = InMemoryInventory(catalog)
    copy = inventory.add_copy(librarian, book.book_id, "INV-001", "Полка 1").data
    assert copy is not None
    reservations = InMemoryReservation(
        catalog=catalog, users=users, inventory_reader=inventory,
        inventory_allocation=inventory, notification=env.provider,
        inventory_transaction=inventory.transaction,
    )
    loans = InMemoryLoan(
        users=users, inventory_reader=inventory, inventory_allocation=inventory,
        reservation_lookup=reservations, reservation_lifecycle=reservations,
        notification=env.provider, reservation_transaction=reservations.transaction,
    )
    reserved = reservations.create_reservation(reader, book.book_id)
    assert reserved.is_success
    issued = loans.issue_book(librarian, reader.user_id, copy.copy_id)
    assert issued.is_success and issued.data is not None
    assert loans.return_book(librarian, issued.data.loan_id).is_success
    records = env.provider.list_history()
    assert [record.event_type for record in records] == [
        NotificationEventType.RESERVATION_CREATED, NotificationEventType.BOOK_ISSUED,
        NotificationEventType.BOOK_RETURNED,
    ]
    assert all(record.status is NotificationStatus.SENT for record in records)
    assert len(env.read_payloads()) == 3


def test_result_optional_detail_is_backward_compatible():
    result = Result[None].failure(ErrorCode.STORAGE_ERROR, "Storage unavailable")
    assert result.detail is None and result.data is None
    result = Result[None].failure(
        ErrorCode.STORAGE_ERROR, "Delivery confirmed",
        detail=DeliveryDetail(DeliveryState.CONFIRMED),
    )
    assert not result.is_success and result.data is None
    assert result.detail.delivery_state is DeliveryState.CONFIRMED
    assert Result[bool].success(False).is_success


def test_count_history_empty_and_success(env, recipient_id):
    statistics: NotificationStatistics = env.provider
    assert statistics.count_history() == 0
    assert statistics.count_history(NotificationStatus.SENT) == 0
    assert env.provider.send(recipient_id, EVENT, "Сообщение").is_success
    assert env.provider.send(recipient_id, EVENT, "Второе сообщение").is_success
    before = env.provider.list_history()
    assert statistics.count_history() == 2
    assert statistics.count_history(NotificationStatus.SENT) == 2
    assert statistics.count_history(NotificationStatus.FAILED) == 0
    assert statistics.count_history(NotificationStatus.PENDING) == 0
    assert env.provider.list_history() == before
    assert len(env.read_payloads()) == 2


def test_count_history_failed_and_pending(env, recipient_id):
    env.make_unavailable()
    assert not env.provider.send(recipient_id, EVENT, "Не доставлено").is_success
    with patch.object(env.history, "replace", side_effect=RuntimeError("Storage unavailable")):
        result = env.provider.send(recipient_id, EVENT, "Результат не сохранён")
    assert result.error_code is ErrorCode.STORAGE_ERROR
    assert env.provider.count_history() == 2
    assert env.provider.count_history(NotificationStatus.SENT) == 0
    assert env.provider.count_history(NotificationStatus.FAILED) == 1
    assert env.provider.count_history(NotificationStatus.PENDING) == 1


def test_count_history_invalid_status(env):
    with pytest.raises(ValueError, match="Invalid notification status filter"):
        env.provider.count_history("SENT")
    assert env.provider.list_history() == []


def test_major_version_requires_new_method(env, recipient_id):
    # Старое имя намеренно удалено из контракта и обеих реализаций.
    sender: NotificationSender = env.provider
    assert not hasattr(NotificationSender, "send_notification")
    assert not hasattr(sender, "send_notification")
    result = sender.send(recipient_id, EVENT, "Сообщение версии 2.0.0")
    assert result.is_success
    assert env.provider.count_history(NotificationStatus.SENT) == 1
    assert len(env.read_payloads()) == 1
