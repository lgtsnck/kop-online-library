"""Модели данных компонента User."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ...common.identifiers import UserId
from ...common.security import Role


class AccountStatus(StrEnum):
    ENABLED = "ENABLED"
    DISABLED = "DISABLED"


class ReaderStatus(StrEnum):
    ACTIVE = "ACTIVE"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True, slots=True)
class ProfileData:
    full_name: str
    email: str


@dataclass(frozen=True, slots=True)
class Credentials:
    username: str
    password: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Profile:
    user_id: UserId
    username: str
    full_name: str
    email: str


@dataclass(frozen=True, slots=True)
class AccessInfo:
    user_id: UserId
    role: Role
    account_status: AccountStatus
    reader_status: ReaderStatus | None = None
    session_version: int = 0


@dataclass(frozen=True, slots=True)
class ReaderInfo:
    user_id: UserId
    full_name: str
    email: str
    account_status: AccountStatus
    reader_status: ReaderStatus


@dataclass(frozen=True, slots=True)
class UserInfo:
    profile: Profile
    access: AccessInfo


@dataclass(frozen=True, slots=True)
class CredentialData:
    user_id: UserId
    password_hash: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class UserFilters:
    role: Role | None = None
    account_status: AccountStatus | None = None
    reader_status: ReaderStatus | None = None


@dataclass(frozen=True, slots=True)
class AuditEntry:
    actor_id: UserId | None
    target_id: UserId
    action: str
    previous: str
    current: str
    occurred_at: datetime
