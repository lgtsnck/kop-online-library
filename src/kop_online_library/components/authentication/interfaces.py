"""Публичный программный контракт Authentication."""

from typing import Protocol

from ...common.result import Result
from ...common.security import ActorContext, SessionToken
from ..user.models import Credentials


CONTRACT_VERSION = "1.0.0"


class AuthenticationService(Protocol):
    def login(self, credentials: Credentials) -> Result[SessionToken]: ...

    def validate_session(self, token: SessionToken) -> Result[ActorContext]: ...

    def logout(self, token: SessionToken) -> Result[None]: ...
