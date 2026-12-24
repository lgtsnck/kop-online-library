"""Публичный программный контракт компонента Notification."""

from typing import Protocol

from kop_library_common.identifiers import UserId
from kop_library_common.result import Result
from .models import Notification, NotificationEventType


CONTRACT_VERSION = "1.0.0"


class NotificationSender(Protocol):
    def send_notification(
        self, recipient_id: UserId, event_type: NotificationEventType, message: str
    ) -> Result[Notification]: ...
