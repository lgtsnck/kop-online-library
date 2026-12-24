"""Модели публичного контракта Notification."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from kop_library_common.errors import ErrorCode
from kop_library_common.identifiers import NotificationId, UserId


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

    def __post_init__(self) -> None:
        if not isinstance(self.status, NotificationStatus):
            raise ValueError("Invalid notification status")
        if self.created_at.utcoffset() is None:
            raise ValueError("Creation time must include timezone")
        if self.status is NotificationStatus.SENT:
            if self.sent_at is None or self.error_code is not None:
                raise ValueError("Inconsistent sent notification")
            if self.sent_at.utcoffset() is None or self.sent_at < self.created_at:
                raise ValueError("Invalid delivery time")
        elif self.status is NotificationStatus.FAILED:
            if self.sent_at is not None or not isinstance(self.error_code, ErrorCode):
                raise ValueError("Inconsistent failed notification")
        elif self.sent_at is not None or self.error_code is not None:
            raise ValueError("Inconsistent pending notification")


class DeliveryState(StrEnum):
    NOT_SENT = "NOT_SENT"
    CONFIRMED = "CONFIRMED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class DeliveryDetail:
    """Уточнение результата передачи при отказе основной операции."""

    delivery_state: DeliveryState
    notification_id: NotificationId | None = None
