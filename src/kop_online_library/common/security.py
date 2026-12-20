from dataclasses import dataclass
from enum import StrEnum
from typing import NewType

from .identifiers import UserId


class Role(StrEnum):
    READER = "READER"
    LIBRARIAN = "LIBRARIAN"
    ADMIN = "ADMIN"
    SUPER_ADMIN = "SUPER_ADMIN"


SessionToken = NewType("SessionToken", str)


@dataclass(frozen=True, slots=True)
class ActorContext:
    user_id: UserId
    role: Role