"""Модели данных компонента Inventory."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from ...common.identifiers import BookId, CopyId, HoldId


class CopyStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    HELD = "HELD"
    ON_LOAN = "ON_LOAN"
    WITHDRAWN = "WITHDRAWN"


@dataclass(frozen=True, slots=True)
class BookCopy:
    copy_id: CopyId
    book_id: BookId
    inventory_number: str
    location: str
    status: CopyStatus = CopyStatus.AVAILABLE
    hold_id: HoldId | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, CopyStatus):
            raise ValueError("Invalid copy status")
        if (self.status is CopyStatus.HELD) != (self.hold_id is not None):
            raise ValueError("Inconsistent copy hold")


@dataclass(frozen=True, slots=True)
class HoldInfo:
    hold_id: HoldId
    copy_id: CopyId


@dataclass(frozen=True, slots=True)
class BookAvailable:
    event_id: UUID
    book_id: BookId
    occurred_at: datetime
    available_count: int
