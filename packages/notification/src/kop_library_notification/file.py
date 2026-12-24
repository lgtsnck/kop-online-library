"""Реализация Notification с передачей сообщений в файл."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from kop_library_common.errors import ErrorCode
from kop_library_common.identifiers import UserId
from kop_library_common.result import Result
from .adapter import TextStreamDeliveryAdapter
from .models import (
    DeliveryState, Notification, NotificationChannel, NotificationEventType, NotificationStatus,
)
from .service import ChannelError, NotificationHistory, NotificationService, utc_now


class FileNotification:
    """Дописывает сообщения в UTF-8 файл формата JSON Lines через композицию."""

    def __init__(
        self,
        path: str | Path,
        history: NotificationHistory | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        target = Path(path)

        def deliver(notification: Notification) -> None:
            try:
                output = target.open("a", encoding="utf-8", newline="\n")
            except (OSError, ValueError) as error:
                raise ChannelError(
                    ErrorCode.CHANNEL_UNAVAILABLE, DeliveryState.NOT_SENT,
                    "File channel is unavailable",
                ) from error

            try:
                with output:
                    TextStreamDeliveryAdapter(output).deliver(notification)
            except ChannelError:
                raise
            except Exception as error:
                raise ChannelError(
                    ErrorCode.DELIVERY_ERROR, DeliveryState.UNKNOWN,
                    "Unable to confirm file delivery",
                ) from error

        self._service = NotificationService(
            NotificationChannel.FILE, deliver, history, clock
        )

    def send_notification(
        self, recipient_id: UserId, event_type: NotificationEventType, message: str,
    ) -> Result[Notification]:
        # Проверки, отправку и фиксацию истории выполняет вложенный сервис.
        return self._service.send_notification(recipient_id, event_type, message)

    def list_history(self) -> list[Notification]:
        return self._service.list_history()

    def count_history(self, status: NotificationStatus | None = None) -> int:
        return self._service.count_history(status)
