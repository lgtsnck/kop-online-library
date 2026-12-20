"""Проверки входа, проверки сессии и завершения сеанса."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.security import ActorContext, Role, SessionToken
from kop_online_library.components.authentication.in_memory import InMemoryAuthentication
from kop_online_library.components.user.in_memory import InMemoryUser
from kop_online_library.components.user.models import (
    AccountStatus, Credentials, ProfileData, ReaderStatus,
)


@dataclass
class TestClock:
    __test__ = False
    now: datetime = datetime(2026, 12, 21, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def users():
    return InMemoryUser(
        owner=(ProfileData("Владелец", "owner@example.org"), Credentials("owner", "demo-password"))
    )


@pytest.fixture
def reader(users):
    result = users.register_reader(
        ProfileData("Читатель", "reader@example.org"), Credentials("reader", "demo-password")
    )
    assert result.is_success and result.data is not None
    return result.data


@pytest.fixture
def clock():
    return TestClock()


@pytest.fixture
def auth(users, clock):
    return InMemoryAuthentication(users, users, clock=clock)


def test_successful_login_and_context(auth, reader):
    first = auth.login(Credentials("reader", "demo-password"))
    second = auth.login(Credentials("READER", "demo-password"))
    assert first.is_success and first.data is not None
    assert second.is_success and second.data is not None
    assert first.data != second.data
    context = auth.validate_session(first.data)
    assert context.is_success
    assert context.data == ActorContext(reader, Role.READER)


def test_invalid_credentials(auth, reader):
    assert auth.login(
        Credentials("reader", "incorrect")
    ).error_code is ErrorCode.INVALID_CREDENTIALS
    assert auth.login(
        Credentials("missing", "demo-password")
    ).error_code is ErrorCode.INVALID_CREDENTIALS


def test_unknown_token(auth):
    token = SessionToken("unknown")
    assert auth.validate_session(token).error_code is ErrorCode.INVALID_SESSION
    assert auth.logout(token).error_code is ErrorCode.INVALID_SESSION


def test_logout_revokes_only_selected_session(auth, reader):
    first = auth.login(Credentials("reader", "demo-password")).data
    second = auth.login(Credentials("reader", "demo-password")).data
    assert first is not None and second is not None
    assert auth.logout(first).is_success
    assert auth.validate_session(first).error_code is ErrorCode.SESSION_REVOKED
    assert auth.logout(first).error_code is ErrorCode.SESSION_REVOKED
    assert auth.validate_session(second).is_success


def test_expiration_at_exact_boundary(auth, reader, clock):
    token = auth.login(Credentials("reader", "demo-password")).data
    assert token is not None
    clock.now += timedelta(hours=1)
    assert auth.validate_session(token).error_code is ErrorCode.SESSION_EXPIRED
    assert auth.logout(token).error_code is ErrorCode.SESSION_EXPIRED


def test_reader_block_does_not_prevent_login(users, auth, reader):
    owner_id = users.activate_emergency_access(timedelta(minutes=5))
    owner = ActorContext(owner_id, Role.SUPER_ADMIN)
    token = auth.login(Credentials("reader", "demo-password")).data
    assert token is not None
    assert users.set_reader_status(owner, reader, ReaderStatus.BLOCKED).is_success
    assert auth.validate_session(token).is_success
    assert auth.login(Credentials("reader", "demo-password")).is_success


def test_disabled_and_reenabled_account_does_not_restore_session(users, auth, reader):
    owner_id = users.activate_emergency_access(timedelta(minutes=5))
    owner = ActorContext(owner_id, Role.SUPER_ADMIN)
    token = auth.login(Credentials("reader", "demo-password")).data
    assert token is not None
    assert users.set_account_status(owner, reader, AccountStatus.DISABLED).is_success
    assert auth.login(
        Credentials("reader", "demo-password")
    ).error_code is ErrorCode.ACCOUNT_DISABLED
    assert auth.validate_session(token).error_code is ErrorCode.ACCOUNT_DISABLED
    assert users.set_account_status(owner, reader, AccountStatus.ENABLED).is_success
    assert auth.validate_session(token).error_code is ErrorCode.SESSION_REVOKED
    assert auth.login(Credentials("reader", "demo-password")).is_success


def test_role_changes_are_visible_to_existing_sessions(users, auth):
    owner_id = users.activate_emergency_access(timedelta(minutes=5))
    owner = ActorContext(owner_id, Role.SUPER_ADMIN)
    employee = users.create_employee(
        owner, ProfileData("Сотрудник", "employee@example.org"),
        Credentials("employee", "demo-password"), Role.LIBRARIAN,
    ).data
    assert employee is not None
    token = auth.login(Credentials("employee", "demo-password")).data
    assert token is not None
    assert auth.validate_session(token).data.role is Role.LIBRARIAN
    assert users.set_user_role(owner, employee, Role.ADMIN).is_success
    assert auth.validate_session(token).data.role is Role.ADMIN


def test_emergency_account_requires_activation_and_relogin(users, auth):
    assert auth.login(
        Credentials("owner", "demo-password")
    ).error_code is ErrorCode.ACCOUNT_DISABLED

    users.activate_emergency_access(timedelta(minutes=5))
    old_token = auth.login(Credentials("owner", "demo-password")).data
    assert old_token is not None
    assert auth.validate_session(old_token).is_success

    users.deactivate_emergency_access()
    assert auth.validate_session(old_token).error_code is ErrorCode.ACCOUNT_DISABLED

    users.activate_emergency_access(timedelta(minutes=5))
    assert auth.validate_session(old_token).error_code is ErrorCode.SESSION_REVOKED
    assert auth.login(Credentials("owner", "demo-password")).is_success


def test_technical_failure_is_not_invalid_credentials(users):
    class BrokenCredentialReader:
        def get_credentials(self, username):
            raise RuntimeError("Storage unavailable")

    service = InMemoryAuthentication(BrokenCredentialReader(), users)
    assert service.login(
        Credentials("reader", "demo-password")
    ).error_code is ErrorCode.STORAGE_ERROR
