from typing import NewType
from uuid import UUID


BookId = NewType("BookId", UUID)
CopyId = NewType("CopyId", UUID)
UserId = NewType("UserId", UUID)
ReservationId = NewType("ReservationId", UUID)
HoldId = NewType("HoldId", UUID)
LoanId = NewType("LoanId", UUID)
NotificationId = NewType("NotificationId", UUID)