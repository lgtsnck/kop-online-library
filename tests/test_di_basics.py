"""Учебное сравнение жёсткой связанности и ручного внедрения зависимостей."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
from uuid import uuid4

from kop_online_library.common.errors import ErrorCode
from kop_online_library.common.identifiers import BookId, UserId
from kop_online_library.common.security import ActorContext, Role
from kop_online_library.components.catalog.interfaces import CatalogReader
from kop_online_library.components.catalog.models import Book, BookData
from kop_online_library.components.catalog.service import CatalogStorageError
from kop_online_library.components.catalog.sqlite import SQLiteCatalog
from kop_online_library.components.inventory.in_memory import InMemoryInventory
from kop_online_library.components.inventory.models import CopyStatus


class InventoryWithoutDI(InMemoryInventory):
    """Учебный антипаттерн. Компонент самостоятельно создаёт каталог SQLite."""

    def __init__(self, database: Path) -> None:
        # Конкретная реализация создаётся внутри потребителя, а не передаётся извне.
        self._own_catalog = SQLiteCatalog(database)
        super().__init__(catalog=self._own_catalog)

    def close(self) -> None:
        self._own_catalog.close()


class TestDIBasics(TestCase):
    def setUp(self) -> None:
        self.librarian = ActorContext(UserId(uuid4()), Role.LIBRARIAN)
        self.book_id = BookId(uuid4())

    def test_without_di_creates_real_database(self) -> None:
        # Даже проверка отсутствующей книги требует создания реальной базы.
        with TemporaryDirectory() as directory:
            database = Path(directory) / "catalog.sqlite3"
            self.assertFalse(database.exists())

            with closing(InventoryWithoutDI(database)) as inventory:
                self.assertTrue(database.is_file())
                result = inventory.add_copy(
                    self.librarian, self.book_id, "INV-001", "Полка 1"
                )
                self.assertIs(result.error_code, ErrorCode.BOOK_NOT_FOUND)

    def test_without_di_cannot_start_without_database(self) -> None:
        # Если хранилище недоступно, сам компонент создать не удаётся.
        with TemporaryDirectory() as directory:
            database = Path(directory) / "missing" / "catalog.sqlite3"
            with self.assertRaises(CatalogStorageError):
                InventoryWithoutDI(database)

    def test_manual_di_accepts_mock_catalog(self) -> None:
        # Подменяем каталог через публичный контракт без создания SQLite.
        catalog = Mock(spec=CatalogReader)
        catalog.get_book.return_value = Book(
            self.book_id, BookData("Компонентное программирование", "Автор")
        )
        inventory = InMemoryInventory(catalog=catalog)

        result = inventory.add_copy(
            self.librarian, self.book_id, "INV-001", "Полка 1"
        )

        self.assertTrue(result.is_success)
        self.assertIsNotNone(result.data)
        self.assertEqual(result.data.status, CopyStatus.AVAILABLE)
        self.assertEqual(inventory.get_available_count(self.book_id), 1)
        catalog.get_book.assert_called_once_with(self.book_id)

    def test_manual_di_handles_missing_book_without_database(self) -> None:
        # Меняем поведение зависимости, не затрагивая реализацию Inventory.
        catalog = Mock(spec=CatalogReader)
        catalog.get_book.return_value = None
        inventory = InMemoryInventory(catalog=catalog)

        result = inventory.add_copy(
            self.librarian, self.book_id, "INV-001", "Полка 1"
        )

        self.assertIs(result.error_code, ErrorCode.BOOK_NOT_FOUND)
        self.assertEqual(inventory.get_available_count(self.book_id), 0)
        catalog.get_book.assert_called_once_with(self.book_id)
