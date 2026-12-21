"""Модели данных компонента Reservation."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from ...common.identifiers import BookId, CopyId, HoldId, ReservationId, UserId


class ReservationStatus(StrEnum):
    ACTIVE = "ACTIVE"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    EXPIRED = "EXPIRED"


@dataclass(frozen=True, slots=True)
class Reservation:
    reservation_id: ReservationId
    reader_id: UserId
    book_id: BookId
    copy_id: CopyId
    hold_id: HoldId
    created_at: datetime
    expires_at: datetime
    status: ReservationStatus = ReservationStatus.ACTIVE
    closed_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, ReservationStatus):
            raise ValueError("Invalid reservation status")
        if self.expires_at <= self.created_at:
            raise ValueError("Expiration must follow creation")
        if (self.status is ReservationStatus.ACTIVE) != (self.closed_at is None):
            raise ValueError("Inconsistent reservation closure")
        if self.closed_at is not None and self.closed_at < self.created_at:
            raise ValueError("Closure must not precede creation")

    def is_active_at(self, now: datetime) -> bool:
        return self.status is ReservationStatus.ACTIVE and now < self.expires_at


@dataclass(frozen=True, slots=True)
class ReservationFilters:
    reader_id: UserId | None = None
    book_id: BookId | None = None
    status: ReservationStatus | None = None
