"""Публичный программный контракт компонента Notification."""

from typing import Protocol

from ...common.identifiers import UserId
from ...common.result import Result
from .models import Notification, NotificationEventType


CONTRACT_VERSION = "1.0.0"


class NotificationSender(Protocol):
    def send_notification(
        self, recipient_id: UserId, event_type: NotificationEventType, message: str
    ) -> Result[Notification]: ...
