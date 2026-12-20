"""Реализация каталога с постоянным хранением данных в SQLite."""

import sqlite3
from pathlib import Path
from uuid import UUID

from ...common.identifiers import BookId
from .models import Book, BookData
from .service import CatalogService, CatalogStorageError


class SQLiteCatalogStorage:
    def __init__(self, database: str | Path) -> None:
        try:
            connection = sqlite3.connect(database)
        except sqlite3.Error as exc:
            raise CatalogStorageError("Unable to open catalog database") from exc

        try:
            connection.row_factory = sqlite3.Row
            with connection:
                connection.execute(
                    """
                    CREATE TABLE IF NOT EXISTS catalog_books (
                        book_id TEXT PRIMARY KEY NOT NULL,
                        title TEXT NOT NULL,
                        author TEXT NOT NULL,
                        isbn TEXT,
                        publisher TEXT,
                        publication_year INTEGER CHECK (publication_year > 0),
                        genre TEXT,
                        description TEXT NOT NULL
                    )
                    """
                )
        except sqlite3.Error as exc:
            connection.close()
            raise CatalogStorageError("Unable to initialize catalog database") from exc

        self._connection = connection

    @staticmethod
    def _to_book(row: sqlite3.Row) -> Book:
        return Book(
            book_id=BookId(UUID(row["book_id"])),
            data=BookData(
                title=row["title"],
                author=row["author"],
                isbn=row["isbn"],
                publisher=row["publisher"],
                publication_year=row["publication_year"],
                genre=row["genre"],
                description=row["description"],
            ),
        )

    @staticmethod
    def _values(book: Book) -> tuple:
        data = book.data
        return (
            data.title,
            data.author,
            data.isbn,
            data.publisher,
            data.publication_year,
            data.genre,
            data.description,
            str(book.book_id),
        )

    def get(self, book_id: BookId) -> Book | None:
        try:
            row = self._connection.execute(
                "SELECT * FROM catalog_books WHERE book_id = ?",
                (str(book_id),),
            ).fetchone()
            return self._to_book(row) if row is not None else None
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise CatalogStorageError("Unable to read the book") from exc

    def list_all(self) -> list[Book]:
        try:
            rows = self._connection.execute(
                "SELECT * FROM catalog_books"
            ).fetchall()
            return [self._to_book(row) for row in rows]
        except (sqlite3.Error, ValueError, TypeError) as exc:
            raise CatalogStorageError("Unable to read catalog") from exc

    def insert(self, book: Book) -> None:
        try:
            with self._connection:
                self._connection.execute(
                    """
                    INSERT INTO catalog_books (
                        title, author, isbn, publisher, publication_year,
                        genre, description, book_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    self._values(book),
                )
        except sqlite3.Error as exc:
            raise CatalogStorageError("Unable to insert the book") from exc

    def replace(self, book: Book) -> bool:
        try:
            with self._connection:
                cursor = self._connection.execute(
                    """
                    UPDATE catalog_books
                    SET title = ?, author = ?, isbn = ?, publisher = ?,
                        publication_year = ?, genre = ?, description = ?
                    WHERE book_id = ?
                    """,
                    self._values(book),
                )
                updated = cursor.rowcount == 1
            return updated
        except sqlite3.Error as exc:
            raise CatalogStorageError("Unable to update the book") from exc

    def close(self) -> None:
        self._connection.close()


class SQLiteCatalog(CatalogService):
    """Сервис каталога с адаптером хранения данных в SQLite."""

    def __init__(self, database: str | Path) -> None:
        self._sqlite_storage = SQLiteCatalogStorage(database)
        super().__init__(self._sqlite_storage)

    def close(self) -> None:
        self._sqlite_storage.close()
