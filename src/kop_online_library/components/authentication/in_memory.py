"""Учебная реализация Authentication с хранением сессий в памяти."""

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
from secrets import token_urlsafe
from threading import RLock
from uuid import uuid4

from ...common.errors import ErrorCode
from ...common.result import Result
from ...common.security import ActorContext, SessionToken
from ..user.interfaces import CredentialReader, UserDirectory
from ..user.models import AccountStatus, Credentials
from .models import Session, SessionStatus


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _token_key(token: str) -> str:
    """В хранилище используется отпечаток токена, а не сам токен."""
    return sha256(token.encode("utf-8")).hexdigest()


def _verify_password(password: str, password_hash: str) -> bool:
    """Проверяет пароль по формату хеша, установленному компонентом User."""
    algorithm, iterations_text, salt_hex, digest_hex = password_hash.split("$")
    iterations = int(iterations_text)
    salt = bytes.fromhex(salt_hex)
    expected = bytes.fromhex(digest_hex)

    if (
        algorithm != "pbkdf2_sha256"
        or iterations != 600_000
        or len(salt) != 16
        or len(expected) != 32
    ):
        raise ValueError("Invalid password hash format")

    actual = pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return compare_digest(actual, expected)


class InMemoryAuthentication:
    """Проверяет личность и управляет жизненным циклом сессий."""

    def __init__(
        self,
        credential_reader: CredentialReader,
        user_directory: UserDirectory,
        session_ttl: timedelta = timedelta(hours=1),
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if session_ttl <= timedelta(0):
            raise ValueError("Session lifetime must be positive")

        self._credential_reader = credential_reader
        self._user_directory = user_directory
        self._session_ttl = session_ttl
        self._clock = clock
        self._sessions: dict[str, Session] = {}
        self._lock = RLock()

    def login(self, credentials: Credentials) -> Result[SessionToken]:
        if (
            not isinstance(credentials, Credentials)
            or not isinstance(credentials.username, str)
            or not credentials.username.strip()
            or not isinstance(credentials.password, str)
            or not credentials.password
        ):
            return Result[SessionToken].failure(
                ErrorCode.INVALID_CREDENTIALS, "Invalid credentials"
            )

        try:
            stored = self._credential_reader.get_credentials(credentials.username)
            # Успех проверки зависит от корректности пароля, а не только от логина.
            if stored is None or not _verify_password(credentials.password, stored.password_hash):
                return Result[SessionToken].failure(
                    ErrorCode.INVALID_CREDENTIALS, "Invalid credentials"
                )
            access = self._user_directory.get_access_info(stored.user_id)
        except Exception:
            # Техническая ошибка поставщика данных не означает неверный пароль.
            return Result[SessionToken].failure(
                ErrorCode.STORAGE_ERROR, "Unable to verify credentials"
            )

        if access is None or access.user_id != stored.user_id:
            return Result[SessionToken].failure(
                ErrorCode.STORAGE_ERROR, "Inconsistent account data"
            )

        if access.account_status is not AccountStatus.ENABLED:
            return Result[SessionToken].failure(
                ErrorCode.ACCOUNT_DISABLED, "Account is disabled"
            )

        with self._lock:
            now = self._clock()
            token = SessionToken(token_urlsafe(32))
            key = _token_key(token)
            while key in self._sessions:
                token = SessionToken(token_urlsafe(32))
                key = _token_key(token)
            self._sessions[key] = Session(
                session_id=uuid4(),
                user_id=access.user_id,
                created_at=now,
                expires_at=now + self._session_ttl,
                session_version=access.session_version,
            )
        return Result[SessionToken].success(token)

    def _session_error(self, session: Session | None) -> ErrorCode | None:
        if session is None:
            return ErrorCode.INVALID_SESSION
        if session.status is SessionStatus.REVOKED:
            return ErrorCode.SESSION_REVOKED
        if session.status is SessionStatus.EXPIRED or self._clock() >= session.expires_at:
            return ErrorCode.SESSION_EXPIRED
        return None

    def _get_session(self, token: SessionToken) -> Session | None:
        if not isinstance(token, str) or not token:
            return None
        return self._sessions.get(_token_key(token))

    def validate_session(self, token: SessionToken) -> Result[ActorContext]:
        with self._lock:
            session = self._get_session(token)
            error = self._session_error(session)
            if error is not None:
                return Result[ActorContext].failure(error, "Session is not active")
            assert session is not None

            try:
                access = self._user_directory.get_access_info(session.user_id)
            except Exception:
                return Result[ActorContext].failure(
                    ErrorCode.STORAGE_ERROR, "Unable to validate account"
                )

            if access is None:
                return Result[ActorContext].failure(
                    ErrorCode.SESSION_REVOKED, "Account is no longer available"
                )
            if access.user_id != session.user_id:
                return Result[ActorContext].failure(
                    ErrorCode.STORAGE_ERROR, "Inconsistent account data"
                )
            if access.account_status is not AccountStatus.ENABLED:
                return Result[ActorContext].failure(
                    ErrorCode.ACCOUNT_DISABLED, "Account is disabled"
                )
            if access.session_version != session.session_version:
                return Result[ActorContext].failure(
                    ErrorCode.SESSION_REVOKED, "Session version is no longer valid"
                )

            # Роль читается заново при каждом защищённом запросе.
            # Блокировка обслуживания читателя не запрещает вход в систему.
            return Result[ActorContext].success(
                ActorContext(session.user_id, access.role)
            )

    def logout(self, token: SessionToken) -> Result[None]:
        with self._lock:
            session = self._get_session(token)
            error = self._session_error(session)
            if error is not None:
                return Result[None].failure(error, "Session is not active")
            assert session is not None
            self._sessions[_token_key(token)] = replace(
                session, status=SessionStatus.REVOKED
            )
            return Result[None].success(None)
