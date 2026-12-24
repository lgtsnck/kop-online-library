"""Публичный программный контракт компонента Notification."""

from typing import Protocol

from kop_library_common.identifiers import UserId
from kop_library_common.result import Result
from .models import Notification, NotificationEventType, NotificationStatus


CONTRACT_VERSION = "1.1.0"


class NotificationSender(Protocol):
    def send_notification(
        self, recipient_id: UserId, event_type: NotificationEventType, message: str
    ) -> Result[Notification]: ...


class NotificationStatistics(Protocol):
    """Дополнительный контракт чтения статистики отправки."""

    def count_history(self, status: NotificationStatus | None = None) -> int: ...
