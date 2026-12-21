"""Модели данных компонента Loan."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from ...common.identifiers import CopyId, LoanId, ReservationId, UserId


class LoanStatus(StrEnum):
    ACTIVE = "ACTIVE"
    RETURNED = "RETURNED"


@dataclass(frozen=True, slots=True)
class Loan:
    loan_id: LoanId
    reader_id: UserId
    copy_id: CopyId
    reservation_id: ReservationId | None
    issued_by: UserId
    issued_at: datetime
    status: LoanStatus = LoanStatus.ACTIVE
    returned_by: UserId | None = None
    returned_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.status, LoanStatus):
            raise ValueError("Invalid loan status")
        if self.issued_at.utcoffset() is None:
            raise ValueError("Issue time must include timezone")
        if self.status is LoanStatus.ACTIVE:
            if self.returned_at is not None or self.returned_by is not None:
                raise ValueError("Active loan cannot contain return data")
        else:
            if self.returned_at is None or self.returned_by is None:
                raise ValueError("Return data is required")
            if self.returned_at.utcoffset() is None or self.returned_at < self.issued_at:
                raise ValueError("Invalid return time")


@dataclass(frozen=True, slots=True)
class LoanFilters:
    reader_id: UserId | None = None
    copy_id: CopyId | None = None
    status: LoanStatus | None = None
