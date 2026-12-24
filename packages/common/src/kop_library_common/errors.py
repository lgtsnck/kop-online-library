from enum import StrEnum


class ErrorCode(StrEnum):
    # Общесистемные ошибки
    UNAUTHORIZED = "Unauthorized"
    ACCESS_DENIED = "AccessDenied"
    STATE_CONFLICT = "StateConflict"
    STORAGE_ERROR = "StorageError"
    INVALID_FILTERS = "InvalidFilters"

    # Компонент Catalog
    INVALID_BOOK_ID = "InvalidBookId"
    BOOK_NOT_FOUND = "BookNotFound"
    INVALID_BOOK_DATA = "InvalidBookData"

    # Компонент User
    INVALID_USER_ID = "InvalidUserId"
    USER_NOT_FOUND = "UserNotFound"
    INVALID_PROFILE = "InvalidProfile"
    INVALID_CREDENTIALS = "InvalidCredentials"
    LOGIN_ALREADY_EXISTS = "LoginAlreadyExists"
    INVALID_ROLE = "InvalidRole"
    INVALID_STATUS = "InvalidStatus"
    PROTECTED_ACCOUNT = "ProtectedAccount"
    ACCOUNT_DISABLED = "AccountDisabled"
    READER_NOT_FOUND = "ReaderNotFound"
    READER_INACTIVE = "ReaderInactive"

    # Компонент Authentication
    INVALID_SESSION = "InvalidSession"
    SESSION_EXPIRED = "SessionExpired"
    SESSION_REVOKED = "SessionRevoked"

    # Компонент Inventory
    INVALID_COPY_ID = "InvalidCopyId"
    INVALID_HOLD_ID = "InvalidHoldId"
    INVALID_COPY_DATA = "InvalidCopyData"
    COPY_NOT_FOUND = "CopyNotFound"
    DUPLICATE_INVENTORY_NUMBER = "DuplicateInventoryNumber"
    INVALID_STATE_TRANSITION = "InvalidStateTransition"
    HOLD_NOT_FOUND = "HoldNotFound"
    HOLD_MISMATCH = "HoldMismatch"
    NO_AVAILABLE_COPIES = "NoAvailableCopies"

    # Компонент Reservation
    ALREADY_RESERVED = "AlreadyReserved"
    INVALID_RESERVATION_ID = "InvalidReservationId"
    RESERVATION_NOT_FOUND = "ReservationNotFound"
    RESERVATION_EXPIRED = "ReservationExpired"
    RESERVATION_NOT_ACTIVE = "ReservationNotActive"

    # Компонент Loan
    INVALID_LOAN_ID = "InvalidLoanId"
    LOAN_NOT_FOUND = "LoanNotFound"
    LOAN_NOT_ACTIVE = "LoanNotActive"
    COPY_UNAVAILABLE = "CopyUnavailable"
    RESERVED_BY_ANOTHER_READER = "ReservedByAnotherReader"
    EXISTING_RESERVATION = "ExistingReservation"

    # Компонент Notification
    INVALID_RECIPIENT_ID = "InvalidRecipientId"
    INVALID_EVENT_TYPE = "InvalidEventType"
    EMPTY_MESSAGE = "EmptyMessage"
    CHANNEL_UNAVAILABLE = "ChannelUnavailable"
    DELIVERY_ERROR = "DeliveryError"
