"""Общий контракт отправки и фиксации истории уведомлений."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
import json
from threading import RLock
from typing import Protocol, TextIO
from uuid import UUID, uuid4

from ...common.errors import ErrorCode
from ...common.identifiers import NotificationId, UserId
from ...common.result import Result
from .models import (
    DeliveryDetail, DeliveryState, Notification, NotificationChannel,
    NotificationEventType, NotificationStatus,
)


def utc_now() -> datetime:
    return datetime.now(UTC)


class NotificationHistory(Protocol):
    """Внутренний интерфейс хранения истории, не публичный API компонента."""

    def insert(self, notification: Notification) -> None: ...

    def replace(self, notification: Notification) -> None: ...

    def list_all(self) -> list[Notification]: ...


class InMemoryNotificationHistory:
    """Хранит неизменяемые снимки записей с проверкой переходов состояния."""

    def __init__(self) -> None:
        self._records: dict[NotificationId, Notification] = {}
        self._lock = RLock()

    def insert(self, notification: Notification) -> None:
        with self._lock:
            if notification.notification_id in self._records:
                raise ValueError("Duplicate notification ID")
            if notification.status is not NotificationStatus.PENDING:
                raise ValueError("New notification must be pending")
            self._records[notification.notification_id] = notification

    def replace(self, notification: Notification) -> None:
        with self._lock:
            previous = self._records.get(notification.notification_id)
            if (
                previous is None
                or previous.status is not NotificationStatus.PENDING
                or notification.status not in (NotificationStatus.SENT, NotificationStatus.FAILED)
            ):
                raise ValueError("Invalid notification transition")
            expected = replace(
                previous, status=notification.status,
                sent_at=notification.sent_at, error_code=notification.error_code,
            )
            if expected != notification:
                raise ValueError("Notification content cannot change")
            self._records[notification.notification_id] = notification

    def list_all(self) -> list[Notification]:
        with self._lock:
            return list(self._records.values())


class ChannelError(RuntimeError):
    """Отказ канала с известным или неопределённым результатом передачи."""

    def __init__(self, code: ErrorCode, state: DeliveryState, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.state = state


def write_message(stream: TextIO, notification: Notification) -> None:
    """Передаёт каналу одну строку JSON с неизменяемыми данными сообщения."""
    payload = {
        "notification_id": str(notification.notification_id),
        "recipient_id": str(notification.recipient_id),
        "event_type": notification.event_type.value,
        "message": notification.message,
        "channel": notification.channel.value,
        "created_at": notification.created_at.isoformat(),
    }
    line = json.dumps(payload, ensure_ascii=False) + "\n"
    try:
        # Частичная запись или ошибка flush не доказывают отсутствие передачи.
        if stream.write(line) != len(line):
            raise OSError("Incomplete notification write")
        stream.flush()
    except Exception as error:
        raise ChannelError(
            ErrorCode.DELIVERY_ERROR, DeliveryState.UNKNOWN,
            "Unable to confirm notification delivery",
        ) from error


class NotificationService:
    """Выполняет общую бизнес-логику независимо от выбранного канала."""

    def __init__(
        self,
        channel: NotificationChannel,
        deliver: Callable[[Notification], None],
        history: NotificationHistory | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._channel = channel
        self._deliver = deliver
        self._history = history if history is not None else InMemoryNotificationHistory()
        self._clock = clock
        self._lock = RLock()

    @staticmethod
    def _failure(
        code: ErrorCode,
        message: str,
        state: DeliveryState,
        notification_id: NotificationId | None = None,
    ) -> Result[Notification]:
        return Result[Notification].failure(
            code, message, detail=DeliveryDetail(state, notification_id)
        )

    def send_notification(
        self, recipient_id: UserId, event_type: NotificationEventType, message: str
    ) -> Result[Notification]:
        if not isinstance(recipient_id, UUID):
            return self._failure(
                ErrorCode.INVALID_RECIPIENT_ID, "Invalid recipient ID", DeliveryState.NOT_SENT
            )
        if not isinstance(event_type, NotificationEventType):
            return self._failure(
                ErrorCode.INVALID_EVENT_TYPE, "Invalid event type", DeliveryState.NOT_SENT
            )
        if not isinstance(message, str) or not message.strip():
            return self._failure(
                ErrorCode.EMPTY_MESSAGE, "Notification message is empty", DeliveryState.NOT_SENT
            )

        with self._lock:
            notification_id = NotificationId(uuid4())
            try:
                pending = Notification(
                    notification_id, recipient_id, event_type, message,
                    self._channel, self._clock(),
                )
                self._history.insert(pending)
            except Exception:
                # Не отправляем сообщение без предварительной фиксации истории.
                return self._failure(
                    ErrorCode.STORAGE_ERROR, "Unable to record pending notification",
                    DeliveryState.NOT_SENT, notification_id,
                )

            try:
                self._deliver(pending)
            except ChannelError as error:
                return self._record_delivery_failure(pending, error.code, error.state, str(error))
            except Exception:
                return self._record_delivery_failure(
                    pending, ErrorCode.DELIVERY_ERROR, DeliveryState.UNKNOWN,
                    "Unable to confirm notification delivery",
                )

            try:
                sent = replace(
                    pending, status=NotificationStatus.SENT, sent_at=self._clock()
                )
                self._history.replace(sent)
            except Exception:
                # Канал подтвердил передачу, но сохранить её результат не удалось.
                return self._failure(
                    ErrorCode.STORAGE_ERROR, "Delivery confirmed, history update failed",
                    DeliveryState.CONFIRMED, notification_id,
                )
            return Result[Notification].success(sent)

    def _record_delivery_failure(
        self, pending: Notification, code: ErrorCode, state: DeliveryState, message: str
    ) -> Result[Notification]:
        try:
            failed = replace(pending, status=NotificationStatus.FAILED, error_code=code)
            self._history.replace(failed)
        except Exception:
            return self._failure(
                ErrorCode.STORAGE_ERROR, "Delivery failed, history update failed",
                state, pending.notification_id,
            )
        return self._failure(code, message, state, pending.notification_id)

    def list_history(self) -> list[Notification]:
        """Возвращает снимок истории для доверенной диагностики и тестов."""
        with self._lock:
            return self._history.list_all()
