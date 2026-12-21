"""Публичные программные контракты компонента Inventory."""

from typing import Protocol

from ...common.identifiers import BookId, CopyId, HoldId, UserId
from ...common.result import Result
from ...common.security import ActorContext
from .models import BookCopy, HoldInfo


CONTRACT_VERSION = "1.0.0"


class InventoryReader(Protocol):
    def get_copy(self, copy_id: CopyId) -> BookCopy | None: ...

    def list_copies(self, book_id: BookId) -> list[BookCopy]: ...

    def get_available_count(self, book_id: BookId) -> int: ...

    def list_available_copies(self, book_id: BookId) -> list[BookCopy]: ...


class InventoryManager(Protocol):
    def add_copy(
        self, actor: ActorContext, book_id: BookId,
        inventory_number: str, location: str,
    ) -> Result[BookCopy]: ...

    def update_location(
        self, actor: ActorContext, copy_id: CopyId, location: str
    ) -> Result[None]: ...

    def withdraw_copy(
        self, actor: ActorContext, copy_id: CopyId
    ) -> Result[None]: ...


class InventoryAllocation(Protocol):
    def reserve_copy(
        self, book_id: BookId, reader_id: UserId
    ) -> Result[HoldInfo]: ...

    def release_copy(self, hold_id: HoldId) -> Result[None]: ...

    def issue_copy(
        self, copy_id: CopyId, hold_id: HoldId | None = None
    ) -> Result[None]: ...

    def return_copy(self, copy_id: CopyId) -> Result[None]: ...
