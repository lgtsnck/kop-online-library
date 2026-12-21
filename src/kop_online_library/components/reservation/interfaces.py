"""Публичные программные контракты компонента Reservation."""

from typing import Protocol

from ...common.identifiers import BookId, CopyId, ReservationId, UserId
from ...common.result import Result
from ...common.security import ActorContext
from .models import Reservation, ReservationFilters


CONTRACT_VERSION = "1.0.0"


class ReservationService(Protocol):
    def create_reservation(
        self, actor: ActorContext, book_id: BookId
    ) -> Result[Reservation]: ...

    def get_reservation(
        self, actor: ActorContext, reservation_id: ReservationId
    ) -> Result[Reservation]: ...

    def list_reservations(
        self, actor: ActorContext, filters: ReservationFilters
    ) -> Result[list[Reservation]]: ...

    def cancel_reservation(
        self, actor: ActorContext, reservation_id: ReservationId
    ) -> Result[None]: ...


class ReservationLookup(Protocol):
    def find_active_by_copy(self, copy_id: CopyId) -> Reservation | None: ...

    def find_active_by_reader_book(
        self, reader_id: UserId, book_id: BookId
    ) -> Reservation | None: ...


class ReservationLifecycle(Protocol):
    def complete_reservation(self, reservation_id: ReservationId) -> Result[None]: ...

    def expire_reservations(
        self, book_ids: list[BookId] | None = None
    ) -> Result[int]: ...
