"""Реализация Notification с выводом сообщений в консоль."""

from collections.abc import Callable
from datetime import datetime
import sys
from typing import TextIO

from ...common.errors import ErrorCode
from .models import DeliveryState, Notification, NotificationChannel
from .service import (
    ChannelError, NotificationHistory, NotificationService, utc_now, write_message,
)


class ConsoleNotification(NotificationService):
    """Передаёт сообщения в настроенный текстовый поток."""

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
            write_message(output, notification)

        super().__init__(NotificationChannel.CONSOLE, deliver, history, clock)
