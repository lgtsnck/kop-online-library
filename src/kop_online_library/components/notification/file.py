"""Реализация Notification с передачей сообщений в файл."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from ...common.errors import ErrorCode
from .models import DeliveryState, Notification, NotificationChannel
from .service import (
    ChannelError, NotificationHistory, NotificationService, utc_now, write_message,
)


class FileNotification(NotificationService):
    """Дописывает сообщения в UTF-8 файл формата JSON Lines."""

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
                    write_message(output, notification)
            except ChannelError:
                raise
            except Exception as error:
                raise ChannelError(
                    ErrorCode.DELIVERY_ERROR, DeliveryState.UNKNOWN,
                    "Unable to confirm file delivery",
                ) from error

        super().__init__(NotificationChannel.FILE, deliver, history, clock)
