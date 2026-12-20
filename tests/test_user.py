"""Проверки контрактов и основных правил компонента User."""

from datetime import timedelta
from uuid import uuid4

import pytest

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.user.in_memory import InMemoryUser
from kop_online_library.components.user.models import (
    AccountStatus, Credentials, ProfileData, ReaderStatus, UserFilters,
)


def profile(name):
    return ProfileData(name, f"{name}@example.org")


def credentials(name):
    return Credentials(name, "demo-password")


@pytest.fixture
def users():
    return InMemoryUser(owner=(profile("owner"), credentials("owner")))


@pytest.fixture
def owner(users):
    user_id = users.activate_emergency_access(timedelta(minutes=5))
    return ActorContext(user_id, Role.SUPER_ADMIN)


@pytest.fixture
def admin(users, owner):
    result = users.create_employee(owner, profile("admin"), credentials("admin"), Role.ADMIN)
    assert result.is_success and result.data is not None
    return ActorContext(result.data, Role.ADMIN)


def test_register_reader_and_hide_hash(users):
    result = users.register_reader(profile("reader"), credentials("reader"))
    assert result.is_success and result.data is not None
    reader_id = result.data

    access = users.get_access_info(reader_id)
    assert access.role is Role.READER
    assert access.account_status is AccountStatus.ENABLED
    assert access.reader_status is ReaderStatus.ACTIVE

    public_profile = users.get_profile(ActorContext(reader_id, Role.READER)).data
    assert public_profile.user_id == reader_id
    assert not hasattr(public_profile, "password_hash")

    protected = users.get_credentials("reader")
    assert protected.user_id == reader_id
    assert protected.password_hash.startswith("pbkdf2_sha256$")
    assert credentials("reader").password not in protected.password_hash


def test_duplicate_login_and_invalid_input(users):
    assert users.register_reader(profile("reader"), credentials("Reader")).is_success
    assert users.register_reader(
        profile("other"), credentials(" reader ")
    ).error_code is ErrorCode.LOGIN_ALREADY_EXISTS
    assert users.register_reader(
        ProfileData("", "reader@example.org"), credentials("other")
    ).error_code is ErrorCode.INVALID_PROFILE
    assert users.register_reader(
        profile("other"), Credentials("other", "short")
    ).error_code is ErrorCode.INVALID_CREDENTIALS
    assert users.get_credentials("other") is None


def test_admin_permissions_and_hidden_accounts(users, owner, admin):
    librarian = users.create_employee(
        admin, profile("librarian"), credentials("librarian"), Role.LIBRARIAN
    ).data
    assert librarian is not None
    assert users.create_employee(
        admin, profile("admin2"), credentials("admin2"), Role.ADMIN
    ).error_code is ErrorCode.ACCESS_DENIED
    assert users.create_employee(
        owner, profile("owner2"), credentials("owner2"), Role.SUPER_ADMIN
    ).error_code is ErrorCode.INVALID_ROLE
    visible = users.find_users(admin, "", UserFilters()).data
    assert [entry.profile.user_id for entry in visible] == [librarian]
    assert users.set_account_status(
        admin, owner.user_id, AccountStatus.DISABLED
    ).error_code is ErrorCode.PROTECTED_ACCOUNT


def test_reader_block_is_independent_of_account_status(users, admin):
    reader_id = users.register_reader(profile("reader"), credentials("reader")).data
    assert reader_id is not None
    assert users.set_reader_status(admin, reader_id, ReaderStatus.BLOCKED).is_success
    access = users.get_access_info(reader_id)
    assert access.reader_status is ReaderStatus.BLOCKED
    assert access.account_status is AccountStatus.ENABLED
    assert users.get_profile(ActorContext(reader_id, Role.READER)).is_success
    assert users.find_readers(admin, "REA").data[0].user_id == reader_id


def test_account_disable_and_session_version(users, admin):
    reader_id = users.register_reader(profile("reader"), credentials("reader")).data
    assert reader_id is not None
    before = users.get_access_info(reader_id)
    assert users.set_account_status(admin, reader_id, AccountStatus.DISABLED).is_success
    assert users.get_profile(
        ActorContext(reader_id, Role.READER)
    ).error_code is ErrorCode.UNAUTHORIZED
    after = users.get_access_info(reader_id)
    assert after.reader_status is ReaderStatus.ACTIVE
    assert after.session_version == before.session_version + 1
    assert users.set_account_status(admin, reader_id, AccountStatus.ENABLED).is_success
    assert users.get_access_info(reader_id).session_version == after.session_version + 1


def test_last_admin_protection_and_role_audit(users, owner, admin):
    assert users.set_account_status(
        owner, admin.user_id, AccountStatus.DISABLED
    ).error_code is ErrorCode.PROTECTED_ACCOUNT
    assert users.set_user_role(
        owner, admin.user_id, Role.LIBRARIAN
    ).error_code is ErrorCode.PROTECTED_ACCOUNT
    librarian_id = users.create_employee(
        admin, profile("lib"), credentials("lib"), Role.LIBRARIAN
    ).data
    assert librarian_id is not None
    assert users.set_user_role(admin, librarian_id, Role.ADMIN).error_code is ErrorCode.ACCESS_DENIED
    assert users.set_user_role(owner, librarian_id, Role.ADMIN).is_success
    assert users.get_access_info(librarian_id).role is Role.ADMIN
    event = users.audit_entries()[-1]
    assert event.action == "role"
    assert event.target_id == librarian_id
    assert event.previous == Role.LIBRARIAN
    assert event.current == Role.ADMIN


def test_emergency_account_starts_disabled_and_closes(users):
    owner_id = users.get_credentials("owner").user_id
    assert users.get_access_info(owner_id).account_status is AccountStatus.DISABLED
    users.activate_emergency_access(timedelta(minutes=1))
    first = users.get_access_info(owner_id)
    assert first.account_status is AccountStatus.ENABLED
    users.deactivate_emergency_access()
    assert users.get_access_info(owner_id).account_status is AccountStatus.DISABLED
    users.activate_emergency_access(timedelta(minutes=1))
    second = users.get_access_info(owner_id)
    assert second.session_version > first.session_version


def test_unknown_user_is_not_a_reader(users):
    unknown = UserId(uuid4())
    assert users.get_access_info(unknown) is None
    assert users.get_reader_info(unknown) is None
    assert users.get_credentials("unknown") is None
