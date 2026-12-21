"""Модели публичного контракта Notification."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from ...common.errors import ErrorCode
from ...common.identifiers import NotificationId, UserId


class NotificationEventType(StrEnum):
    RESERVATION_CREATED = "RESERVATION_CREATED"
    RESERVATION_CANCELLED = "RESERVATION_CANCELLED"
    RESERVATION_EXPIRED = "RESERVATION_EXPIRED"
    BOOK_ISSUED = "BOOK_ISSUED"
    BOOK_RETURNED = "BOOK_RETURNED"
    BOOK_AVAILABLE = "BOOK_AVAILABLE"


class NotificationChannel(StrEnum):
    CONSOLE = "CONSOLE"
    FILE = "FILE"


class NotificationStatus(StrEnum):
    PENDING = "PENDING"
    SENT = "SENT"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class Notification:
    notification_id: NotificationId
    recipient_id: UserId
    event_type: NotificationEventType
    message: str
    channel: NotificationChannel
    created_at: datetime
    status: NotificationStatus = NotificationStatus.PENDING
    sent_at: datetime | None = None
    error_code: ErrorCode | None = None
