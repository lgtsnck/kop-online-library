"""Адаптация текстового потока к передаче структурированных уведомлений."""

import json
from typing import TextIO

from kop_library_common.errors import ErrorCode
from .models import DeliveryState, Notification
from .service import ChannelError


class TextStreamDeliveryAdapter:
    """Преобразует Notification в строку JSON для интерфейса TextIO."""

    def __init__(self, stream: TextIO) -> None:
        self._stream = stream

    def deliver(self, notification: Notification) -> None:
        payload = {
            "notification_id": str(notification.notification_id),
            "recipient_id": str(notification.recipient_id),
            "event_type": notification.event_type.value,
            "message": notification.message,
            "channel": notification.channel.value,
            "created_at": notification.created_at.isoformat(),
        }
        line = json.dumps(payload, ensure_ascii=False) + "\n"

        # Время жизни потока определяет реализация канала, а не адаптер.
        try:
            # Частичная запись или ошибка flush не доказывают отсутствие передачи.
            if self._stream.write(line) != len(line):
                raise OSError("Incomplete notification write")
            self._stream.flush()
        except Exception as error:
            raise ChannelError(
                ErrorCode.DELIVERY_ERROR, DeliveryState.UNKNOWN,
                "Unable to confirm notification delivery",
            ) from error

