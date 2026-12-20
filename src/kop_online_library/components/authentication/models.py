"""Модели данных компонента Authentication."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from ...common.identifiers import UserId


class SessionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    REVOKED = "REVOKED"


@dataclass(frozen=True, slots=True)
class Session:
    session_id: UUID
    user_id: UserId
    created_at: datetime
    expires_at: datetime
    session_version: int
    status: SessionStatus = SessionStatus.ACTIVE
