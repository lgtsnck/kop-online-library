"""Учебная реализация User с хранением данных в памяти."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, UTC
from hashlib import pbkdf2_hmac
from secrets import token_bytes
from threading import RLock
from uuid import UUID, uuid4

from ...common.errors import ErrorCode
from ...common.identifiers import UserId
from ...common.result import Result
from ...common.security import ActorContext, Role
from .models import (
    AccessInfo, AccountStatus, AuditEntry, CredentialData, Credentials,
    Profile, ProfileData, ReaderInfo, ReaderStatus, UserFilters, UserInfo,
)


@dataclass(frozen=True, slots=True)
class _Account:
    profile: Profile
    access: AccessInfo
    password_hash: str = field(repr=False)
    emergency_until: datetime | None = None


def _normalized(value: str) -> str:
    return value.strip().casefold()


def _hash_password(password: str) -> str:
    """Сохраняет алгоритм, число итераций, соль и результат хеширования."""
    iterations = 600_000
    salt = token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def _valid_profile(profile: ProfileData) -> bool:
    return (
        isinstance(profile, ProfileData)
        and isinstance(profile.full_name, str)
        and bool(profile.full_name.strip())
        and isinstance(profile.email, str)
        and "@" in profile.email.strip()
        and all(profile.email.strip().split("@", 1))
    )


def _valid_credentials(credentials: Credentials) -> bool:
    return (
        isinstance(credentials, Credentials)
        and isinstance(credentials.username, str)
        and bool(credentials.username.strip())
        and isinstance(credentials.password, str)
        and len(credentials.password) >= 8
    )


class InMemoryUser:
    """Владеет учётными записями, статусами и журналом изменений."""

    def __init__(
        self, owner: tuple[ProfileData, Credentials] | None = None
    ) -> None:
        self._accounts: dict[UserId, _Account] = {}
        self._audit: list[AuditEntry] = []
        self._lock = RLock()
        self._owner_id: UserId | None = None
        # Владелец задаётся только при технической инициализации.
        if owner is not None:
            result = self._create(*owner, Role.SUPER_ADMIN, AccountStatus.DISABLED)
            if not result.is_success:
                raise ValueError(result.error_message)
            self._owner_id = result.data

    def _create(
        self, profile: ProfileData, credentials: Credentials,
        role: Role, status: AccountStatus = AccountStatus.ENABLED,
    ) -> Result[UserId]:
        if not _valid_profile(profile):
            return Result[UserId].failure(ErrorCode.INVALID_PROFILE, "Invalid profile")
        if not _valid_credentials(credentials):
            return Result[UserId].failure(
                ErrorCode.INVALID_CREDENTIALS, "Invalid registration credentials"
            )
        username = _normalized(credentials.username)
        with self._lock:
            if any(a.profile.username == username for a in self._accounts.values()):
                return Result[UserId].failure(
                    ErrorCode.LOGIN_ALREADY_EXISTS, "Login already exists"
                )
            user_id = UserId(uuid4())
            while user_id in self._accounts:
                user_id = UserId(uuid4())
            access = AccessInfo(
                user_id, role, status,
                ReaderStatus.ACTIVE if role is Role.READER else None,
            )
            account = _Account(
                Profile(user_id, username, profile.full_name.strip(), profile.email.strip()),
                access,
                _hash_password(credentials.password),
            )
            self._accounts[user_id] = account
            return Result[UserId].success(user_id)

    def _effective_access(self, account: _Account) -> AccessInfo:
        if account.access.role is Role.SUPER_ADMIN and (
            account.emergency_until is None
            or datetime.now(UTC) >= account.emergency_until
        ):
            return replace(account.access, account_status=AccountStatus.DISABLED)
        return account.access

    def _actor_account(self, actor: ActorContext) -> _Account | None:
        if not isinstance(actor, ActorContext) or not isinstance(actor.user_id, UUID):
            return None
        account = self._accounts.get(actor.user_id)
        if account is None:
            return None
        access = self._effective_access(account)
        if access.account_status is not AccountStatus.ENABLED or access.role is not actor.role:
            return None
        return account

    def _authorize(
        self, actor: ActorContext, roles: tuple[Role, ...]
    ) -> ErrorCode | None:
        if self._actor_account(actor) is None:
            return ErrorCode.UNAUTHORIZED
        if actor.role not in roles:
            return ErrorCode.ACCESS_DENIED
        return None

    def _change(
        self, account: _Account, updated: _Account, actor_id: UserId | None,
        action: str, previous: str, current: str,
    ) -> None:
        # Изменение записи и добавление аудита выполняются под одной блокировкой.
        audit = AuditEntry(
            actor_id, account.profile.user_id, action,
            previous, current, datetime.now(UTC),
        )
        self._audit.append(audit)
        self._accounts[account.profile.user_id] = updated

    def _last_enabled_admin(self, account: _Account) -> bool:
        return (
            account.access.role is Role.ADMIN
            and account.access.account_status is AccountStatus.ENABLED
            and sum(
                a.access.role is Role.ADMIN
                and a.access.account_status is AccountStatus.ENABLED
                for a in self._accounts.values()
            ) == 1
        )

    @staticmethod
    def _reader_info(account: _Account) -> ReaderInfo:
        status = account.access.reader_status
        assert status is not None
        return ReaderInfo(
            account.profile.user_id, account.profile.full_name, account.profile.email,
            account.access.account_status, status,
        )

    @staticmethod
    def _matches(account: _Account, query: str) -> bool:
        return any(
            query in _normalized(value)
            for value in (account.profile.username, account.profile.full_name, account.profile.email)
        )

    def register_reader(
        self, profile: ProfileData, credentials: Credentials
    ) -> Result[UserId]:
        return self._create(profile, credentials, Role.READER)

    def get_profile(self, actor: ActorContext) -> Result[Profile]:
        with self._lock:
            account = self._actor_account(actor)
            if account is None:
                return Result[Profile].failure(
                    ErrorCode.UNAUTHORIZED, "A valid actor context is required"
                )
            return Result[Profile].success(account.profile)

    def get_reader_info(self, reader_id: UserId) -> ReaderInfo | None:
        if not isinstance(reader_id, UUID):
            raise ValueError("Invalid user ID")
        with self._lock:
            account = self._accounts.get(reader_id)
            if account is None or account.access.role is not Role.READER:
                return None
            return self._reader_info(account)

    def get_access_info(self, user_id: UserId) -> AccessInfo | None:
        if not isinstance(user_id, UUID):
            raise ValueError("Invalid user ID")
        with self._lock:
            account = self._accounts.get(user_id)
            return self._effective_access(account) if account is not None else None

    def find_readers(
        self, actor: ActorContext, query: str
    ) -> Result[list[ReaderInfo]]:
        with self._lock:
            error = self._authorize(actor, (Role.LIBRARIAN, Role.ADMIN, Role.SUPER_ADMIN))
            if error is not None:
                return Result[list[ReaderInfo]].failure(error, "Reader search denied")
            if not isinstance(query, str):
                return Result[list[ReaderInfo]].failure(
                    ErrorCode.INVALID_FILTERS, "Invalid query"
                )
            readers = [
                self._reader_info(a) for a in self._accounts.values()
                if a.access.role is Role.READER and self._matches(a, _normalized(query))
            ]
            return Result[list[ReaderInfo]].success(
                sorted(readers, key=lambda a: (a.full_name.casefold(), a.user_id.hex))
            )

    def get_credentials(self, username: str) -> CredentialData | None:
        if not isinstance(username, str) or not username.strip():
            raise ValueError("Invalid username")
        with self._lock:
            for account in self._accounts.values():
                if account.profile.username == _normalized(username):
                    return CredentialData(account.profile.user_id, account.password_hash)
            return None

    def create_employee(
        self, actor: ActorContext, profile: ProfileData,
        credentials: Credentials, role: Role,
    ) -> Result[UserId]:
        with self._lock:
            error = self._authorize(actor, (Role.ADMIN, Role.SUPER_ADMIN))
            if error is not None:
                return Result[UserId].failure(error, "Employee creation denied")
            if not isinstance(role, Role) or role not in (Role.LIBRARIAN, Role.ADMIN):
                return Result[UserId].failure(ErrorCode.INVALID_ROLE, "Invalid employee role")
            if role is Role.ADMIN and actor.role is not Role.SUPER_ADMIN:
                return Result[UserId].failure(ErrorCode.ACCESS_DENIED, "Admin creation denied")
            return self._create(profile, credentials, role)

    def set_account_status(
        self, actor: ActorContext, user_id: UserId, status: AccountStatus
    ) -> Result[None]:
        with self._lock:
            error = self._authorize(actor, (Role.ADMIN, Role.SUPER_ADMIN))
            if error is not None:
                return Result[None].failure(error, "Account status change denied")
            if not isinstance(user_id, UUID):
                return Result[None].failure(ErrorCode.INVALID_USER_ID, "Invalid user ID")
            if not isinstance(status, AccountStatus):
                return Result[None].failure(ErrorCode.INVALID_STATUS, "Invalid account status")
            account = self._accounts.get(user_id)
            if account is None:
                return Result[None].failure(ErrorCode.USER_NOT_FOUND, "User not found")
            role = account.access.role
            if role is Role.SUPER_ADMIN or (actor.role is Role.ADMIN and role is Role.ADMIN):
                return Result[None].failure(ErrorCode.PROTECTED_ACCOUNT, "Protected account")
            if status is AccountStatus.DISABLED and self._last_enabled_admin(account):
                return Result[None].failure(ErrorCode.PROTECTED_ACCOUNT, "Last enabled administrator")
            if status is account.access.account_status:
                return Result[None].success(None)
            access = replace(
                account.access, account_status=status,
                session_version=account.access.session_version + 1,
            )
            self._change(
                account, replace(account, access=access), actor.user_id,
                "account_status", account.access.account_status, status,
            )
            return Result[None].success(None)

    def set_reader_status(
        self, actor: ActorContext, reader_id: UserId, status: ReaderStatus
    ) -> Result[None]:
        with self._lock:
            error = self._authorize(actor, (Role.LIBRARIAN, Role.ADMIN, Role.SUPER_ADMIN))
            if error is not None:
                return Result[None].failure(error, "Reader status change denied")
            if not isinstance(reader_id, UUID):
                return Result[None].failure(ErrorCode.INVALID_USER_ID, "Invalid user ID")
            if not isinstance(status, ReaderStatus):
                return Result[None].failure(ErrorCode.INVALID_STATUS, "Invalid reader status")
            account = self._accounts.get(reader_id)
            if account is None or account.access.role is not Role.READER:
                return Result[None].failure(ErrorCode.READER_NOT_FOUND, "Reader not found")
            previous = account.access.reader_status
            if previous is status:
                return Result[None].success(None)
            access = replace(account.access, reader_status=status)
            self._change(
                account, replace(account, access=access), actor.user_id,
                "reader_status", str(previous), status,
            )
            return Result[None].success(None)

    def set_user_role(
        self, actor: ActorContext, user_id: UserId, role: Role
    ) -> Result[None]:
        with self._lock:
            error = self._authorize(actor, (Role.SUPER_ADMIN,))
            if error is not None:
                return Result[None].failure(error, "Role change denied")
            if not isinstance(user_id, UUID):
                return Result[None].failure(ErrorCode.INVALID_USER_ID, "Invalid user ID")
            account = self._accounts.get(user_id)
            if account is None:
                return Result[None].failure(ErrorCode.USER_NOT_FOUND, "User not found")
            if account.access.role is Role.SUPER_ADMIN:
                return Result[None].failure(ErrorCode.PROTECTED_ACCOUNT, "Protected account")
            if (
                not isinstance(role, Role)
                or role not in (Role.ADMIN, Role.LIBRARIAN)
                or account.access.role not in (Role.ADMIN, Role.LIBRARIAN)
            ):
                return Result[None].failure(ErrorCode.INVALID_ROLE, "Invalid role transition")
            if role is account.access.role:
                return Result[None].success(None)
            if self._last_enabled_admin(account):
                return Result[None].failure(ErrorCode.PROTECTED_ACCOUNT, "Last enabled administrator")
            access = replace(account.access, role=role)
            self._change(
                account, replace(account, access=access), actor.user_id,
                "role", account.access.role, role,
            )
            return Result[None].success(None)

    def find_users(
        self, actor: ActorContext, query: str, filters: UserFilters
    ) -> Result[list[UserInfo]]:
        with self._lock:
            error = self._authorize(actor, (Role.ADMIN, Role.SUPER_ADMIN))
            if error is not None:
                return Result[list[UserInfo]].failure(error, "User search denied")
            if (
                not isinstance(query, str)
                or not isinstance(filters, UserFilters)
                or (filters.role is not None and not isinstance(filters.role, Role))
                or (filters.account_status is not None and not isinstance(filters.account_status, AccountStatus))
                or (filters.reader_status is not None and not isinstance(filters.reader_status, ReaderStatus))
            ):
                return Result[list[UserInfo]].failure(ErrorCode.INVALID_FILTERS, "Invalid filters")
            users: list[UserInfo] = []
            for account in self._accounts.values():
                access = self._effective_access(account)
                if actor.role is Role.ADMIN and access.role not in (Role.READER, Role.LIBRARIAN):
                    continue
                if not self._matches(account, _normalized(query)):
                    continue
                if filters.role is not None and filters.role is not access.role:
                    continue
                if filters.account_status is not None and filters.account_status is not access.account_status:
                    continue
                if filters.reader_status is not None and filters.reader_status is not access.reader_status:
                    continue
                users.append(UserInfo(account.profile, access))
            return Result[list[UserInfo]].success(
                sorted(users, key=lambda a: a.profile.username)
            )

    def activate_emergency_access(self, duration: timedelta) -> UserId:
        """Техническая операция для локальной демонстрации, не часть публичного API."""
        if duration <= timedelta(0):
            raise ValueError("Invalid emergency access duration")
        with self._lock:
            if self._owner_id is None:
                raise RuntimeError("Owner account was not initialized")
            account = self._accounts[self._owner_id]
            previous = self._effective_access(account).account_status
            access = replace(
                account.access, account_status=AccountStatus.ENABLED,
                session_version=account.access.session_version + 1,
            )
            self._change(
                account,
                replace(account, access=access, emergency_until=datetime.now(UTC) + duration),
                None, "emergency_activation", previous, AccountStatus.ENABLED,
            )
            return self._owner_id

    def deactivate_emergency_access(self) -> None:
        """Техническое закрытие аварийного доступа."""
        with self._lock:
            if self._owner_id is None:
                return
            account = self._accounts[self._owner_id]
            access = replace(
                account.access, account_status=AccountStatus.DISABLED,
                session_version=account.access.session_version + 1,
            )
            self._change(
                account, replace(account, access=access, emergency_until=None),
                None, "emergency_deactivation", account.access.account_status,
                AccountStatus.DISABLED,
            )

    def audit_entries(self) -> tuple[AuditEntry, ...]:
        """Внутренний снимок журнала для проверок и технического аудита."""
        with self._lock:
            return tuple(self._audit)
