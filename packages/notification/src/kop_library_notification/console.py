"""Реализация Notification с выводом сообщений в консоль."""

from collections.abc import Callable
from datetime import datetime
import sys
from typing import TextIO

from kop_library_common.errors import ErrorCode
from kop_library_common.identifiers import UserId
from kop_library_common.result import Result
from .adapter import TextStreamDeliveryAdapter
from .models import (
    DeliveryState, Notification, NotificationChannel, NotificationEventType, NotificationStatus,
)
from .service import ChannelError, NotificationHistory, NotificationService, utc_now


class ConsoleNotification:
    """Передаёт сообщения в настроенный текстовый поток через композицию."""

    def __init__(
        self,
        stream: TextIO | None = None,
        history: NotificationHistory | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        def deliver(notification: Notification) -> None:
            output = stream if stream is not None else sys.stdout
            if output is None or output.closed:
                raise ChannelError(
                    ErrorCode.CHANNEL_UNAVAILABLE, DeliveryState.NOT_SENT,
                    "Console channel is unavailable",
                )
            TextStreamDeliveryAdapter(output).deliver(notification)

        self._service = NotificationService(
            NotificationChannel.CONSOLE, deliver, history, clock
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
