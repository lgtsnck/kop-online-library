from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from .errors import ErrorCode


class ResultStatus(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


@dataclass(frozen=True, slots=True)
class Result[T]:
    data: T | None = None
    error_code: ErrorCode | None = None
    error_message: str | None = None
    detail: object | None = None

    def __post_init__(self) -> None:
        if self.error_code is None:
            if self.error_message is not None:
                raise ValueError("Unexpected error message")
            if self.detail is not None:
                raise ValueError("Unexpected error detail")
        else:
            if self.data is not None:
                raise ValueError("Unexpected result data")
            if not self.error_message or not self.error_message.strip():
                raise ValueError("Error message is required")

    @property
    def status(self) -> ResultStatus:
        if self.error_code is None:
            return ResultStatus.SUCCESS
        return ResultStatus.FAILURE

    @property
    def is_success(self) -> bool:
        return self.status == ResultStatus.SUCCESS

    @classmethod
    def success(cls, data: T) -> Self:
        return cls(data=data)

    @classmethod
    def failure(
        cls,
        error_code: ErrorCode,
        error_message: str,
        *,
        detail: object | None = None,
    ) -> Self:
        return cls(
            error_code=error_code,
            error_message=error_message,
            detail=detail,
        )
