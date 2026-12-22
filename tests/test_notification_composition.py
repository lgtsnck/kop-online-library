"""Проверки адаптера текстового канала и делегирования сервису."""

from datetime import UTC, datetime
from io import StringIO
import json
from unittest.mock import Mock, patch
from uuid import uuid4

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import NotificationId, UserId
from kop_online_library.common.result import Result
from kop_online_library.components.notification.adapter import TextStreamDeliveryAdapter
from kop_online_library.components.notification.console import ConsoleNotification
from kop_online_library.components.notification.file import FileNotification
from kop_online_library.components.notification.models import (
    DeliveryState, Notification, NotificationChannel, NotificationEventType,
)
from kop_online_library.components.notification.service import ChannelError, NotificationService


EVENT = NotificationEventType.BOOK_AVAILABLE
NOW = datetime(2026, 12, 22, tzinfo=UTC)


def make_notification() -> Notification:
    return Notification(
        NotificationId(uuid4()), UserId(uuid4()), EVENT,
        "Книга «Компоненты» доступна.\nПроверь каталог.",
        NotificationChannel.CONSOLE, NOW,
    )


def test_adapter_converts_notification_to_json_line():
    notification = make_notification()
    with StringIO() as stream:
        with patch.object(stream, "flush", wraps=stream.flush) as flush:
            TextStreamDeliveryAdapter(stream).deliver(notification)
            flush.assert_called_once_with()

        content = stream.getvalue()
        assert len(content.splitlines()) == 1
        assert content.endswith("\n")
        assert "Книга" in content
        assert json.loads(content) == {
            "notification_id": str(notification.notification_id),
            "recipient_id": str(notification.recipient_id),
            "event_type": EVENT.value,
            "message": notification.message,
            "channel": NotificationChannel.CONSOLE.value,
            "created_at": NOW.isoformat(),
        }
        assert not stream.closed


def assert_delivery_unknown(stream) -> None:
    try:
        TextStreamDeliveryAdapter(stream).deliver(make_notification())
    except ChannelError as error:
        assert error.code is ErrorCode.DELIVERY_ERROR
        assert error.state is DeliveryState.UNKNOWN
    else:
        raise AssertionError("Ожидался отказ передачи через адаптер")


def test_adapter_detects_incomplete_write():
    stream = Mock(spec=StringIO)
    stream.write.return_value = 1

    assert_delivery_unknown(stream)

    stream.write.assert_called_once()
    stream.flush.assert_not_called()


def test_adapter_normalizes_write_failure():
    stream = Mock(spec=StringIO)
    stream.write.side_effect = OSError("Write failed")

    assert_delivery_unknown(stream)

    stream.flush.assert_not_called()


def test_adapter_normalizes_flush_failure():
    stream = Mock(spec=StringIO)
    stream.write.side_effect = len
    stream.flush.side_effect = OSError("Flush failed")

    assert_delivery_unknown(stream)

    stream.write.assert_called_once()
    stream.flush.assert_called_once_with()


def assert_delegation(provider) -> None:
    assert not isinstance(provider, NotificationService)
    notification = make_notification()
    result = Result.success(notification)
    snapshots = [notification]

    with (
        patch.object(
            NotificationService, "send_notification",
            autospec=True, return_value=result,
        ) as send,
        patch.object(
            NotificationService, "list_history",
            autospec=True, return_value=snapshots,
        ) as history,
    ):
        actual = provider.send_notification(
            notification.recipient_id, EVENT, notification.message
        )
        assert actual is result
        assert provider.list_history() is snapshots

        service = send.call_args.args[0]
        assert isinstance(service, NotificationService)
        send.assert_called_once_with(
            service, notification.recipient_id, EVENT, notification.message
        )
        history.assert_called_once_with(service)


def test_console_delegates_to_service():
    with StringIO() as stream:
        assert_delegation(ConsoleNotification(stream))
        assert not stream.closed


def test_file_delegates_to_service(tmp_path):
    path = tmp_path / "notifications.jsonl"
    assert_delegation(FileNotification(path))
    assert not path.exists()


def test_console_resolves_default_stream_when_sending():
    provider = ConsoleNotification(clock=lambda: NOW)
    with StringIO() as stream:
        with patch("sys.stdout", stream):
            result = provider.send_notification(UserId(uuid4()), EVENT, "Книга доступна")
        assert result.is_success
        assert json.loads(stream.getvalue())["channel"] == "CONSOLE"
        assert not stream.closed
