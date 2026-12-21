"""Прикладная обработка событий восстановления доступности книг."""

from collections.abc import Callable
from dataclasses import dataclass

from ..common.errors import ErrorCode
from ..common.identifiers import UserId
from ..components.catalog.interfaces import CatalogReader
from ..components.favorites.interfaces import FavoritesLookup
from ..components.inventory.models import BookAvailable
from ..components.notification.interfaces import NotificationSender
from ..components.notification.models import NotificationEventType
from ..components.user.interfaces import UserDirectory
from ..components.user.models import AccountStatus, ReaderStatus


@dataclass(frozen=True, slots=True)
class RecipientFailure:
    """Сведения об отказе обработки отдельного получателя."""

    reader_id: UserId
    error_code: ErrorCode
    error_message: str
    detail: object | None = None


@dataclass(frozen=True, slots=True)
class BookAvailableReport:
    """Результат обработки одного события без изменения состояния фонда."""

    event: BookAvailable
    notified: tuple[UserId, ...] = ()
    skipped: tuple[UserId, ...] = ()
    failures: tuple[RecipientFailure, ...] = ()
    error_code: ErrorCode | None = None
    error_message: str | None = None

    @property
    def is_success(self) -> bool:
        return self.error_code is None and not self.failures


class BookAvailableHandler:
    """Находит получателей и передаёт готовые уведомления после COMMIT."""

    def __init__(
        self,
        catalog: CatalogReader,
        favorites: FavoritesLookup,
        users: UserDirectory,
        notification: NotificationSender,
        drain_events: Callable[[], list[BookAvailable]],
    ) -> None:
        self._catalog = catalog
        self._favorites = favorites
        self._users = users
        self._notification = notification
        self._drain_events = drain_events

    def process_pending(self) -> list[BookAvailableReport]:
        """Забирает подтверждённые события и обрабатывает их по порядку."""
        # Inventory запрещает извлекать события внутри активной транзакции.
        # Отказ обработки не возвращает событие в очередь автоматически.
        return [self.handle(event) for event in self._drain_events()]

    def handle(self, event: BookAvailable) -> BookAvailableReport:
        if event.available_count <= 0:
            return BookAvailableReport(
                event, error_code=ErrorCode.STATE_CONFLICT,
                error_message="Availability event must contain available copies",
            )

        try:
            book = self._catalog.get_book(event.book_id)
            if book is None:
                return BookAvailableReport(
                    event, error_code=ErrorCode.BOOK_NOT_FOUND,
                    error_message="Book from availability event not found",
                )
            reader_ids = self._favorites.find_readers_by_book(event.book_id)
        except Exception:
            return BookAvailableReport(
                event, error_code=ErrorCode.STORAGE_ERROR,
                error_message="Unable to prepare availability notifications",
            )

        notified: list[UserId] = []
        skipped: list[UserId] = []
        failures: list[RecipientFailure] = []
        # Событие отражает подтверждённый переход, а не гарантию наличия
        # экземпляра в момент получения уведомления.
        message = (
            f"Книга «{book.data.title}» стала доступна. "
            f"Свободных экземпляров на момент события: {event.available_count}. "
            "Проверьте актуальную доступность в каталоге."
        )

        for reader_id in dict.fromkeys(reader_ids):
            try:
                reader = self._users.get_reader_info(reader_id)
                if (
                    reader is None
                    or reader.account_status is not AccountStatus.ENABLED
                    or reader.reader_status is not ReaderStatus.ACTIVE
                ):
                    skipped.append(reader_id)
                    continue
                if reader.user_id != reader_id:
                    failures.append(RecipientFailure(
                        reader_id, ErrorCode.STATE_CONFLICT,
                        "Reader data does not match recipient",
                    ))
                    continue
            except Exception:
                failures.append(RecipientFailure(
                    reader_id, ErrorCode.STORAGE_ERROR,
                    "Unable to verify reader availability",
                ))
                continue

            try:
                result = self._notification.send_notification(
                    reader_id, NotificationEventType.BOOK_AVAILABLE, message
                )
                if result.is_success:
                    notified.append(reader_id)
                else:
                    failures.append(RecipientFailure(
                        reader_id, result.error_code or ErrorCode.DELIVERY_ERROR,
                        result.error_message or "Unable to send availability notification",
                        result.detail,
                    ))
            except Exception:
                failures.append(RecipientFailure(
                    reader_id, ErrorCode.DELIVERY_ERROR,
                    "Unable to confirm availability notification delivery",
                ))

        return BookAvailableReport(
            event, tuple(notified), tuple(skipped), tuple(failures)
        )
