"""Публичные программные контракты компонента User."""

from typing import Protocol

from ...common.identifiers import UserId
from ...common.result import Result
from ...common.security import ActorContext, Role
from .models import (
    AccessInfo,
    AccountStatus,
    CredentialData,
    Credentials,
    Profile,
    ProfileData,
    ReaderInfo,
    ReaderStatus,
    UserFilters,
    UserInfo,
)


CONTRACT_VERSION = "1.0.0"


class UserProfile(Protocol):
    def register_reader(
        self, profile: ProfileData, credentials: Credentials
    ) -> Result[UserId]: ...

    def get_profile(self, actor: ActorContext) -> Result[Profile]: ...


class UserDirectory(Protocol):
    def get_reader_info(self, reader_id: UserId) -> ReaderInfo | None: ...

    def find_readers(
        self, actor: ActorContext, query: str
    ) -> Result[list[ReaderInfo]]: ...

    def get_access_info(self, user_id: UserId) -> AccessInfo | None: ...


class UserAdministration(Protocol):
    def create_employee(
        self,
        actor: ActorContext,
        profile: ProfileData,
        credentials: Credentials,
        role: Role,
    ) -> Result[UserId]: ...

    def set_account_status(
        self, actor: ActorContext, user_id: UserId, status: AccountStatus
    ) -> Result[None]: ...

    def set_reader_status(
        self, actor: ActorContext, reader_id: UserId, status: ReaderStatus
    ) -> Result[None]: ...

    def set_user_role(
        self, actor: ActorContext, user_id: UserId, role: Role
    ) -> Result[None]: ...

    def find_users(
        self, actor: ActorContext, query: str, filters: UserFilters
    ) -> Result[list[UserInfo]]: ...


class CredentialReader(Protocol):
    def get_credentials(self, username: str) -> CredentialData | None: ...
