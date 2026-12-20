from enum import StrEnum


class ErrorCode(StrEnum):
    UNAUTHORIZED = "Unauthorized"
    ACCESS_DENIED = "AccessDenied"
    STATE_CONFLICT = "StateConflict"
    STORAGE_ERROR = "StorageError"

    INVALID_BOOK_ID = "InvalidBookId"
    BOOK_NOT_FOUND = "BookNotFound"

    READER_NOT_FOUND = "ReaderNotFound"
    READER_INACTIVE = "ReaderInactive"
    ACCOUNT_DISABLED = "AccountDisabled"

    ALREADY_RESERVED = "AlreadyReserved"
    NO_AVAILABLE_COPIES = "NoAvailableCopies"

    INVALID_BOOK_DATA = "InvalidBookData"
    INVALID_FILTERS = "InvalidFilters"